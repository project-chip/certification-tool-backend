#
# Copyright (c) 2023-2026 Project CHIP Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
import json
import re
from functools import partial
from http import HTTPStatus
from typing import Any, Type

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger
from pydantic import ValidationError, parse_obj_as
from sqlalchemy.orm import Session

from app import crud, log_utils, models, schemas
from app.api import DEFAULT_404_MESSAGE
from app.crud.crud_test_run_execution import ImportError
from app.db.session import get_db, iter_with_session
from app.default_environment_config import default_environment_config
from app.models.project import Project
from app.models.test_run_execution import TestRunExecution
from app.pics.pics_writer import PICSWriter
from app.schemas.test_run_execution import TestRunExecutionUpdate
from app.test_engine import TEST_ENGINE_ABORTING_TESTING_MESSAGE
from app.test_engine.models import TestCase
from app.test_engine.test_runner import AbortError, LoadingError, TestRunner
from app.test_engine.test_script_manager import TestNotFound, TestScriptManager
from app.utils import (
    formated_datetime_now_str,
    remove_title_date,
    selected_tests_from_execution,
)
from app.version import version_information
from test_collections.matter.sdk_tests.support.chip.chip_server import ChipServer
from test_collections.matter.sdk_tests.support.python_testing.runner_options import (
    describe_invalid_test_parameters,
    load_runner_options,
)

router = APIRouter()

DEFAULT_CLI_PROJECT_NAME = "CLI Project Execution"


def __safe_filename_component(value: str) -> str:
    """Sanitize a value for safe use as part of a Content-Disposition filename.

    Keeps only alphanumeric characters, hyphens and underscores, replacing
    everything else (including quotes and CR/LF) with "_". This avoids
    header injection / malformed headers when the value originates from
    user-controlled data (e.g. an execution title set via rename).
    """
    return re.sub(r"[^a-zA-Z0-9_-]", "_", value)


@router.get("/", response_model=list[schemas.TestRunExecutionWithStats])
def read_test_run_executions(
    db: Session = Depends(get_db),
    project_id: int | None = None,
    archived: bool = False,
    search_query: str | None = None,
    skip: int = 0,
    limit: int = 100,
    sort_order: str = "asc",
) -> list[schemas.TestRunExecutionWithStats]:
    """Retrieve test runs, including statistics.

    Args:
        project_id: Filter test runs by project.
        archived: Get archived test runs, when true will return archived
            test runs only, when false only non-archived test runs are returned.
        skip: Pagination offset.
        limit: Max number of records to return. Set to 0 to return all results.
        sort_order: Sort order for results. Either "asc" or "desc". Defaults to "asc".
            Results are sorted by ID.

    Returns:
        List of test runs with execution statistics.
    """
    return crud.test_run_execution.get_multi_with_stats(
        db,
        project_id=project_id,
        archived=archived,
        search_query=search_query,
        skip=skip,
        limit=limit,
        sort_order=sort_order,
    )


@router.post("/", response_model=schemas.TestRunExecutionWithChildren)
def create_test_run_execution(
    *,
    db: Session = Depends(get_db),
    test_run_execution_in: schemas.TestRunExecutionCreate,
    selected_tests: schemas.TestSelection,
    certification_mode: bool = False,
) -> TestRunExecution:
    """Create a new test run execution."""

    # TODO: Remove test_run_config completely from the project
    test_run_execution_in.test_run_config_id = None
    test_run_execution_in.certification_mode = certification_mode

    test_run_execution = crud.test_run_execution.create(
        db=db, obj_in=test_run_execution_in, selected_tests=selected_tests
    )
    return test_run_execution


def _reject_invalid_test_parameters(
    config: dict | None, test_cases: list[Type[TestCase]]
) -> None:
    """Reject a run whose test parameters the SDK test runner would not accept.

    Python tests forward test parameters as `--<name> <value>` to the SDK test runner,
    which exits on the first unknown one, in the middle of the run. The runner's
    options are cached when the Python test files are generated, so a mistyped
    parameter can be reported here, before the run starts. If the cache is unavailable
    nothing is rejected: the check done when the suite starts still applies.

    Other tests (e.g. YAML) treat test parameters as config overrides, so the check
    only applies if the run has Python tests, and parameters declared by the selected
    tests themselves (YAML config variables) are always accepted.
    """
    test_parameters = (config or {}).get("test_parameters")
    if not test_parameters or not any(c.uses_sdk_runner_options for c in test_cases):
        return
    if (runner_options := load_runner_options()) is None:
        return

    declared = frozenset(
        name
        for case in test_cases
        if not case.uses_sdk_runner_options
        for name in case.default_test_parameters()
    )
    if message := describe_invalid_test_parameters(
        test_parameters, runner_options, declared
    ):
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=message)


def _cli_project(
    db: Session,
    project_id: int | None,
) -> Project:
    """Retrieve or create the default CLI project."""

    # If project_id not is provided, try to retrieve the Default CLI project
    if project_id is None:
        # If the default CLI project does not exist, create it
        if not (
            cli_project := crud.project.get_by_name(
                db=db, name=DEFAULT_CLI_PROJECT_NAME
            )
        ):
            project_create = schemas.ProjectCreate(
                name=DEFAULT_CLI_PROJECT_NAME,
                config=default_environment_config.__dict__,
                pics=schemas.PICS(clusters={}),
            )
            return crud.project.create(db=db, obj_in=project_create)
    else:
        cli_project = crud.project.get(db=db, id=project_id)
        if not cli_project:
            raise HTTPException(
                status_code=HTTPStatus.NOT_FOUND,
                detail=f"Project with ID {project_id} not found.",
            )

    return cli_project


@router.post("/cli", response_model=schemas.TestRunExecutionWithChildren)
def create_cli_test_run_execution(
    *,
    db: Session = Depends(get_db),
    test_run_execution_in: schemas.TestRunExecutionCreate,
    selected_tests: schemas.TestSelection,
    execution_config: dict | None = None,
    execution_pics: dict | None = None,
) -> TestRunExecution:
    """Creates a new test run execution on CLI request.

    Args:
        test_run_execution_in: Test run execution data
        selected_tests: Selected tests to run
        execution_config: Execution-specific config override (optional, temporary)
        execution_pics: Execution-specific PICS override (optional, temporary)
    Returns:
        The created TestRunExecution.
    """

    # Retrieve or create the CLI project
    cli_project = _cli_project(db, test_run_execution_in.project_id)
    test_run_execution_in.project_id = cli_project.id

    # Store execution_config if provided (temporary, per-execution)
    if execution_config is not None:
        logger.info(f"CLI Execution Config (Temporary): {execution_config}")
        test_run_execution_in.execution_config = execution_config

    # Store execution_pics if provided (temporary, per-execution)
    if execution_pics is not None:
        logger.info(f"CLI Execution PICS (Temporary): {execution_pics}")
        test_run_execution_in.execution_pics = execution_pics

    test_run_execution_in.certification_mode = False

    _reject_invalid_test_parameters(
        execution_config if execution_config is not None else cli_project.config,
        TestScriptManager().test_case_classes_for_selection(selected_tests),
    )

    test_run_execution = crud.test_run_execution.create(
        db=db, obj_in=test_run_execution_in, selected_tests=selected_tests
    )
    return test_run_execution


@router.put("/{id}/rename", response_model=schemas.TestRunExecutionWithChildren)
def rename_test_run_execution(
    *, db: Session = Depends(get_db), id: int, new_execution_name: str
) -> TestRunExecution:
    """Rename the name of a test run execution."""

    if len(new_execution_name.strip()) == 0:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail="The new execution name must be informed.",
        )

    test_run_execution = read_test_run_execution(db=db, id=id)

    test_run_execution_in = TestRunExecutionUpdate.from_orm(test_run_execution)
    test_run_execution_in.title = new_execution_name.strip()

    return crud.test_run_execution.update(
        db=db, db_obj=test_run_execution, obj_in=test_run_execution_in
    )


@router.post("/abort-testing", response_model=dict[str, str])
def abort_testing(
    *,
    db: Session = Depends(get_db),
    background_tasks: BackgroundTasks,
) -> dict[str, str]:
    """
    Cancel the current testing
    """

    try:
        TestRunner().abort_testing()
    except AbortError as error:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(error))

    return {"detail": TEST_ENGINE_ABORTING_TESTING_MESSAGE}


@router.get(
    "/status", response_model=schemas.TestRunnerStatus, response_model_exclude_none=True
)
def get_test_runner_status() -> dict[str, Any]:
    """
    Retrieve status of the Test Engine.

    When the Test Engine is actively running the status will include the current
    test_run and the details of the states.
    """
    test_runner = TestRunner()
    status: dict[str, Any] = {"state": test_runner.state}
    if test_runner.test_run is not None:
        status["test_run_execution_id"] = test_runner.test_run.test_run_execution.id

    return status


@router.get("/chip-server/info", response_model=schemas.ChipServerInfo)
def get_chip_server_info(
    discriminator: str | None = None,
    setup_pin_code: str | None = None,
    version: int = 0,
    vendor_id: int = 0,
    product_id: int = 0,
) -> schemas.ChipServerInfo:
    """
    Retrieve ChipServer node ID information and generate manual pairing code.

    The node ID is regenerated whenever the chip server starts, so it only matches
    the one used for the DUT once server_started is True. Manual pairing code
    generation also requires the SDK container, so it is only attempted then.

    Args:
        discriminator: Device discriminator (optional)
        setup_pin_code: Setup PIN code (optional)
        version: Version number (default: 0)
        vendor_id: Vendor ID (default: 0)
        product_id: Product ID (default: 0)

    Returns:
        ChipServerInfo: Contains node_id, node_id_hex, server_started, and optional
        manual_pairing_code.
    """
    chip_server = ChipServer()
    node_id = chip_server.node_id
    server_started = chip_server.is_started

    manual_pairing_code = None
    if server_started and discriminator and setup_pin_code:
        manual_pairing_code = chip_server.generate_manual_pairing_code_with_chip_tool(
            discriminator=discriminator,
            setup_pin_code=setup_pin_code,
            version=version,
            vendor_id=vendor_id,
            product_id=product_id,
        )

    return schemas.ChipServerInfo(
        node_id=node_id,
        node_id_hex=hex(node_id),
        server_started=server_started,
        manual_pairing_code=manual_pairing_code or None,
    )


@router.get("/{id}", response_model=schemas.TestRunExecutionWithChildren)
def read_test_run_execution(
    *,
    db: Session = Depends(get_db),
    id: int,
) -> TestRunExecution:
    """
    Get test run by ID, including state on all children
    """
    test_run_execution = crud.test_run_execution.get(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail=DEFAULT_404_MESSAGE
        )
    return test_run_execution


@router.post("/{id}/start", response_model=schemas.TestRunExecutionWithChildren)
def start_test_run_execution(
    *,
    db: Session = Depends(get_db),
    id: int,
    background_tasks: BackgroundTasks,
) -> TestRunExecution:
    """
    Start a test run by ID
    """
    test_run_execution = crud.test_run_execution.get(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="Test Run Execution not found"
        )

    _reject_invalid_test_parameters(
        (
            test_run_execution.execution_config
            if test_run_execution.execution_config is not None
            else test_run_execution.project.config
        ),
        TestScriptManager().test_case_classes_for_execution(test_run_execution),
    )

    test_runner = TestRunner()

    try:
        test_runner.load_test_run(test_run_execution.id)
    except LoadingError as error:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(error))
    except TestNotFound as error:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(error)
        )

    background_tasks.add_task(test_runner.run)
    return test_run_execution


@router.post("/{id}/archive", response_model=schemas.TestRunExecution)
def archive(
    *,
    db: Session = Depends(get_db),
    id: int,
) -> Any:
    """Archive test run execution by id.

    Args:
        id (int): test run execution id

    Raises:
        HTTPException: if no test run execution exists for provided id

    Returns:
        TestRunExecution: test run execution record that was archived
    """
    test_run_execution = crud.test_run_execution.get(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="TestRunExecution not found"
        )

    return crud.test_run_execution.archive(db=db, db_obj=test_run_execution)


@router.post("/{id}/unarchive", response_model=schemas.TestRunExecution)
def unarchive(
    *,
    db: Session = Depends(get_db),
    id: int,
) -> Any:
    """Unarchive test run execution by id.

    Args:
        id (int): test run execution id

    Raises:
        HTTPException: if no test run execution exists for provided id

    Returns:
        TestRunExecution: test run execution record that was unarchived
    """
    test_run_execution = crud.test_run_execution.get(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="TestRunExecution not found"
        )

    return crud.test_run_execution.unarchive(db=db, db_obj=test_run_execution)


@router.post("/{id}/repeat", response_model=schemas.TestRunExecutionWithChildren)
def repeat_test_run_execution(
    *, db: Session = Depends(get_db), id: int, title: str | None = None
) -> TestRunExecution:
    """Repeat a test run execution by id.

    Args:
        id (int): test run execution id
        title (str): Optional title to the repeated test run execution. If not provided,
            the old title will be used with the date and time updated.

    Raises:
        HTTPException: if no test run execution exists for the provided id

    Returns:
        TestRunExecution: new test run execution with the same test cases from id
    """
    execution_to_repeat = crud.test_run_execution.get(db=db, id=id)
    if not execution_to_repeat:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="TestRunExecution not found"
        )

    if title is None:
        # If no title is provided, the old title will be used without data info
        title = remove_title_date(execution_to_repeat.title)

    date_now = formated_datetime_now_str()
    title += date_now

    test_run_execution_in = schemas.TestRunExecutionCreate(
        title=title,
        description=execution_to_repeat.description,
        project_id=execution_to_repeat.project_id,
        operator_id=execution_to_repeat.operator_id,
        certification_mode=execution_to_repeat.certification_mode,
        test_run_config_id=None,
    )

    selected_tests = selected_tests_from_execution(execution_to_repeat)

    return crud.test_run_execution.create(
        db=db, obj_in=test_run_execution_in, selected_tests=selected_tests
    )


@router.delete("/{id}", response_model=schemas.TestRunExecutionInDBBase)
def remove_test_run_execution(
    *,
    db: Session = Depends(get_db),
    id: int,
) -> Any:
    """
    Remove test run execution
    """
    current_test_run = TestRunner().test_run

    # Check if the current test run is active, hence cannot be deleted
    if current_test_run is not None and current_test_run.test_run_execution.id == id:
        raise HTTPException(
            status_code=HTTPStatus.CONFLICT, detail="Test Run Execution still running"
        )

    test_run_execution = crud.test_run_execution.remove(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="Test Run Execution not found"
        )
    return test_run_execution


@router.get("/{id}/log", response_class=StreamingResponse)
def download_log(
    *,
    db: Session = Depends(get_db),
    id: int,
    json_entries: bool = False,
    download: bool = False,
) -> Any:
    """Download the logs from a test run.


    Args:
        id (int): Id of the TestRunExectution the log is requested for
        json_entries (bool, optional): When set, return each log line as a json object
        download (bool, optional): When set, return as attachment
    """
    test_run_execution = crud.test_run_execution.get(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="Test Run Execution not found"
        )

    options: dict = {"media_type": "text/plain"}
    if download:
        filename = f"{test_run_execution.id}-{test_run_execution.title}.log"
        options["headers"] = {
            "Content-Disposition": f'attachment; filename="{filename}"'
        }

    return StreamingResponse(
        iter_with_session(
            lambda stream_db: log_utils.chunk_text(
                log_utils.log_generator(
                    log_entries=crud.test_run_execution.iter_log_entries(
                        db=stream_db, run_id=id
                    ),
                    json_entries=json_entries,
                )
            )
        ),
        **options,
    )


@router.get(
    "/{id}/grouped-log",
    response_class=StreamingResponse,
    responses={
        "200": {
            "description": "Successful Response",
            "content": {
                "application/zip": {"schema": {"type": "string", "format": "binary"}}
            },
            "headers": {
                "Content-Disposition": {
                    "description": "Suggests a filename for the downloaded ZIP file",
                    "schema": {"type": "string"},
                    "example": 'attachment; filename="archive.zip"',
                }
            },
        }
    },
)
def download_grouped_log(
    *,
    db: Session = Depends(get_db),
    id: int,
) -> StreamingResponse:
    """Download the logs from a test run, grouped by test case state.

    Args:
        id (int): ID of the TestRunExectution the log is requested for

    Raises:
        HTTPException: If there's no TestRunExectution with the given ID

    Returns:
        StreamingResponse: .zip file, streamed as it's built, containing: one file
        with the list of test cases for each state; one file with the logs from the
        executed test suites; one file per state with the logs from all test cases
        that finished with that state
    """
    test_run_execution = crud.test_run_execution.get(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="Test Run Execution not found"
        )

    plan = log_utils.plan_grouped_log(db=db, test_run_execution=test_run_execution)

    file_name = f"{test_run_execution.id}-{test_run_execution.title}.zip"
    options: dict = {
        "media_type": "application/zip",
        "headers": {"Content-Disposition": f'attachment; filename="{file_name}"'},
    }

    return StreamingResponse(
        iter_with_session(
            lambda stream_db: log_utils.stream_zip(
                partial(
                    log_utils.write_grouped_log_entries,
                    db=stream_db,
                    run_id=id,
                    plan=plan,
                )
            )
        ),
        **options,
    )


@router.get(
    "/{id}/pics_export",
    response_class=StreamingResponse,
    responses={
        "200": {
            "description": "Successful Response",
            "content": {
                "application/zip": {"schema": {"type": "string", "format": "binary"}}
            },
            "headers": {
                "Content-Disposition": {
                    "description": "Suggests a filename for the downloaded ZIP file",
                    "schema": {"type": "string"},
                    "example": 'attachment; filename="archive.zip"',
                }
            },
        },
        "404": {
            "description": ("Test Run Execution not found, or no PICS were used by it"),
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {"detail": {"type": "string"}},
                    }
                }
            },
        },
    },
)
def pics_export(
    *,
    db: Session = Depends(get_db),
    id: int,
) -> StreamingResponse:
    """Export the PICS actually used by a test run execution.

    Returns the PICS that were in effect when the execution ran (the
    execution's own execution_pics override when set, otherwise the
    project's PICS at the time of the request), as a zip archive containing
    one PICS XML file per cluster. The XML format matches what is already
    accepted by the PUT /projects/{id}/upload_pics endpoint, so the exported
    files can be re-imported as-is.

    Args:
        id (int): ID of the TestRunExecution the PICS export is requested for

    Raises:
        HTTPException: If there's no TestRunExecution with the given ID, or
            if no PICS were used by the execution

    Returns:
        StreamingResponse: .zip file containing one PICS XML file per cluster
    """
    test_run_execution = crud.test_run_execution.get(db=db, id=id)
    if not test_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND, detail="Test Run Execution not found"
        )

    effective_pics = test_run_execution.effective_pics
    if not effective_pics.clusters:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND,
            detail="No PICS were used by this test run execution",
        )

    zip_file = PICSWriter.write_zip(pics=effective_pics)

    safe_title = __safe_filename_component(test_run_execution.title)
    file_name = f"{test_run_execution.id}-{safe_title}-pics.zip"
    options: dict = {
        "media_type": "application/zip",
        "headers": {"Content-Disposition": f'attachment; filename="{file_name}"'},
    }

    return StreamingResponse(
        zip_file,
        **options,
    )


@router.post("/file_upload/")
def upload_file(
    *,
    file: UploadFile = File(...),
) -> None:
    """Upload a file to the specified path of the current test run.

    Args:
        file: The file to upload.
    """
    try:
        TestRunner().handle_uploaded_file(file=file)
    except AttributeError as error:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(error))


@router.get("/{id}/export", response_model=schemas.ExportedTestRunExecution)
def export_test_run_execution(
    *,
    db: Session = Depends(get_db),
    id: int,
    download: bool = False,
) -> JSONResponse:
    """
    Exports a test run execution by the given ID.
    """

    export_run_execution = crud.test_run_execution.get(db=db, id=id)

    if not export_run_execution:
        raise HTTPException(
            status_code=HTTPStatus.NOT_FOUND,
            detail=f"Test Run Execution with id {id} not found",
        )

    export_test_run_schema = schemas.ExportedTestRunExecution(
        db_revision=version_information.db_revision,
        test_run_execution=schemas.TestRunExecutionToExport.from_orm(
            export_run_execution
        ),
    )

    options: dict = {"media_type": "application/json"}
    if download:
        filename = f"ExportedTestRunExecution-{export_run_execution.title}.json"
        options["headers"] = {
            "Content-Disposition": f'attachment; filename="{filename}"'
        }

    return JSONResponse(
        jsonable_encoder(export_test_run_schema),
        **options,
    )


@router.post("/import", response_model=schemas.TestRunExecutionWithChildren)
def import_test_run_execution(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    import_file: UploadFile = File(...),
) -> models.TestRunExecution:
    """
    Imports a test run execution to the the given project_id.
    """

    file_content = import_file.file.read().decode("utf-8")
    file_dict = json.loads(file_content)

    try:
        exported_test_run_execution = parse_obj_as(
            schemas.ExportedTestRunExecution, file_dict
        )
    except ValidationError as error:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(error)
        )

    if exported_test_run_execution.db_revision != version_information.db_revision:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail=(
                f"Mismatching 'db_revision'. Trying to import from"
                f" {exported_test_run_execution.db_revision} to"
                f" {version_information.db_revision}"
            ),
        )

    try:
        return crud.test_run_execution.import_execution(
            db=db,
            project_id=project_id,
            execution=exported_test_run_execution.test_run_execution,
        )
    except ImportError as error:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail=str(error),
        )
