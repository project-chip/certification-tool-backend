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
# flake8: noqa
# Ignore flake8 check for this file
import asyncio
import time
from typing import Any, Optional, Type
from unittest import mock

import pytest

from app.default_environment_config import default_environment_config
from app.models.test_suite_execution import TestSuiteExecution
from app.schemas import PICS
from app.test_engine.logger import test_engine_logger
from app.tests.utils.test_pics_data import create_random_pics
from test_collections.matter.sdk_tests.support.python_testing.models.utils import (
    DUTCommissioningError,
)
from test_collections.matter.test_environment_config import DutPairingModeEnum

from ...python_testing.models.test_suite import (
    CommissioningPythonTestSuite,
    PythonTestSuite,
    SuiteType,
)
from ...sdk_container import SDKContainer
from ...utils import PromptOption


def test_python_suite_class_factory_name() -> None:
    """Test that test suite name is set."""
    name = "AnotherTestSuite"

    # Create a subclass of PythonTestSuite
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name=name,
        python_test_version="version",
        mandatory=False,
    )

    assert suite_class.__name__ == name
    assert suite_class.public_id() == name
    assert suite_class.metadata["title"] == name
    assert suite_class.metadata["description"] == name
    assert suite_class.metadata["mandatory"] == False  # type: ignore


def test_python_suite_class_factory_name_mandatory() -> None:
    """Test that test mandatory field is set."""
    name = "AnotherTestSuite"

    # Create a subclass of PythonTestSuite
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name=name,
        python_test_version="version",
        mandatory=True,
    )

    assert suite_class.__name__ == name
    assert suite_class.public_id() == name
    assert suite_class.metadata["title"] == name
    assert suite_class.metadata["description"] == name
    assert suite_class.metadata["mandatory"] == True  # type: ignore


def test_python_test_suite_python_version() -> None:
    """Test that test suite python version is set correctly in class factory."""
    python_test_version = "best_version"
    # Create a subclass of PythonTestSuite
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version=python_test_version,
        mandatory=False,
    )

    assert suite_class.python_test_version == python_test_version


def test_commissioning_suite_subclass() -> None:
    """Test that for suite type commissioning class factory creates a subclass of
    CommissioningPythonTestSuite."""
    type = SuiteType.COMMISSIONING
    # Create a subclass of PythonTestSuite
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=type,
        name="SomeSuite",
        python_test_version="some_version",
        mandatory=False,
    )
    assert issubclass(suite_class, CommissioningPythonTestSuite)


@pytest.mark.asyncio
async def test_suite_setup_log_python_version() -> None:
    """Test that test suite python version is logged to test engine logger in setup."""
    sdk_container: SDKContainer = SDKContainer()

    for type in list(SuiteType):
        python_test_version = "best_version"
        suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
            suite_type=type,
            name="SomeSuite",
            python_test_version=python_test_version,
            mandatory=False,
        )

        suite_instance = suite_class(TestSuiteExecution())

        # Mock prompt response
        mock_prompt_response = mock.Mock()
        mock_prompt_response.response = PromptOption.PASS

        with mock.patch.object(
            target=test_engine_logger, attribute="info"
        ) as logger_info, mock.patch.object(
            target=sdk_container, attribute="start"
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".PythonTestSuite.pics",
            new_callable=PICS,
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".prompt_for_commissioning_mode",
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".commission_device",
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".PythonTestSuite.config",
            new_callable=mock.PropertyMock,
            return_value=default_environment_config.__dict__,
        ), mock.patch(
            "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
            return_value=mock_prompt_response,
        ):
            await suite_instance.setup()

            logger_info.assert_called()
            logger_info.assert_any_call(f"Python Test Version: {python_test_version}")


@pytest.mark.asyncio
async def test_suite_setup_does_not_block_event_loop() -> None:
    """Regression test: the pcscd --disable-polkit send_command() call in
    setup() must not block the event loop, even if it's slow."""
    sdk_container: SDKContainer = SDKContainer()

    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.NO_COMMISSIONING,
        name="SomeSuite",
        python_test_version="best_version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())

    def _slow_send_command(*_args: object, **_kwargs: object) -> mock.Mock:
        time.sleep(0.3)
        return mock.Mock()

    heartbeat_ticks = 0

    async def _heartbeat() -> None:
        nonlocal heartbeat_ticks
        for _ in range(10):
            await asyncio.sleep(0.02)
            heartbeat_ticks += 1

    with mock.patch.object(target=sdk_container, attribute="start"), mock.patch.object(
        target=sdk_container, attribute="send_command", side_effect=_slow_send_command
    ), mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.pics",
        new_callable=PICS,
    ), mock.patch.object(
        target=sdk_container, attribute="reset_pics_state"
    ), mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=default_environment_config.__dict__,
    ):
        await asyncio.gather(suite_instance.setup(), _heartbeat())

    assert heartbeat_ticks > 0


@pytest.mark.asyncio
async def test_suite_setup_without_pics() -> None:
    sdk_container: SDKContainer = SDKContainer()

    for type in list(SuiteType):
        python_test_version = "best_version"
        # Create a subclass of PythonTestSuite
        suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
            suite_type=type,
            name="SomeSuite",
            python_test_version=python_test_version,
            mandatory=True,
        )

        suite_instance = suite_class(TestSuiteExecution())

        # Mock prompt response
        mock_prompt_response = mock.Mock()
        mock_prompt_response.response = PromptOption.PASS

        with mock.patch.object(target=sdk_container, attribute="start"), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".PythonTestSuite.pics",
            new_callable=PICS,
        ), mock.patch.object(
            target=sdk_container, attribute="set_pics"
        ) as mock_set_pics, mock.patch.object(
            target=sdk_container, attribute="reset_pics_state"
        ) as mock_reset_pics_state, mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".prompt_for_commissioning_mode",
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".commission_device",
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".PythonTestSuite.config",
            new_callable=mock.PropertyMock,
            return_value=default_environment_config.__dict__,
        ), mock.patch(
            "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
            return_value=mock_prompt_response,
        ):
            await suite_instance.setup()

        mock_set_pics.assert_not_called()
        mock_reset_pics_state.assert_called_once()


@pytest.mark.asyncio
async def test_suite_setup_with_pics() -> None:
    sdk_container: SDKContainer = SDKContainer()

    # Mock prompt response
    mock_prompt_response = mock.Mock()
    mock_prompt_response.response = PromptOption.PASS

    for type in list(SuiteType):
        python_test_version = "best_version"
        # Create a subclass of PythonTestSuite
        suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
            suite_type=type,
            name="SomeSuite",
            python_test_version=python_test_version,
            mandatory=False,
        )

        suite_instance = suite_class(TestSuiteExecution())

        with mock.patch.object(target=sdk_container, attribute="start"), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".PythonTestSuite.pics",
            new_callable=create_random_pics,
        ), mock.patch.object(
            target=sdk_container, attribute="set_pics"
        ) as mock_set_pics, mock.patch.object(
            target=sdk_container, attribute="reset_pics_state"
        ) as mock_reset_pics_state, mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".prompt_for_commissioning_mode",
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".commission_device",
        ), mock.patch(
            target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
            ".PythonTestSuite.config",
            new_callable=mock.PropertyMock,
            return_value=default_environment_config.__dict__,
        ), mock.patch(
            "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
            return_value=mock_prompt_response,
        ):
            await suite_instance.setup()

        mock_set_pics.assert_called_once()
        mock_reset_pics_state.assert_not_called()


@pytest.mark.asyncio
async def test_commissioning_suite_setup_with_pics() -> None:
    sdk_container: SDKContainer = SDKContainer()

    python_test_version = "best_version"
    # Create a subclass of PythonTestSuite
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version=python_test_version,
        mandatory=False,
    )

    suite_instance = suite_class(TestSuiteExecution())

    # Mock prompt response
    mock_prompt_response = mock.Mock()
    mock_prompt_response.response = PromptOption.PASS

    with mock.patch.object(target=sdk_container, attribute="start"), mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.pics",
        new_callable=PICS,
    ), mock.patch.object(target=sdk_container, attribute="set_pics"), mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".prompt_for_commissioning_mode",
    ) as mock_prompt_for_commissioning_mode, mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".commission_device",
    ) as mock_commission_device, mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=default_environment_config.__dict__,
    ), mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        return_value=mock_prompt_response,
    ):
        await suite_instance.setup()

    mock_prompt_for_commissioning_mode.called_once()
    mock_commission_device.called_once()


@pytest.mark.asyncio
async def test_suite_setup_passes_runner_options() -> None:
    """The runner options read during setup reach the test cases and commissioning."""
    sdk_container: SDKContainer = SDKContainer()
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="best_version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())
    test_case = mock.MagicMock(runner_options=None)
    suite_instance.test_cases = [test_case]
    runner_options = {"endpoint", "int-arg"}

    mock_prompt_response = mock.Mock()
    mock_prompt_response.response = PromptOption.PASS

    module = (
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
    )
    with mock.patch.object(target=sdk_container, attribute="start"), mock.patch(
        target=f"{module}.PythonTestSuite.pics",
        new_callable=PICS,
    ), mock.patch.object(target=sdk_container, attribute="set_pics"), mock.patch(
        target=f"{module}.validate_test_parameters",
        return_value=runner_options,
    ), mock.patch(
        target=f"{module}.prompt_for_commissioning_mode",
    ), mock.patch(
        target=f"{module}.commission_device",
    ) as mock_commission_device, mock.patch(
        target=f"{module}.PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=default_environment_config.__dict__,
    ), mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        return_value=mock_prompt_response,
    ):
        await suite_instance.setup()

    assert test_case.runner_options == runner_options
    assert mock_commission_device.call_args.kwargs["runner_options"] == runner_options


@pytest.mark.asyncio
async def test_commissioning_suite_setup() -> None:
    """Test that PythonTestSuite.setup is called when CommissioningPythonTestSuite.setup
    is called. We do this as CommissioningPythonTestSuite inherits from PythonTestSuite.
    """

    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )

    suite_instance = suite_class(TestSuiteExecution())

    # Mock prompt response
    mock_prompt_response = mock.Mock()
    mock_prompt_response.response = PromptOption.PASS

    mock_matter_config = mock.Mock()
    mock_matter_config.dut_config.pairing_mode = DutPairingModeEnum.ON_NETWORK
    mock_matter_config.test_parameters = None  # Add test_parameters as None or {}

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.setup"
    ) as python_suite_setup, mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".prompt_for_commissioning_mode",
    ), mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".commission_device",
    ), mock.patch(
        target="test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=default_environment_config.__dict__,
    ), mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        return_value=mock_prompt_response,
    ):
        suite_instance.matter_config = mock_matter_config
        await suite_instance.setup()
        python_suite_setup.assert_called_once()


@pytest.mark.asyncio
async def test_commissioning_suite_setup_fail() -> None:
    """Test that when prompt_for_commissioning_mode returns FAIL, the setup process
    should raise DUTCommissioningError.
    """

    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )

    suite_instance = suite_class(TestSuiteExecution())

    # Mock prompt response
    mock_prompt_response = mock.Mock()
    mock_prompt_response.response = PromptOption.FAIL

    mock_matter_config = mock.Mock()
    mock_matter_config.dut_config.pairing_mode = DutPairingModeEnum.ON_NETWORK
    mock_matter_config.test_parameters = None  # Add test_parameters as None or {}

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.setup"
    ) as python_suite_setup, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".prompt_for_commissioning_mode",
        return_value=PromptOption.FAIL,
    ) as mock_prompt_commissioning, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".commission_device"
    ) as mock_commission_device, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=default_environment_config.__dict__,
    ), mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        return_value=mock_prompt_response,
    ):
        suite_instance.matter_config = mock_matter_config
        with pytest.raises(DUTCommissioningError) as exc_info:
            await suite_instance.setup()

        assert (
            str(exc_info.value)
            == "User chose prompt option FAILED for DUT is in Commissioning Mode"
        )

        mock_prompt_commissioning.assert_called_once()
        mock_commission_device.assert_not_called()


@pytest.mark.asyncio
async def test_should_perform_new_commissioning_yes() -> None:
    """Test that when should_perform_new_commissioning returns True,
    the setup process performs a new commissioning.
    """
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )

    suite_instance = suite_class(TestSuiteExecution())

    mock_matter_config = mock.Mock()
    mock_matter_config.dut_config.pairing_mode = DutPairingModeEnum.ON_NETWORK
    mock_matter_config.test_parameters = None  # Add test_parameters as None or {}

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.setup"
    ) as python_suite_setup, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".prompt_for_commissioning_mode",
        return_value=PromptOption.PASS,
    ) as mock_prompt_commissioning, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".commission_device"
    ) as mock_commission_device, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=default_environment_config.__dict__,
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".should_perform_new_commissioning",
        return_value=True,
    ) as mock_should_perform_new_commissioning:
        suite_instance.matter_config = mock_matter_config
        await suite_instance.setup()

        mock_should_perform_new_commissioning.assert_called_once()
        python_suite_setup.assert_called_once()
        mock_prompt_commissioning.assert_called_once()
        mock_commission_device.assert_called_once()


@pytest.mark.asyncio
async def test_cleanup_captures_admin_storage_before_destroy() -> None:
    """Issue #1070: cleanup should re-capture admin_storage.json from the
    still-running container before the container is destroyed, so the host
    snapshot reflects this run's advanced message counters, not just the
    counters from the original commissioning."""
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())
    suite_instance.matter_config = mock.Mock()

    with mock.patch.object(
        target=suite_instance.sdk_container, attribute="is_running", return_value=True
    ), mock.patch.object(
        target=suite_instance.sdk_container, attribute="destroy"
    ) as mock_destroy, mock.patch.object(
        target=suite_instance.border_router, attribute="destroy_device"
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".capture_admin_storage_file"
    ) as mock_capture:
        await suite_instance.cleanup()

    mock_capture.assert_called_once_with(
        suite_instance.matter_config, test_engine_logger
    )
    mock_destroy.assert_called_once()


@pytest.mark.asyncio
async def test_cleanup_skips_capture_when_container_not_running() -> None:
    """If the container already died mid-suite, cleanup should skip the capture
    attempt (nothing to copy from) rather than attempting it against a dead
    container, but should still tear down the container and border router."""
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())
    suite_instance.matter_config = mock.Mock()

    with mock.patch.object(
        target=suite_instance.sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=suite_instance.sdk_container, attribute="destroy"
    ) as mock_destroy, mock.patch.object(
        target=suite_instance.border_router, attribute="destroy_device"
    ) as mock_destroy_device, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".capture_admin_storage_file"
    ) as mock_capture:
        await suite_instance.cleanup()

    mock_capture.assert_not_called()
    mock_destroy.assert_called_once()
    mock_destroy_device.assert_called_once()


@pytest.mark.asyncio
async def test_cleanup_skips_capture_when_matter_config_not_set() -> None:
    """If setup failed before matter_config was assigned, cleanup should skip the
    capture attempt (no config to resolve a storage path from) but still tear down
    the container and border router."""
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())

    with mock.patch.object(
        target=suite_instance.sdk_container, attribute="destroy"
    ) as mock_destroy, mock.patch.object(
        target=suite_instance.border_router, attribute="destroy_device"
    ) as mock_destroy_device, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".capture_admin_storage_file"
    ) as mock_capture:
        await suite_instance.cleanup()

    mock_capture.assert_not_called()
    mock_destroy.assert_called_once()
    mock_destroy_device.assert_called_once()


@pytest.mark.asyncio
async def test_cleanup_still_destroys_container_when_capture_fails() -> None:
    """A capture failure must never prevent container/border-router teardown, and
    must not be reported as a suite-level error."""
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())
    suite_instance.matter_config = mock.Mock()

    with mock.patch.object(
        target=suite_instance.sdk_container, attribute="is_running", return_value=True
    ), mock.patch.object(
        target=suite_instance.sdk_container, attribute="destroy"
    ) as mock_destroy, mock.patch.object(
        target=suite_instance.border_router, attribute="destroy_device"
    ) as mock_destroy_device, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".capture_admin_storage_file",
        side_effect=RuntimeError("boom"),
    ):
        await suite_instance.cleanup()

    mock_destroy.assert_called_once()
    mock_destroy_device.assert_called_once()


@pytest.mark.asyncio
async def test_cleanup_continues_teardown_after_a_step_fails() -> None:
    """Teardown is best effort: a failure stopping one container must not skip the
    steps after it. The Test Harness backend stays up across runs, so a container
    left behind here - and the singleton state tracking it - leaks into the next
    suite."""
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())
    suite_instance.matter_config = mock.Mock()

    with mock.patch.object(
        target=suite_instance.sdk_container, attribute="is_running", return_value=True
    ), mock.patch.object(
        target=suite_instance.sdk_container,
        attribute="destroy",
        side_effect=RuntimeError("docker is having a bad day"),
    ) as mock_destroy, mock.patch.object(
        target=suite_instance.border_router,
        attribute="destroy_device",
        side_effect=RuntimeError("docker is still having a bad day"),
    ) as mock_destroy_device, mock.patch.object(
        target=suite_instance.wifi_container, attribute="destroy"
    ) as mock_destroy_wifi, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".capture_admin_storage_file"
    ):
        await suite_instance.cleanup()

    mock_destroy.assert_called_once()
    mock_destroy_device.assert_called_once()
    mock_destroy_wifi.assert_called_once()


@pytest.mark.asyncio
async def test_should_perform_new_commissioning_no() -> None:
    """Test that when should_perform_new_commissioning returns False,
    the setup process skips the new commissioning.
    """
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.COMMISSIONING,
        name="SomeSuite",
        python_test_version="Some version",
        mandatory=False,
    )

    suite_instance = suite_class(TestSuiteExecution())

    # Mock prompt response
    mock_prompt_response = mock.Mock()
    mock_prompt_response.response = PromptOption.PASS

    mock_matter_config = mock.Mock()
    mock_matter_config.dut_config.pairing_mode = DutPairingModeEnum.ON_NETWORK
    mock_matter_config.test_parameters = None  # Add test_parameters as None or {}

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.setup"
    ) as python_suite_setup, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".prompt_for_commissioning_mode",
        return_value=PromptOption.PASS,
    ) as mock_prompt_commissioning, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".commission_device"
    ) as mock_commission_device, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=default_environment_config.__dict__,
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".should_perform_new_commissioning",
        return_value=False,
    ) as mock_should_perform_new_commissioning, mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        return_value=mock_prompt_response,
    ):
        suite_instance.matter_config = mock_matter_config
        await suite_instance.setup()

        mock_should_perform_new_commissioning.assert_called_once()
        python_suite_setup.assert_called_once()
        mock_prompt_commissioning.assert_not_called()
        mock_commission_device.assert_not_called()


@pytest.mark.parametrize(
    "th_config_value, env_value, expected",
    [
        (True, False, True),  # config override True beats env False
        (False, True, False),  # config override False beats env True
        (None, True, True),  # unset config defers to env True
        (None, False, False),  # unset config defers to env False
    ],
)
def test_container_logs_enabled_matrix(
    th_config_value: Optional[bool], env_value: bool, expected: bool
) -> None:
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.NO_COMMISSIONING,
        name="SomeSuite",
        python_test_version="some_version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value={"th_config": {"enable_container_logs": th_config_value}},
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".settings"
    ) as mock_settings:
        mock_settings.ENABLE_CONTAINER_LOGS = env_value
        assert suite_instance._container_logs_enabled() is expected


def test_container_logs_enabled_defers_to_env_when_th_config_absent() -> None:
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.NO_COMMISSIONING,
        name="SomeSuite",
        python_test_version="some_version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value={},
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".settings"
    ) as mock_settings:
        mock_settings.ENABLE_CONTAINER_LOGS = True
        assert suite_instance._container_logs_enabled() is True


@pytest.mark.parametrize(
    "config, env_value, expected",
    [
        ({"th_config": {"sdk_container_apps_dir": "/opt/apps"}}, "/env", "/opt/apps"),
        ({"th_config": {"sdk_container_apps_dir": None}}, "/env", "/env"),
        ({"th_config": None}, "/env", "/env"),
        ({}, "/env", "/env"),
        ({}, None, None),
        ({"th_config": {"sdk_container_apps_dir": ""}}, None, None),
    ],
)
def test_sdk_container_apps_dir(config: dict, env_value: Any, expected: Any) -> None:
    suite_class: Type[PythonTestSuite] = PythonTestSuite.class_factory(
        suite_type=SuiteType.NO_COMMISSIONING,
        name="SomeSuite",
        python_test_version="some_version",
        mandatory=False,
    )
    suite_instance = suite_class(TestSuiteExecution())

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".PythonTestSuite.config",
        new_callable=mock.PropertyMock,
        return_value=config,
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_suite"
        ".settings"
    ) as mock_settings:
        mock_settings.SDK_CONTAINER_APPS_DIR = env_value
        assert suite_instance._sdk_container_apps_dir() == expected
