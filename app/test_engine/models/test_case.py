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
import math
from asyncio import CancelledError
from typing import Any, List, Optional, Union

from app.models import Project, TestCaseExecution, TestStateEnum
from app.test_engine.logger import test_engine_logger as logger
from app.test_engine.models.utils import LogSeparator
from app.test_engine.test_observable import TestObservable
from app.test_engine.test_observer import Observer

from .test_metadata import TestMetadata
from .test_step import TestStep

CUSTOM_TEST_IDENTIFIER = "custom"


def json_safe_default(value: Any) -> Any:
    """Return the value when the API can publish it as JSON, otherwise None (unknown).

    The JSON response rejects non-finite floats (nan, inf), so a single such default
    would make the whole test collections response fail. This also covers values nested in
    lists and dicts, and types JSON has no form for.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        items = [json_safe_default(item) for item in value]
        return items if all(a is b or a == b for a, b in zip(items, value)) else None
    if isinstance(value, dict):
        entries = {key: json_safe_default(item) for key, item in value.items()}
        keys_are_strings = all(isinstance(key, str) for key in value)
        same = all(entries[key] is value[key] or entries[key] == value[key] for key in value)
        return entries if keys_are_strings and same else None
    return None


def infer_parameter_type(value: Any) -> Optional[str]:
    """Name the type of a parameter default, or None when it is unknown.

    The names follow the typed arguments of the SDK test runner (bool-arg, int-arg,
    float-arg, string-arg and json-arg).
    """
    # bool must be checked before int, since bool is a subclass of int.
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, dict)):
        return "json"
    return None


class TestCase(TestObservable):
    """
    TestCase is a run-time object for a test case
    """

    __test__ = False  # Needed to indicate to PyTest that this is not a "test"

    metadata: TestMetadata

    # TODO(#490): Need to be refactored to support real PIXIT format
    # Default test parameters are declared as class variables,
    # instance property will return runtime test_parameters.
    @classmethod
    def default_test_parameters(cls) -> dict[str, Any]:
        return {}

    @classmethod
    def test_parameters_info(cls) -> list[dict[str, Any]]:
        """Describe the parameters this test accepts, for the test collections API.

        Each entry has a name, a default value (None when there is none) and a type
        (None when unknown). Subclasses override this when they know more than the
        defaults, such as a declared type.
        """
        return [
            {
                "name": name,
                "default": json_safe_default(value),
                "type": infer_parameter_type(json_safe_default(value)),
            }
            for name, value in cls.default_test_parameters().items()
        ]

    @property
    def test_parameters(self) -> dict[str, Any]:
        test_parameters = self.default_test_parameters()

        if self.config and self.config.get("test_parameters"):
            test_parameters |= self.config.get("test_parameters")  # type: ignore

        return test_parameters

    def __init__(self, test_case_execution: TestCaseExecution):
        super().__init__()
        self.test_case_execution = test_case_execution
        self.current_test_step_index = 0
        self.test_steps: List[TestStep] = []
        self.create_test_steps()
        self.__state = TestStateEnum.PENDING
        self.errors: List[str] = []
        self.analytics: dict[str, str] = {}  # Move to dictionary

    # Make pics a class method as they are mostly needed at class level.
    @classmethod
    def pics(cls) -> set[str]:
        return set()

    @property
    def project(self) -> Project:
        """Convenience getter to access project with settings.

        Returns:
            Project: project in which test case is being executed
        """
        return self.test_case_execution.test_suite_execution.test_run_execution.project

    @property
    def config(self) -> dict:
        """Get configuration for test case.

        Returns execution_config if available (temporary override from CLI),
        otherwise returns project.config (persistent configuration).
        """
        test_run_execution = (
            self.test_case_execution.test_suite_execution.test_run_execution
        )
        if test_run_execution.execution_config is not None:
            return test_run_execution.execution_config
        return self.project.config

    @property
    def state(self) -> TestStateEnum:
        return self.__state

    @state.setter
    def state(self, value: TestStateEnum) -> None:
        if self.__state != value:
            self.__state = value
            self.notify()

    def record_error(self, msg: str) -> None:
        self.errors.append(msg)
        logger.error(f"Test Case Error: {msg}")
        self.notify()

    def subscribe(self, observers: List[Observer]) -> None:
        super().subscribe(observers)
        self.__subscribe_test_steps(observers)

    def __subscribe_test_steps(self, observers: List[Observer]) -> None:
        for test_step in self.test_steps:
            test_step.subscribe(observers)

    def unsubscribe(self, observers: List[Observer]) -> None:
        super().unsubscribe(observers)
        self.__unsubscribe_test_steps(observers)

    def __unsubscribe_test_steps(self, observers: List[Observer]) -> None:
        for test_step in self.test_steps:
            test_step.unsubscribe(observers)

    @classmethod
    def public_id(cls) -> str:
        return cls.metadata["public_id"]

    @property
    def current_test_step(self) -> TestStep:
        return self.test_steps[self.current_test_step_index]

    def __compute_state(self) -> TestStateEnum:
        """
        State is computed based on test_case errors and test step state.
        """
        if self.errors is not None and len(self.errors) > 0:
            return TestStateEnum.ERROR

        # Test cases that have already been marked as not applicable should not
        # change state
        if self.state == TestStateEnum.NOT_APPLICABLE:
            return TestStateEnum.NOT_APPLICABLE

        # Note: These loops cannot be easily coalesced as we need to iterate through
        # and assign Test Case State in order.
        if self.any_steps_with_state(TestStateEnum.CANCELLED):
            return TestStateEnum.CANCELLED

        if self.any_steps_with_state(TestStateEnum.ERROR):
            return TestStateEnum.ERROR

        if self.any_steps_with_state(TestStateEnum.FAILED):
            return TestStateEnum.FAILED

        if self.any_steps_with_state(TestStateEnum.PENDING):
            return TestStateEnum.PENDING

        return TestStateEnum.PASSED

    def any_steps_with_state(self, state: TestStateEnum) -> bool:
        return any(ts.state == state for ts in self.test_steps)

    def completed(self) -> bool:
        return self.state not in [
            TestStateEnum.PENDING,
            TestStateEnum.EXECUTING,
            TestStateEnum.NOT_APPLICABLE,
        ]

    def __cancel_remaning_test_steps(self) -> None:
        for step in self.test_steps:
            step.cancel()

    def cancel(self) -> None:
        # Only cancel if test case is not already completed
        if self.completed():
            return

        # Cancel remaning test_steps
        self.__cancel_remaning_test_steps()

        logger.info("Cancel test case")
        self.mark_as_completed()

    def mark_as_completed(self) -> None:
        if self.completed():
            return
        self.state = self.__compute_state()
        logger.info(
            f"Test Case Completed [{self.state.name}]: {self.metadata['title']}"
        )
        self.__print_log_separator()

    def mark_as_executing(self) -> None:
        self.state = TestStateEnum.EXECUTING
        self.__print_log_separator()
        logger.info(f"Executing Test Case: {self.metadata['title']}")

    ###
    # Running with error handling
    ###
    async def run(self) -> None:
        self.mark_as_executing()
        if await self.__setup_catch_errors():
            await self.__execute_catch_errors()

        await self.__cleanup_catch_errors()
        self.mark_as_completed()

    async def __setup_catch_errors(self) -> bool:
        try:
            await self.setup()
            return True

        # CancelledError needs to be raised again, as it is handled in the runner
        except CancelledError:
            self.cancel()
            # if cancelled during setup we still call cleanup()
            await self.__cleanup_catch_errors()
            raise

        # All other exceptions will cause test case error immediately
        except Exception as e:
            error = (
                "Error occurred during setup of test case "
                + f"{self.metadata['public_id']}. {e}"
            )
            self.record_error(error)
            return False

    async def __execute_catch_errors(self) -> None:
        try:
            # We need to mark the first test step as executing, as self.execute() will
            # only handle the step transitions.
            self.current_test_step.mark_as_executing()
            await self.execute()

        # CancelledError needs to be raised again, as it is handled in the runner
        except CancelledError:
            self.cancel()  # This will as set current_test_step as cancelled
            # if cancelled during execute we still call cleanup()
            await self.__cleanup_catch_errors()
            raise

        # All other exceptions will cause test case error immediately
        except Exception as e:
            error = (
                "Error occurred during execution of test case "
                + f"{self.metadata['public_id']}. {e}"
            )
            # Record error on test_step during execute
            self.current_test_step.record_error(error)

        # Always mark the last step as completed.
        finally:
            self.current_test_step.mark_as_completed()

    async def __cleanup_catch_errors(self) -> None:
        try:
            await self.cleanup()

        # CancelledError needs to be raised again, as it is handled in the runner
        except CancelledError:
            self.cancel()
            raise

        # All other exceptions will cause test case error immediately
        except Exception as e:
            error = (
                "Error occurred during cleanup of test case "
                + f"{self.metadata['public_id']}. {e}"
            )
            self.record_error(error)

    ###
    # Helpers
    ###

    def mark_step_failure(self, msg: Union[str, Exception]) -> None:
        message = "The failure message parameter \
            must be of type 'str' or 'Exception'"
        if isinstance(msg, str):
            message = msg
        elif isinstance(msg, Exception):
            message = str(msg)

        self.current_test_step.append_failure(message)

    def mark_as_not_applicable(self) -> None:
        self.state = TestStateEnum.NOT_APPLICABLE
        logger.warning(f"Test Case Not Applicable: {self.metadata['public_id']}")

    def next_step(self) -> None:
        if self.current_test_step_index + 1 >= len(self.test_steps):
            return

        # mark old step as complete
        old_step = self.current_test_step
        if old_step.state == TestStateEnum.EXECUTING:
            old_step.mark_as_completed()

        # update current step
        self.current_test_step_index += 1
        self.current_test_step.mark_as_executing()

    def __print_log_separator(self) -> None:
        logger.info(LogSeparator.TEST_CASE.value)

    ###
    # Below is expected to be overridden by each test script
    ###
    def create_test_steps(self) -> None:
        raise NotImplementedError  # Must be overridden by subclass

    async def setup(self) -> None:
        raise NotImplementedError  # Must be overridden by subclass

    async def execute(self) -> None:
        raise NotImplementedError  # Must be overridden by subclass

    async def cleanup(self) -> None:
        raise NotImplementedError  # Must be overridden by subclass
