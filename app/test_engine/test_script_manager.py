#
# Copyright (c) 2025 Project CHIP Authors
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
import logging
import sys
from typing import Optional, Type

from sqlalchemy.orm import Session

from app.models import (
    TestCaseExecution,
    TestCaseMetadata,
    TestRunExecution,
    TestStepExecution,
    TestSuiteExecution,
    TestSuiteMetadata,
)
from app.schemas.test_collections import (
    CustomFileChanges,
    RescanChanges,
    ScriptError,
)
from app.schemas.test_selection import (
    TestCaseSelection,
    TestSelection,
    TestSuiteSelection,
)
from app.singleton import Singleton
from app.test_engine.models.test_run import TestRun

from .models import TestCase, TestSuite
from .models.test_declarations import (
    TestCaseDeclaration,
    TestCollectionDeclaration,
    TestSuiteDeclaration,
)
from .test_collection_diff import diff_custom_files, diff_test_collections
from .test_collection_discovery import discover_test_collections

# Type alias:
TestSuiteClassType = Type[TestSuite]
TestCaseClassType = Type[TestCase]


def _refresh_custom_yaml():
    """Re-read the custom YAML folder. Returns (refresh_done, previous collection).

    Not done when the YAML test module is not available (DRY_RUN mode).
    """
    try:
        from test_collections.matter.sdk_tests.support import yaml_tests
    except ImportError:
        return False, None
    return True, yaml_tests.refresh_custom_yaml_collection()


def _restore_custom_yaml(previous) -> None:
    from test_collections.matter.sdk_tests.support import yaml_tests

    yaml_tests.set_custom_collection(previous)


def _snapshot_custom_files() -> Optional[dict[str, str]]:
    """Content hashes of the custom/ Python files, None if they cannot be read.

    None as well when the Python testing module is not available (DRY_RUN mode).
    """
    try:
        from test_collections.matter.sdk_tests.support.python_testing.list_python_tests_classes import (  # noqa: E501
            snapshot_custom_files,
        )
    except ImportError:
        return None

    try:
        return snapshot_custom_files()
    except OSError as e:
        logging.warning(f"Could not read the custom/ folder: {e}")
        return None


def _custom_file_changes(
    before: Optional[dict[str, str]], after: Optional[dict[str, str]]
) -> CustomFileChanges:
    """Files added, modified or removed in custom/ between two snapshots.

    Empty when either snapshot is missing: without a baseline, nothing can be said
    about what changed.
    """
    if before is None or after is None:
        return CustomFileChanges()

    try:
        from test_collections.matter.sdk_tests.support.python_testing.list_python_tests_classes import (  # noqa: E501
            sdk_modules_replaced_by_name,
        )

        replacing_sdk = sdk_modules_replaced_by_name(set(before) | set(after))
    except (ImportError, OSError) as e:
        logging.warning(f"Could not check custom/ for SDK modules it replaces: {e}")
        replacing_sdk = set()
    return diff_custom_files(before, after, replacing_sdk)


class TestNotFound(Exception):
    __test__ = False


class TestCollectionNotFound(TestNotFound):
    __test__ = False


class TestSuiteNotFound(TestNotFound):
    __test__ = False


class TestCaseNotFound(TestNotFound):
    __test__ = False


class TestScriptManager(object, metaclass=Singleton):
    __test__ = False

    test_collections: dict[str, TestCollectionDeclaration]

    def __init__(self) -> None:
        """
        Dynamically discover test collections, ignoring internal test collections.

        Note: Python test collections are initialized separately:
        - In production: via FastAPI startup event (app/main.py)
        - In tests: via conftest.py initialization
        """
        self._python_tests_initialized = False
        # Content hashes of custom/*.py as of the last (re)scan, to report what a
        # rescan changed there. None until Python tests have been initialized.
        self._custom_files_snapshot: Optional[dict[str, str]] = None
        self.test_collections = self._discover_test_collections()

    async def initialize_python_tests(self) -> None:
        """
        Initialize Python test collections with optimized container usage.

        This should be called once during application startup to ensure
        Python test collections are properly initialized without blocking
        the initial import process.
        """
        try:
            # Import the initialize function from python_testing
            from test_collections.matter.sdk_tests.support.python_testing import (
                initialize_python_tests,
            )

            # Always run initialization during FastAPI startup to ensure collections
            # are available
            await initialize_python_tests()
            self._custom_files_snapshot = _snapshot_custom_files()

            # Refresh test collections to include the initialized Python collections
            # Use same discovery logic as constructor
            self.test_collections = self._discover_test_collections()

            self._python_tests_initialized = True

        except ImportError as e:
            # Handle case where python_testing module is not available
            # (e.g., DRY_RUN mode)
            logging.warning(f"Python testing module not available: {e}")
        except Exception as e:
            logging.error(f"Failed to initialize Python tests: {e}")
            raise

    async def rescan(self) -> RescanChanges:
        """
        Re-run test collection discovery/registration in-process.

        This re-generates the Python test JSON files and re-reads the custom
        YAML folder (picking up side-loaded additions/edits to custom test
        scripts) and re-discovers all test
        collections, without requiring a backend restart.

        If rescanning fails, the previously loaded test collections are kept
        so the backend remains usable, and the error is re-raised for the
        caller to report.

        Returns the test cases added, modified and removed by the rescan, plus
        any test scripts that could not be parsed (those are skipped, they do
        not fail the rescan).
        """
        previous_test_collections = self.test_collections
        script_errors: list[ScriptError] = []

        try:
            # This import only fails with ImportError when the python_testing
            # package itself doesn't expose initialize_python_tests (e.g.
            # DRY_RUN mode, where .test_manager is never imported). It must
            # stay isolated from the call below: an ImportError raised while
            # *running* initialize_python_tests() (e.g. a bad import in a
            # side-loaded script) means initialization genuinely failed and
            # must trigger the rollback in the except block further down,
            # not be mistaken for "module not available".
            from test_collections.matter.sdk_tests.support.python_testing import (
                initialize_python_tests,
            )
        except ImportError as e:
            logging.warning(f"Python testing module not available: {e}")
            self.test_collections = self._discover_test_collections()
            return diff_test_collections(
                previous_test_collections, self.test_collections
            )

        yaml_refreshed = False
        previous_custom_yaml = None
        try:
            # Custom YAML tests are loaded once at import time; re-read them.
            yaml_refreshed, previous_custom_yaml = _refresh_custom_yaml()
            await initialize_python_tests(script_errors=script_errors)
            self.test_collections = self._discover_test_collections()
            self._python_tests_initialized = True
            custom_files_after = _snapshot_custom_files()

        except Exception as e:
            logging.error(f"Failed to rescan test collections: {e}")
            self.test_collections = previous_test_collections
            if yaml_refreshed:
                _restore_custom_yaml(previous_custom_yaml)
            raise

        custom_files = _custom_file_changes(
            self._custom_files_snapshot, custom_files_after
        )
        self._custom_files_snapshot = custom_files_after

        return diff_test_collections(
            previous_test_collections,
            self.test_collections,
            script_errors,
            custom_files,
        )

    def _discover_test_collections(self) -> dict[str, TestCollectionDeclaration]:
        if "pytest" in sys.modules:
            # In test environment, discover all collections (same as conftest.py)
            return discover_test_collections(disabled_collections=[])
        else:
            # In production, use default discovery
            return discover_test_collections()

    def pending_test_suite_executions_for_selected_tests(
        self, selected_tests: TestSelection
    ) -> list[TestSuiteExecution]:
        """
        This will create and associate pending test suites and test cases, based on the
        selected test cases.
        """
        result = []

        # Create models within each selected Test Collection
        for test_collection_name in selected_tests.keys():
            # Lookup selected test collection:
            test_collection = self.test_collections[test_collection_name]

            test_suites = self.__pending_test_suites_for_test_collection(
                test_collection=test_collection,
                selected_test_suites=selected_tests[test_collection_name],
            )
            result.extend(test_suites)

        return result

    def __pending_test_suites_for_test_collection(
        self,
        test_collection: TestCollectionDeclaration,
        selected_test_suites: dict[str, dict],
    ) -> list[TestSuiteExecution]:
        # Return Value
        test_suites = []

        # Unwrap the Selected Test Suites (and create models for each)
        for test_suite_id in selected_test_suites.keys():
            # Lookup selected test suite
            if test_suite_id not in test_collection.test_suites.keys():
                raise TestSuiteNotFound(f"Could not find test suite: {test_suite_id}")

            test_suite = test_collection.test_suites[test_suite_id]

            # Create pending test suite
            test_suite_execution = self.__pending_test_suite_execution(
                test_suite, test_collection
            )

            # Create pending test cases
            test_cases = self.___pending_test_cases_for_test_suite(
                test_suite=test_suite,
                selected_test_cases=selected_test_suites[test_suite_id],
            )

            # Add test cases to test suite
            test_suite_execution.test_case_executions.extend(test_cases)

            test_suites.append(test_suite_execution)

        return test_suites

    def __pending_test_suite_execution(
        self,
        test_suite: TestSuiteDeclaration,
        test_collection: TestCollectionDeclaration,
    ) -> TestSuiteExecution:
        """
        This will create a DB entry for test suite.
        """

        # Existing test suite not found creating a new one.
        metadata = self.__find_or_create_test_suite_metadata(test_suite=test_suite)

        test_suite_execution = TestSuiteExecution(
            public_id=metadata.public_id,
            test_suite_metadata=metadata,
            collection_id=test_collection.name,
            mandatory=test_suite.mandatory,
        )
        return test_suite_execution

    def ___pending_test_cases_for_test_suite(
        self,
        test_suite: TestSuiteDeclaration,
        selected_test_cases: dict[str, int],
    ) -> list[TestCaseExecution]:
        # Return Value
        suite_test_cases = []
        for test_case_id, iterations in selected_test_cases.items():
            # Create pending test cases for each iteration
            test_case_declaration = self.__test_case_declaration(
                public_id=test_case_id, test_suite_declaration=test_suite
            )
            test_cases = []

            test_cases = self.__pending_test_cases_for_iterations(
                test_case=test_case_declaration, iterations=iterations
            )
            suite_test_cases.extend(test_cases)

        return suite_test_cases

    def __pending_test_cases_for_iterations(
        self, test_case: TestCaseDeclaration, iterations: int
    ) -> list[TestCaseExecution]:
        """
        This will create and associate pending test case executions, based on the number
        of iterations.
        """
        metadata = self.__find_or_create_test_case_metadata(test_case=test_case)
        test_cases = []
        for _ in range(0, iterations):
            test_case_execution = TestCaseExecution(
                public_id=metadata.public_id,
                test_case_metadata=metadata,
            )
            test_cases.append(test_case_execution)

        return test_cases

    def __find_or_create_test_suite_metadata(
        self, test_suite: TestSuiteDeclaration
    ) -> TestSuiteMetadata:
        """
        Based on test suite class reference, return a TestSuiteMetadata record.
        This will check for existing record, and validate the source hash and version.
        If no match is found, a new updated record will be created
        """

        # TODO: implement real hash check
        source_hash = "de7f3c1390cd283f91f74a334aaf0ec3"

        # TODO: check if metadata exists before creating
        return TestSuiteMetadata(**test_suite.metadata, source_hash=source_hash)

    def __find_or_create_test_case_metadata(
        self, test_case: TestCaseDeclaration
    ) -> TestCaseMetadata:
        """
        Based on test case class reference, return a TestCaseMetadata record.
        This will check for existing record, and validate the source hash and version.
        If no match is found, a new updated record will be created
        """

        # TODO: implement real hash check
        source_hash = "de7f3c1390cd283f91f74a334aaf0ec3"

        # TODO: check if metadata exists before creating
        return TestCaseMetadata(**test_case.metadata, source_hash=source_hash)

    def get_test_run(
        self,
        db: Session,
        test_run_execution: TestRunExecution,
    ) -> TestRun:
        test_run = TestRun(test_run_execution)
        self.__load_test_run_test_suites(db=db, test_run=test_run)
        return test_run

    def __load_test_run_test_suites(self, db: Session, test_run: TestRun) -> None:
        test_run.test_suites = []
        for test_suite_execution in test_run.test_run_execution.test_suite_executions:
            # TODO: error handling for TestSuite Missing
            # TODO: Security: Validate TestSuite format with regex,
            # cannot allow arbitrary strings.
            test_suite_declaration = self.__test_suite_declaration(
                test_suite_execution.public_id
            )
            TestSuiteClass = test_suite_declaration.class_ref
            test_suite = TestSuiteClass(test_suite_execution=test_suite_execution)
            self.__load_test_suite_test_cases(
                db,
                test_suite=test_suite,
                test_suite_declaration=test_suite_declaration,
                test_case_executions=test_suite_execution.test_case_executions,
            )
            test_run.test_suites.append(test_suite)

    def __test_suite_declaration(self, public_id: str) -> TestSuiteDeclaration:
        # search all collections for test suite
        for collection in self.test_collections.values():
            if public_id in collection.test_suites.keys():
                return collection.test_suites[public_id]

        raise TestSuiteNotFound(
            f"Could not find test_suite with public id: {public_id}"
        )

    def __test_case_declaration(
        self, public_id: str, test_suite_declaration: TestSuiteDeclaration
    ) -> TestCaseDeclaration:
        if public_id not in test_suite_declaration.test_cases.keys():
            raise TestCaseNotFound(
                f"Could not find test_suite with public id: {public_id}"
            )

        return test_suite_declaration.test_cases[public_id]

    def __load_test_suite_test_cases(
        self,
        db: Session,
        test_suite: TestSuite,
        test_suite_declaration: TestSuiteDeclaration,
        test_case_executions: list[TestCaseExecution],
    ) -> None:
        test_suite.test_cases = []

        for test_case_execution in test_case_executions:
            # TODO: request correct TestCase from TestScriptManager
            test_case_declaration = self.__test_case_declaration(
                test_case_execution.public_id,
                test_suite_declaration=test_suite_declaration,
            )
            test_case_class = test_case_declaration.class_ref
            test_case = test_case_class(test_case_execution=test_case_execution)
            self.create_pending_teststeps_execution(db, test_case, test_case_execution)
            test_suite.test_cases.append(test_case)

    def create_pending_teststeps_execution(
        self,
        db: Session,
        test_case: TestCase,
        test_case_execution: TestCaseExecution,
    ) -> None:
        execution_index = 0
        for test_step in test_case.test_steps:
            test_step_execution = TestStepExecution(
                title=test_step.name,
                execution_index=execution_index,
                test_case_execution_id=test_case_execution.id,
            )
            db.add(test_step_execution)
            test_step.test_step_execution = test_step_execution
            execution_index += 1
        db.commit()

    def available_test_suites(self) -> dict:
        return self.test_collections

    def validate_test_selection(self, selection: TestSelection) -> None:
        for selected_collection_name in selection.keys():
            # Check collection is in test_collections
            if selected_collection_name not in self.test_collections.keys():
                raise TestCollectionNotFound(
                    "Could not find selected test collection with name: "
                    + selected_collection_name
                )

            self.__validate_test_suite_selection_in_collection(
                selection=selection[selected_collection_name],
                collection=self.test_collections[selected_collection_name],
            )

    def __validate_test_suite_selection_in_collection(
        self,
        selection: TestSuiteSelection,
        collection: TestCollectionDeclaration,
    ) -> None:
        for selected_test_suite_id in selection.keys():
            if selected_test_suite_id not in collection.test_suites.keys():
                raise TestSuiteNotFound(
                    "Could not find selected test suite with public id: "
                    + str(selected_test_suite_id)
                )

            self.__validate_test_case_selection_in_collection(
                selection=selection[selected_test_suite_id],
                collection=collection.test_suites[selected_test_suite_id],
            )

    def __validate_test_case_selection_in_collection(
        self,
        selection: TestCaseSelection,
        collection: TestSuiteDeclaration,
    ) -> None:
        for selected_test_case_id in selection.keys():
            if selected_test_case_id not in collection.test_cases.keys():
                raise TestCaseNotFound(
                    "Could not find selected test case with public id: "
                    + str(selected_test_case_id)
                )


test_script_manager: TestScriptManager = TestScriptManager()
