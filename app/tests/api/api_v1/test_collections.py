#
# Copyright (c) 2023 Project CHIP Authors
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
from http import HTTPStatus
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.schemas import (
    CustomFileChange,
    CustomFileChanges,
    RescanChanges,
    ScriptError,
    TestCaseChange,
)
from app.test_engine import TEST_ENGINE_BUSY_MESSAGE
from app.test_engine.test_runner import TestRunner
from app.test_engine.test_script_manager import test_script_manager
from app.tests.utils.test_run_execution import (
    create_test_run_execution_with_some_test_cases,
)


def test_read_available_test_collections(client: TestClient) -> None:
    response = client.get(
        f"{settings.API_V1_STR}/test_collections",
    )
    assert response.status_code == HTTPStatus.OK

    content = response.json()
    assert "test_collections" in content
    test_collections = content["test_collections"]
    assert "tool_unit_tests" in test_collections
    tool_unit_tests = test_collections["tool_unit_tests"]
    assert "test_suites" in tool_unit_tests
    test_suites = tool_unit_tests["test_suites"]
    assert "TestSuiteExpected" in test_suites
    test_suite_expected = test_suites["TestSuiteExpected"]
    assert "metadata" in test_suite_expected


def test_rescan_test_collections(client: TestClient) -> None:
    rescan_changes = RescanChanges(
        added=[
            TestCaseChange(
                collection="custom", test_suite="suite", test_case="TC-FAKE-1.1-custom"
            )
        ],
        modified=[],
        removed=[],
        errors=[ScriptError(script="TC_BAD_1_1.py", reason="Syntax error")],
        collections=["custom"],
        custom_files=CustomFileChanges(
            added=[CustomFileChange(name="TC_SUTestBase.py", replaces_sdk=True)],
            modified=[CustomFileChange(name="TC_ACE_1_3.py")],
        ),
    )
    with patch.object(
        test_script_manager,
        "rescan",
        new_callable=AsyncMock,
        return_value=rescan_changes,
    ) as mock_rescan:
        response = client.post(
            f"{settings.API_V1_STR}/test_collections/rescan",
        )

    mock_rescan.assert_awaited_once()
    assert response.status_code == HTTPStatus.OK

    content = response.json()
    assert "test_collections" in content
    assert "tool_unit_tests" in content["test_collections"]

    # The change report is additive: it sits next to test_collections.
    changes = content["changes"]
    assert changes["added"] == [
        {
            "collection": "custom",
            "test_suite": "suite",
            "test_case": "TC-FAKE-1.1-custom",
        }
    ]
    assert changes["modified"] == []
    assert changes["removed"] == []
    assert changes["errors"] == [{"script": "TC_BAD_1_1.py", "reason": "Syntax error"}]
    assert changes["custom_files"] == {
        "added": [{"name": "TC_SUTestBase.py", "replaces_sdk": True}],
        "modified": [{"name": "TC_ACE_1_3.py", "replaces_sdk": False}],
        "removed": [],
    }


def test_test_case_change_titles_do_not_clash_with_schema_names() -> None:
    """A property title that reads as the name of another schema makes the CLI's
    client generator (--use-title-as-name) rename that schema, e.g. TestSuite ->
    TestSuiteModel."""
    properties = TestCaseChange.schema()["properties"]

    normalized_titles = {p["title"].replace(" ", "") for p in properties.values()}

    assert not normalized_titles & {"TestSuite", "TestCase"}


@pytest.mark.asyncio
async def test_rescan_test_collections_busy(
    async_client: AsyncClient, db: Session
) -> None:
    test_run_execution = create_test_run_execution_with_some_test_cases(db=db)

    # Load a test run so the Test Engine (singleton) is no longer IDLE.
    test_runner = TestRunner()
    test_runner.load_test_run(test_run_execution.id)
    try:
        response = await async_client.post(
            f"{settings.API_V1_STR}/test_collections/rescan",
        )

        assert response.status_code == HTTPStatus.CONFLICT
        content = response.json()
        assert content["detail"] == TEST_ENGINE_BUSY_MESSAGE
    finally:
        test_runner.abort_testing()


def test_rescan_test_collections_failure_keeps_previous_collections(
    client: TestClient,
) -> None:
    previous_collections = dict(test_script_manager.test_collections)

    with patch.object(
        test_script_manager,
        "rescan",
        new_callable=AsyncMock,
        side_effect=RuntimeError("boom"),
    ):
        response = client.post(
            f"{settings.API_V1_STR}/test_collections/rescan",
        )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    content = response.json()
    assert "Failed to rescan test collections" in content["detail"]
    # Previously loaded test collections remain available.
    assert test_script_manager.test_collections == previous_collections


RUNNER_OPTIONS_LOADER = "app.api.api_v1.endpoints.test_collections.load_runner_options"

RUNNER_HELP_LOADER = "app.api.api_v1.endpoints.test_collections.load_runner_help"


def test_read_runner_options(client: TestClient) -> None:
    with (
        patch(RUNNER_OPTIONS_LOADER, return_value={"timeout", "int-arg"}),
        patch(RUNNER_HELP_LOADER, return_value=None),
    ):
        response = client.get(f"{settings.API_V1_STR}/test_collections/runner_options")

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        "available": True,
        "options": ["int-arg", "timeout"],
        "help": None,
    }


def test_read_runner_options_unavailable(client: TestClient) -> None:
    # The cache is missing, empty or invalid: not an error, just nothing to validate with
    with (
        patch(RUNNER_OPTIONS_LOADER, return_value=None),
        patch(RUNNER_HELP_LOADER, return_value=None),
    ):
        response = client.get(f"{settings.API_V1_STR}/test_collections/runner_options")

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"available": False, "options": [], "help": None}


def test_read_runner_options_includes_help(client: TestClient) -> None:
    with (
        patch(RUNNER_OPTIONS_LOADER, return_value={"timeout"}),
        patch(RUNNER_HELP_LOADER, return_value="--timeout  seconds to wait"),
    ):
        response = client.get(f"{settings.API_V1_STR}/test_collections/runner_options")

    assert response.json()["help"] == "--timeout  seconds to wait"
