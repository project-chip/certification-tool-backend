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
from pathlib import Path
from typing import Any, List, Optional, Type
from unittest import mock

import pytest

from app.constants.shared_constants import DutPairingModeEnum
from app.models.project import Project
from app.models.test_case_execution import TestCaseExecution
from app.models.test_run_execution import TestRunExecution
from app.models.test_suite_execution import TestSuiteExecution
from app.test_engine.logger import (
    AUTO_COMMISSION_PREFIX,
    COMMISSIONING_LEVEL,
    NO_AUTO_COMMISSION_PREFIX,
    PYTHON_TEST_LEVEL,
    test_engine_logger,
)

from ...models.matter_test_models import MatterTestStep, MatterTestType
from ...python_testing.models import PythonTestCase
from ...python_testing.models.python_test_models import PythonTest, PythonTestType
from ...python_testing.models.test_case import (
    LegacyPythonTestCase,
    NoCommissioningPythonTestCase,
)
from ...python_testing.models.utils import DUTCommissioningError
from ...utils import PromptOption


def python_test_instance(
    name: str = "TC-Test-Python",
    description: str = "Test Python Description",
    PICS: set[str] = {"PICS.A", "PICS.B"},
    config: dict[str, Any] = {
        "param1": "value1",
        "param2": {"type": "config_type", "defaultValue": "value2"},
    },
    steps: list[MatterTestStep] = [],
    type: MatterTestType = MatterTestType.AUTOMATED,
    path: Optional[Path] = None,
    class_name: str = "TC_Test_Python",
    python_test_type: PythonTestType = PythonTestType.COMMISSIONING,
) -> PythonTest:
    return PythonTest(
        name=name,
        PICS=PICS,
        config=config,
        steps=steps,
        type=type,
        path=path,
        description=description,
        class_name=class_name,
        python_test_type=python_test_type,
    )


def test_python_test_name() -> None:
    """Test that test name is set as title in metadata."""
    name = "Another Test Name"
    description = "Another Test Name Description"
    test = python_test_instance(name=name, description=description)

    # Create a subclass of PythonTest
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    assert case_class.metadata["title"] == name
    assert case_class.metadata["description"] == description


def test_python_test_python_version() -> None:
    """Test that test case python version is set correctly in class factory."""
    test = python_test_instance()
    python_test_version = "best_version"
    # Create a subclass of PythonTest
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version=python_test_version, mandatory=False
    )
    assert case_class.python_test_version == python_test_version


def test_python_test_python() -> None:
    """Test that test python_test property is as expected in subclass of PythonTestCase."""
    test = python_test_instance()
    # Create a subclass of PythonTest
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    assert case_class.python_test is test


def test_python_test_case_class_pics() -> None:
    """Test that the PICS of the python test is available in the class method PICS on
    TestCase."""
    test_PICS = set(["PICS.D", "PICS.C"])
    test = python_test_instance(PICS=test_PICS)

    # Create a subclass of PythonTest
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    assert case_class.pics() == test_PICS


def test_class_factory_test_public_id() -> None:
    """Test that class factory correctly finds identifier 'TC-XX-1.1' in python test name.
    And set it as public_id in metadata"""
    test_data = [
        {"name": "TC-AB-1.2", "public_id": "TC-AB-1.2"},
    ]
    for data in test_data:
        test = python_test_instance(name=data["name"])
        case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
            test=test, python_test_version="version", mandatory=False
        )
        assert case_class.metadata["public_id"] == data["public_id"]


def test_class_factory_mandatory() -> None:
    """Test that checks that metadata mandatory field is set"""
    test_data = [
        {"name": "TC-AB-1.2", "class_name": "TC_AB_1_2"},
        {"name": "TC-CD-3.4", "class_name": "TC_CD_3_4"},
    ]
    for data in test_data:
        test = python_test_instance(name=data["name"])
        case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
            test=test, python_test_version="version", mandatory=True
        )
        assert case_class.metadata["mandatory"] == True  # type: ignore


def test_class_factory_test_class_name() -> None:
    """Test that class factory correctly finds identifier 'TC-XX-1.1', convert it to
    a safe class name, eg TC_XX_1_1"""
    test_data = [
        {"name": "TC-AB-1.2", "class_name": "TC_AB_1_2"},
        {"name": "TC-CD-3.4", "class_name": "TC_CD_3_4"},
    ]
    for data in test_data:
        test = python_test_instance(name=data["name"])
        case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
            test=test, python_test_version="version", mandatory=True
        )
        assert case_class.__name__ == data["class_name"]


@pytest.mark.asyncio
async def test_python_version_logging() -> None:
    """Test that all Python tests will log Python test version to test_engine_logger."""
    for type in list(MatterTestType):
        test = python_test_instance(type=type)
        test_python_version = "PythonVersionTest"
        case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
            test=test, python_test_version=test_python_version, mandatory=False
        )
        instance = case_class(TestCaseExecution())

        with mock.patch.object(
            target=test_engine_logger, attribute="info"
        ) as logger_info:
            await instance.setup()
            logger_info.assert_called()
            logger_info.assert_any_call("Test Setup")


def test_normal_steps_for_python_tests() -> None:
    """Test that python tests include enabled steps."""
    for type in list(MatterTestType):
        test_step = MatterTestStep(label="Step1")
        test = python_test_instance(type=type, steps=[test_step])
        case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
            test=test, python_test_version="version", mandatory=False
        )
        instance = case_class(TestCaseExecution())
        # Assert normal step is present
        assert len(instance.test_steps) >= 1
        assert any(s.name == test_step.label for s in instance.test_steps)


def test_multiple_steps_for_python_tests() -> None:
    """Test that python tests multiple enabled steps are all included."""
    for type in list(MatterTestType):
        test_step = MatterTestStep(label="StepN")
        no_steps = 5
        test = python_test_instance(type=type, steps=([test_step] * no_steps))
        case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
            test=test, python_test_version="version", mandatory=False
        )
        instance = case_class(TestCaseExecution())

        # Assert all steps from python test are added
        assert len(instance.test_steps) >= no_steps
        steps_from_python = [
            s for s in instance.test_steps if s.name == test_step.label
        ]
        assert len(steps_from_python) == no_steps


@pytest.mark.asyncio
async def test_should_raise_DUTCommissioningError_prompt_commissioning_failed_no_commissioned_test() -> None:
    """Test when user responds FAIL to commissioning mode prompt.

    Should raise DUTCommissioningError.
    """
    test_case_execution = TestCaseExecution()
    test = python_test_instance(name="test_name", path=Path("path"))
    test.python_test_type = PythonTestType.MANDATORY

    test_case = LegacyPythonTestCase.class_factory(  # type: ignore
        test=test,
        python_test_version="version",
        mandatory=False,
    )(test_case_execution)

    mock_prompt_response_no = mock.Mock()
    mock_prompt_response_no.response = PromptOption.FAIL

    with mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        side_effect=[mock_prompt_response_no],
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".prompt_for_commissioning_mode",
        return_value=PromptOption.FAIL,
    ), pytest.raises(
        DUTCommissioningError
    ):
        await test_case.setup()


@pytest.mark.asyncio
async def test_should_raise_DUTCommissioningError_prompt_commissioning_failed_commissioned_test() -> None:
    """Test when user responds FAIL to commissioning mode prompt.

    Should raise DUTCommissioningError.
    """
    project = Project(name="test_project")
    project.config = {
        "matter_node_id": 1234,
        "matter_discriminator": 5678,
        "matter_setup_pin": "12345678",
        "matter_use_operational_credentials": False,
        "network": {
            "wifi": {
                "ssid": "test_ssid",
                "password": "test_password",
            },
            "thread": {
                "rcp_serial_path": "/dev/ttyACM0",
                "rcp_baudrate": 115200,
                "on_mesh_prefix": "fd11:11:11:11::/64",
                "network_interface": "wpan0",
                "dataset": {
                    "channel": 15,
                    "panid": "0x1234",
                    "xpanid": "1111111122222222",
                    "masterkey": "00112233445566778899aabbccddeeff",
                },
                "operational_dataset_hex": "0e080000000000010000000300001235",
            },
        },
        "dut_config": {
            "discriminator": 5678,
            "setup_code": "12345678",
            "pairing_mode": "onnetwork",
            "chip_timeout": 10000,
            "chip_use_paa_certs": False,
            "trace_log": True,
        },
    }

    test_run_execution = TestRunExecution()
    test_run_execution.project = project

    test_suite_execution = TestSuiteExecution()
    test_suite_execution.test_run_execution = test_run_execution

    test_case_execution = TestCaseExecution()
    test_case_execution.test_suite_execution = test_suite_execution

    test = python_test_instance(name="test_name", path=Path("path"))
    test.python_test_type = PythonTestType.MANDATORY

    test_case = LegacyPythonTestCase.class_factory(  # type: ignore
        test=test,
        python_test_version="version",
        mandatory=False,
    )(test_case_execution)

    mock_prompt_response_yes = mock.Mock()
    mock_prompt_response_yes.response = PromptOption.PASS

    mock_prompt_response_no = mock.Mock()
    mock_prompt_response_no.response = PromptOption.FAIL

    with mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        side_effect=[mock_prompt_response_yes],
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".should_perform_new_commissioning",
        return_value=True,
    ) as mock_should_perform_new_commissioning, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".prompt_for_commissioning_mode",
        return_value=PromptOption.FAIL,
    ), pytest.raises(
        DUTCommissioningError
    ):
        await test_case.setup()

        mock_should_perform_new_commissioning.assert_called_once()


@pytest.mark.asyncio
async def test_legacy_python_test_case_no_new_commissioning() -> None:
    """Test when user doesn't want to perform new commissioning.

    Flow:
    1. prompt_for_commissioning_mode returns YES
    2. prompt_about_commissioning returns NO
    3. No commissioning should be performed
    """
    project = Project(name="test_project")
    project.config = {
        "matter_node_id": 1234,
        "matter_discriminator": 5678,
        "matter_setup_pin": "12345678",
        "matter_use_operational_credentials": False,
        "network": {
            "wifi": {
                "ssid": "test_ssid",
                "password": "test_password",
            },
            "thread": {
                "rcp_serial_path": "/dev/ttyACM0",
                "rcp_baudrate": 115200,
                "on_mesh_prefix": "fd11:11:11:11::/64",
                "network_interface": "wpan0",
                "dataset": {
                    "channel": 15,
                    "panid": "0x1234",
                    "xpanid": "1111111122222222",
                    "masterkey": "00112233445566778899aabbccddeeff",
                },
                "operational_dataset_hex": "0e080000000000010000000300001235",
            },
        },
        "dut_config": {
            "discriminator": 5678,
            "setup_code": "12345678",
            "pairing_mode": "onnetwork",
            "chip_timeout": 10000,
            "chip_use_paa_certs": False,
            "trace_log": True,
        },
    }

    test_run_execution = TestRunExecution()
    test_run_execution.project = project

    test_suite_execution = TestSuiteExecution()
    test_suite_execution.test_run_execution = test_run_execution

    test_case_execution = TestCaseExecution()
    test_case_execution.test_suite_execution = test_suite_execution

    test = python_test_instance(name="test_name", path=Path("path"))
    test.python_test_type = PythonTestType.MANDATORY

    test_case = LegacyPythonTestCase.class_factory(  # type: ignore
        test=test,
        python_test_version="version",
        mandatory=False,
    )(test_case_execution)

    mock_prompt_response_no = mock.Mock()
    mock_prompt_response_no.response = PromptOption.FAIL

    mock_config = mock.Mock()
    mock_config.__dict__ = project.config

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".prompt_for_commissioning_mode",
        return_value=PromptOption.PASS,
    ) as mock_prompt_commissioning, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.utils"
        ".commission_device"
    ) as mock_commission_device, mock.patch(
        "test_collections.matter.test_environment_config.TestEnvironmentConfigMatter",
        return_value=mock_config,
    ), mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        side_effect=[mock_prompt_response_no, mock_prompt_response_no],
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case.logger"
    ) as mock_logger:
        await test_case.setup()

        mock_prompt_commissioning.assert_called_once()
        mock_commission_device.assert_not_called()
        mock_logger.info.assert_any_call("User chose prompt option NO")


@pytest.mark.asyncio
async def test_legacy_python_test_case_new_commissioning() -> None:
    """Test when user doesn't want to perform new commissioning.

    Flow:
    1. prompt_for_commissioning_mode returns YES
    2. prompt_about_commissioning returns NO
    3. No commissioning should be performed
    """
    project = Project(name="test_project")
    project.config = {
        "matter_node_id": 1234,
        "matter_discriminator": 5678,
        "matter_setup_pin": "12345678",
        "matter_use_operational_credentials": False,
        "network": {
            "wifi": {
                "ssid": "test_ssid",
                "password": "test_password",
            },
            "thread": {
                "rcp_serial_path": "/dev/ttyACM0",
                "rcp_baudrate": 115200,
                "on_mesh_prefix": "fd11:11:11:11::/64",
                "network_interface": "wpan0",
                "dataset": {
                    "channel": 15,
                    "panid": "0x1234",
                    "xpanid": "1111111122222222",
                    "masterkey": "00112233445566778899aabbccddeeff",
                },
                "operational_dataset_hex": "0e080000000000010000000300001235",
            },
        },
        "dut_config": {
            "discriminator": 5678,
            "setup_code": "12345678",
            "pairing_mode": "onnetwork",
            "chip_timeout": 10000,
            "chip_use_paa_certs": False,
            "trace_log": True,
        },
    }

    test_run_execution = TestRunExecution()
    test_run_execution.project = project

    test_suite_execution = TestSuiteExecution()
    test_suite_execution.test_run_execution = test_run_execution

    test_case_execution = TestCaseExecution()
    test_case_execution.test_suite_execution = test_suite_execution

    test = python_test_instance(name="test_name", path=Path("path"))
    test.python_test_type = PythonTestType.MANDATORY

    test_case = LegacyPythonTestCase.class_factory(  # type: ignore
        test=test,
        python_test_version="version",
        mandatory=False,
    )(test_case_execution)

    mock_prompt_response_yes = mock.Mock()
    mock_prompt_response_yes.response = PromptOption.PASS

    mock_prompt_response_no = mock.Mock()
    mock_prompt_response_no.response = PromptOption.FAIL

    mock_config = mock.Mock()
    mock_config.__dict__ = project.config

    mock_exec_result = mock.Mock()
    mock_exec_result.output = (bytes(f"log line {i}", "utf-8") for i in range(3))

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".prompt_for_commissioning_mode",
        return_value=PromptOption.PASS,
    ) as mock_prompt_commissioning, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".commission_device",
        return_value=mock_exec_result,
    ) as mock_commission_device, mock.patch(
        "test_collections.matter.test_environment_config.TestEnvironmentConfigMatter",
        return_value=mock_config,
    ), mock.patch(
        "app.user_prompt_support.user_prompt_support.UserPromptSupport.send_prompt_request",
        side_effect=[mock_prompt_response_yes, mock_prompt_response_no],
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case.logger"
    ) as mock_logger:
        await test_case.setup()

        mock_prompt_commissioning.assert_called_once()
        mock_commission_device.assert_called()


@pytest.mark.asyncio
async def test_no_commissioning_python_test_case_does_not_prompt_commissioning_mode() -> None:
    """Test that NoCommissioningPythonTestCase.setup() does not prompt the user to put
    the DUT in commissioning mode.

    Regression test for: TC_DD_1_5 showing spurious commissioning prompt when run via CLI.
    """
    test_case_execution = TestCaseExecution()
    test = python_test_instance(
        name="TC-DD-1.5",
        path=Path("path"),
        python_test_type=PythonTestType.NO_COMMISSIONING,
    )

    test_case = NoCommissioningPythonTestCase.class_factory(  # type: ignore
        test=test,
        python_test_version="version",
        mandatory=False,
    )(test_case_execution)

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".prompt_for_commissioning_mode"
    ) as mock_prompt_commissioning:
        await test_case.setup()
        mock_prompt_commissioning.assert_not_called()


def _commissioning_log_messages(logger_log: mock.MagicMock) -> list[str]:
    return [
        call.args[1]
        for call in logger_log.call_args_list
        if call.args and call.args[0] == COMMISSIONING_LEVEL
    ]


@pytest.mark.asyncio
async def test_no_commissioning_python_test_case_logs_no_auto_commission_message() -> (
    None
):
    """NoCommissioningPythonTestCase.setup() must clearly state the TH will NOT
    commission the DUT, using the dedicated COMMISSIONING level and a plain-text
    prefix."""
    test = python_test_instance(
        name="TC-IDM-13.1",
        path=Path("path"),
        python_test_type=PythonTestType.NO_COMMISSIONING,
    )
    test_case = NoCommissioningPythonTestCase.class_factory(  # type: ignore
        test=test, python_test_version="version", mandatory=False
    )(TestCaseExecution())

    with mock.patch.object(test_engine_logger, "log") as logger_log:
        await test_case.setup()

    messages = _commissioning_log_messages(logger_log)
    assert len(messages) == 1
    assert messages[0].startswith(NO_AUTO_COMMISSION_PREFIX)
    assert "NOT commission" in messages[0]


@pytest.mark.asyncio
async def test_commissioning_python_test_case_logs_auto_commission_message() -> None:
    """Auto commissioned tests log the opposite message, so both cases are
    visibly distinct."""
    test = python_test_instance(
        name="TC-ACE-1.1",
        path=Path("path"),
        python_test_type=PythonTestType.COMMISSIONING,
    )
    test_case = PythonTestCase.class_factory(  # type: ignore
        test=test, python_test_version="version", mandatory=False
    )(TestCaseExecution())

    with mock.patch.object(test_engine_logger, "log") as logger_log:
        await test_case.setup()

    messages = _commissioning_log_messages(logger_log)
    assert len(messages) == 1
    assert messages[0].startswith(AUTO_COMMISSION_PREFIX)
    assert not messages[0].startswith(NO_AUTO_COMMISSION_PREFIX)


@pytest.mark.asyncio
async def test_legacy_python_test_case_does_not_log_commissioning_mode_message() -> (
    None
):
    """Legacy tests prompt the user about commissioning, so no AUTO/NO-AUTO
    message is logged for them."""
    test = python_test_instance(
        name="TC-LEG-1.1",
        path=Path("path"),
        python_test_type=PythonTestType.LEGACY,
    )
    test_case = LegacyPythonTestCase.class_factory(  # type: ignore
        test=test, python_test_version="version", mandatory=False
    )(TestCaseExecution())

    with mock.patch.object(test_engine_logger, "log") as logger_log, mock.patch.object(
        LegacyPythonTestCase, "prompt_about_commissioning"
    ):
        await test_case.setup()

    assert _commissioning_log_messages(logger_log) == []


# ---------------------------------------------------------------------------
# Helpers for qr-code / NFC execute() tests
# ---------------------------------------------------------------------------

NFC_PROJECT_CONFIG = {
    "network": {
        "wifi": {"ssid": "test_ssid", "password": "test_password"},
        "thread": {
            "operational_dataset_hex": "0e080000000000010000000300001235",
        },
    },
    "dut_config": {
        "pairing_mode": DutPairingModeEnum.NFC_WIFI.value,
        "chip_use_paa_certs": False,
        "trace_log": True,
    },
    "test_parameters": {
        "qr-code": "MT:Y.K90SO527JA0648G00",
        "paa-trust-store-path": "/paa-root-certs",
    },
}

ON_NETWORK_PROJECT_CONFIG = {
    "network": {
        "wifi": {"ssid": "test_ssid", "password": "test_password"},
        "thread": {
            "operational_dataset_hex": "0e080000000000010000000300001235",
        },
    },
    "dut_config": {
        "discriminator": "3840",
        "setup_code": "20202021",
        "pairing_mode": DutPairingModeEnum.ON_NETWORK.value,
        "chip_use_paa_certs": False,
        "trace_log": True,
    },
    "test_parameters": {
        "qr-code": "MT:Y.K90SO527JA0648G00",
        "paa-trust-store-path": "/paa-root-certs",
    },
}


def _make_test_case_with_config(
    project_config: dict,
    python_test_type: PythonTestType,
) -> PythonTestCase:
    project = Project(name="test_project")
    project.config = project_config

    test_run_execution = TestRunExecution()
    test_run_execution.project = project

    test_suite_execution = TestSuiteExecution()
    test_suite_execution.test_run_execution = test_run_execution

    test_case_execution = TestCaseExecution()
    test_case_execution.test_suite_execution = test_suite_execution

    test = python_test_instance(
        name="TC-Test-1.1",
        path=Path("sdk/TC_Test_1_1.py"),
        class_name="TC_Test_1_1",
        python_test_type=python_test_type,
    )

    case_class = (
        NoCommissioningPythonTestCase
        if python_test_type == PythonTestType.NO_COMMISSIONING
        else PythonTestCase
    )

    return case_class.class_factory(  # type: ignore
        test=test,
        python_test_version="version",
        mandatory=False,
    )(test_case_execution)


@pytest.mark.asyncio
async def test_execute_commissioning_nfc_drops_qr_code() -> None:
    """COMMISSIONING test with NFC pairing: qr-code must be stripped from
    test_parameters before being forwarded to generate_command_arguments."""
    test_case = _make_test_case_with_config(
        NFC_PROJECT_CONFIG, PythonTestType.COMMISSIONING
    )

    captured_configs: List[Any] = []

    async def _capture_config(
        config: Any,
        omit_commissioning_method: bool = False,
        runner_options: Any = None,
    ) -> List[str]:
        captured_configs.append(config)
        return []

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".generate_command_arguments",
        side_effect=_capture_config,
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".SDKContainer"
    ) as mock_sdk_container_cls, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".BaseManager"
    ):
        mock_sdk_container = mock.MagicMock()
        mock_sdk_container_cls.return_value = mock_sdk_container
        mock_exec_result = mock.MagicMock()
        mock_exec_result.socket = mock.MagicMock()
        mock_sdk_container.send_command.return_value = mock_exec_result
        mock_sdk_container.pics_file_created = False

        with mock.patch(
            "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
            ".SDKPythonTestRunnerHooks",
        ):
            try:
                await test_case.execute()
            except Exception:
                pass

    assert len(captured_configs) == 1
    assert "qr-code" not in (captured_configs[0].test_parameters or {})
    assert "paa-trust-store-path" in (captured_configs[0].test_parameters or {})


@pytest.mark.asyncio
async def test_execute_no_commissioning_nfc_preserves_qr_code() -> None:
    """NO_COMMISSIONING test (e.g. TC_DD_1_5) with NFC pairing: qr-code must be
    preserved in test_parameters because the test uses it as a direct input."""
    test_case = _make_test_case_with_config(
        NFC_PROJECT_CONFIG, PythonTestType.NO_COMMISSIONING
    )

    captured_configs: List[Any] = []

    async def _capture_config(
        config: Any,
        omit_commissioning_method: bool = False,
        runner_options: Any = None,
    ) -> List[str]:
        captured_configs.append(config)
        return []

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".generate_command_arguments",
        side_effect=_capture_config,
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".SDKContainer"
    ) as mock_sdk_container_cls, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".BaseManager"
    ):
        mock_sdk_container = mock.MagicMock()
        mock_sdk_container_cls.return_value = mock_sdk_container
        mock_exec_result = mock.MagicMock()
        mock_exec_result.socket = mock.MagicMock()
        mock_sdk_container.send_command.return_value = mock_exec_result
        mock_sdk_container.pics_file_created = False

        with mock.patch(
            "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
            ".SDKPythonTestRunnerHooks",
        ):
            try:
                await test_case.execute()
            except Exception:
                pass

    assert len(captured_configs) == 1
    assert "qr-code" in (captured_configs[0].test_parameters or {})


@pytest.mark.asyncio
async def test_execute_commissioning_non_nfc_preserves_qr_code() -> None:
    """COMMISSIONING test with non-NFC pairing: qr-code must not be dropped
    since it is not an NFC commissioning flow."""
    test_case = _make_test_case_with_config(
        ON_NETWORK_PROJECT_CONFIG, PythonTestType.COMMISSIONING
    )

    captured_configs: List[Any] = []

    async def _capture_config(
        config: Any,
        omit_commissioning_method: bool = False,
        runner_options: Any = None,
    ) -> List[str]:
        captured_configs.append(config)
        return []

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".generate_command_arguments",
        side_effect=_capture_config,
    ), mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".SDKContainer"
    ) as mock_sdk_container_cls, mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".BaseManager"
    ):
        mock_sdk_container = mock.MagicMock()
        mock_sdk_container_cls.return_value = mock_sdk_container
        mock_exec_result = mock.MagicMock()
        mock_exec_result.socket = mock.MagicMock()
        mock_sdk_container.send_command.return_value = mock_exec_result
        mock_sdk_container.pics_file_created = False

        with mock.patch(
            "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
            ".SDKPythonTestRunnerHooks",
        ):
            try:
                await test_case.execute()
            except Exception:
                pass

    assert len(captured_configs) == 1
    assert "qr-code" in (captured_configs[0].test_parameters or {})


def _instance_with_project_config(project_config: dict) -> PythonTestCase:
    """Build a PythonTestCase instance whose `.config` resolves to project_config."""
    project = Project(name="test_project")
    project.config = project_config

    test_run_execution = TestRunExecution()
    test_run_execution.project = project

    test_suite_execution = TestSuiteExecution()
    test_suite_execution.test_run_execution = test_run_execution

    test_case_execution = TestCaseExecution()
    test_case_execution.test_suite_execution = test_suite_execution

    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    return case_class(test_case_execution)


@pytest.mark.parametrize(
    "th_config_value, env_value, expected",
    [
        (True, False, True),  # config override True beats env False
        (False, True, False),  # config override False beats env True
        (None, True, True),  # unset config defers to env True
        (None, False, False),  # unset config defers to env False
    ],
)
def test_realtime_logs_enabled_matrix(
    th_config_value: Optional[bool], env_value: bool, expected: bool
) -> None:
    instance = _instance_with_project_config(
        {"th_config": {"enable_realtime_python_test_logs": th_config_value}}
    )

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".settings"
    ) as mock_settings:
        mock_settings.ENABLE_REALTIME_PYTHON_TEST_LOGS = env_value
        assert instance._realtime_logs_enabled() is expected


def test_realtime_logs_enabled_defers_to_env_when_th_config_absent() -> None:
    instance = _instance_with_project_config({})

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".settings"
    ) as mock_settings:
        mock_settings.ENABLE_REALTIME_PYTHON_TEST_LOGS = True
        assert instance._realtime_logs_enabled() is True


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
    instance = _instance_with_project_config(
        {"th_config": {"enable_container_logs": th_config_value}}
    )

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".settings"
    ) as mock_settings:
        mock_settings.ENABLE_CONTAINER_LOGS = env_value
        assert instance._container_logs_enabled() is expected


def test_container_logs_enabled_defers_to_env_when_th_config_absent() -> None:
    instance = _instance_with_project_config({})

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".settings"
    ) as mock_settings:
        mock_settings.ENABLE_CONTAINER_LOGS = True
        assert instance._container_logs_enabled() is True


def test_extract_logs_for_step_matches_composite_label() -> None:
    """Regression test for issue #1072: composite/alphanumeric step labels
    (e.g. from privilege-level loops such as TC-ACE-2.4) must be matched
    correctly, instead of never matching (as a synthetic integer counter
    would)."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    content = (
        "***** Test Step 3a_kView : desc\n"
        "lineA\n"
        "***** Test Step 3b_kView : desc\n"
        "lineB\n"
    )

    step_logs, end_pos = instance._extract_logs_for_step(content, "3a_kView : desc")

    assert "lineA" in step_logs
    assert not any("lineB" in line for line in step_logs)
    assert end_pos == content.index("***** Test Step 3b_kView : desc")


def test_extract_logs_for_step_matches_plain_integer_label() -> None:
    """Backward-compatibility guard: plain integer-style step labels (the
    common case for tests without loops) must keep matching correctly."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    content = (
        "***** Test Step 1 : first description\n"
        "line1\n"
        "***** Test Step 2 : second description\n"
        "line2\n"
    )

    step_logs, end_pos = instance._extract_logs_for_step(
        content, "1 : first description"
    )

    assert "line1" in step_logs
    assert not any("line2" in line for line in step_logs)
    assert end_pos == content.index("***** Test Step 2 : second description")


def test_extract_logs_for_step_uses_cursor_not_first_occurrence() -> None:
    """Regression test: extraction must search from the last logged
    position, not always from the start of the file, so a marker that
    appears more than once (e.g. a reused label across loop iterations)
    resolves to the correct, later occurrence."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    marker = "***** Test Step 3a_kView : desc"
    content = f"{marker}\nfirst pass\n{marker}\nsecond pass\n"

    first_logs, first_end = instance._extract_logs_for_step(content, "3a_kView : desc")
    assert "first pass" in first_logs

    instance._last_logged_position = first_end
    second_logs, second_end = instance._extract_logs_for_step(
        content, "3a_kView : desc"
    )

    assert "second pass" in second_logs
    assert not any("first pass" in line for line in second_logs)
    assert second_end == len(content)


def test_extract_logs_for_step_includes_output_before_first_marker() -> None:
    """Regression test: output produced before the first step's marker (test
    setup, e.g. a device attribute dump) must be included in the first step's
    logs. It used to be dropped for good, so real-time logging showed far
    fewer lines than batch logging for the same test."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    content = (
        "setup line 1\n"
        "setup line 2\n"
        "***** Test Step 1 : first description\n"
        "line1\n"
        "***** Test Step 2 : second description\n"
        "line2\n"
    )

    step_logs, end_pos = instance._extract_logs_for_step(
        content, "1 : first description"
    )

    assert step_logs[:2] == ["setup line 1", "setup line 2"]
    assert "line1" in step_logs
    assert not any("line2" in line for line in step_logs)
    assert end_pos == content.index("***** Test Step 2 : second description")


def test_extract_logs_for_step_includes_output_of_skipped_step() -> None:
    """Output of a step that never displayed its own logs (e.g. it was
    skipped) must not be lost when the cursor moves on to a later step."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    content = (
        "***** Test Step 1 : first\n"
        "line1\n"
        "***** Test Step 2 : skipped\n"
        "skipped line\n"
        "***** Test Step 3 : third\n"
        "line3\n"
    )
    _, first_end = instance._extract_logs_for_step(content, "1 : first")
    instance._last_logged_position = first_end

    step_logs, end_pos = instance._extract_logs_for_step(content, "3 : third")

    assert "skipped line" in step_logs
    assert "line3" in step_logs
    assert end_pos == len(content)


def test_extract_logs_for_step_covers_whole_file_exactly_once() -> None:
    """Extracting every step in order must reproduce the file exactly: no
    line dropped, none duplicated."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    content = (
        "pre 1\npre 2\n"
        "***** Test Step 1 : a\nl1\n"
        "***** Test Step 2 : b\nl2\nl2b\n"
        "***** Test Step 3 : c\nl3\n"
    )
    logged: list[str] = []
    for name in ("1 : a", "2 : b", "3 : c"):
        logs, end_pos = instance._extract_logs_for_step(content, name)
        logged.extend(logs)
        instance._last_logged_position = end_pos

    assert instance._last_logged_position == len(content)
    for expected in ("pre 1", "pre 2", "l1", "l2", "l2b", "l3"):
        assert logged.count(expected) == 1


def test_step_start_stores_step_name() -> None:
    """step_start must keep the actual SDK step label (used for marker
    matching), not a synthetic incrementing counter."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    instance.step_start("3a_kView : some description")

    assert instance.current_python_step_name == "3a_kView : some description"


@pytest.mark.asyncio
async def test_log_remaining_content_recovers_everything_missed(tmp_path: Path) -> None:
    """_log_remaining_content must recover all content after the last logged
    position (via the incremental reader, which picks up anything appended
    since the last call) so it acts as a reliable safety net regardless of
    why the per-step path may have missed content."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    prefix = "already displayed content"
    remaining = "\nremaining line 1\nremaining line 2\n"
    output_file = tmp_path / "test_output.txt"
    output_file.write_text(prefix + remaining)

    instance.file_output_path = output_file
    instance._last_logged_position = len(prefix)

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".logger"
    ) as mock_logger:
        await instance._log_remaining_content()

    mock_logger.info.assert_any_call("---- Remaining logs not captured by steps ----")
    # _log_remaining_content logs one line at a time (batched/paced), not the
    # whole remaining string in a single call - assert every line was logged.
    remaining_lines = remaining.split("\n")
    for line in remaining_lines:
        mock_logger.log.assert_any_call(PYTHON_TEST_LEVEL, line)
    assert mock_logger.log.call_count == len(remaining_lines)
    mock_logger.info.assert_any_call("---- End of remaining logs ----")
    assert instance._remaining_content_logged is True


@pytest.mark.asyncio
async def test_log_remaining_content_is_idempotent(tmp_path: Path) -> None:
    """_log_remaining_content must only log the remaining content once, even
    if called multiple times (e.g. from both execute() and cleanup())."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    prefix = "already displayed content"
    remaining = "\nremaining line\n"
    output_file = tmp_path / "test_output.txt"
    output_file.write_text(prefix + remaining)

    instance.file_output_path = output_file
    instance._last_logged_position = len(prefix)

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".logger"
    ) as mock_logger:
        await instance._log_remaining_content()
        await instance._log_remaining_content()

    # One log.log call per line on the first (non-idempotent) invocation;
    # the second call must not log anything more.
    assert mock_logger.log.call_count == len(remaining.split("\n"))


@pytest.mark.asyncio
async def test_display_batch_logs_logs_every_line(tmp_path: Path) -> None:
    """display_batch_logs must log every line of the test output file,
    wrapped in start/end banners."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    output_file = tmp_path / "test_output.txt"
    output_file.write_text("line one\nline two\n")
    instance.file_output_path = output_file

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".logger"
    ) as mock_logger:
        await instance.display_batch_logs()

    mock_logger.info.assert_any_call("---- Start of Python test logs ----")
    mock_logger.log.assert_any_call(PYTHON_TEST_LEVEL, "line one")
    mock_logger.log.assert_any_call(PYTHON_TEST_LEVEL, "line two")
    mock_logger.info.assert_any_call("---- End of Python test logs ----")
    assert mock_logger.log.call_count == 2


@pytest.mark.asyncio
async def test_display_batch_logs_is_idempotent(tmp_path: Path) -> None:
    """display_batch_logs must only log the file's content once, even if
    called multiple times."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    output_file = tmp_path / "test_output.txt"
    output_file.write_text("line one\nline two\n")
    instance.file_output_path = output_file

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".logger"
    ) as mock_logger:
        await instance.display_batch_logs()
        await instance.display_batch_logs()

    assert mock_logger.log.call_count == 2


def test_read_file_incrementally_handles_split_utf8_character(tmp_path: Path) -> None:
    """A multi-byte UTF-8 character whose bytes arrive split across two
    incremental reads (very possible while the file is still growing) must
    be correctly assembled once complete, not corrupted into a replacement
    character in the meantime (regression test for issue #1072 follow-up:
    _read_file_incrementally() used to decode each call's bytes in
    isolation, with no memory of a previous call's incomplete trailing
    bytes)."""
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    full_text = "hello café world"  # "é" is a 2-byte UTF-8 character
    full_bytes = full_text.encode("utf-8")
    # Split right after the first byte of "é", so it's incomplete on disk.
    split_point = full_bytes.index("é".encode("utf-8")) + 1

    output_file = tmp_path / "test_output.txt"
    output_file.write_bytes(full_bytes[:split_point])
    instance.file_output_path = output_file

    first_read = instance._read_file_incrementally()
    assert "�" not in first_read
    assert first_read == "hello caf"

    # The rest of the character (and the rest of the file) now arrives.
    output_file.write_bytes(full_bytes)
    second_read = instance._read_file_incrementally()
    assert second_read == full_text


def test_test_stop_logs_failure_reason() -> None:
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".logger"
    ) as mock_logger:
        instance.test_stop(exception="TestFailure: PQCDA not set", duration=1)

    assert instance.test_stop_called
    mock_logger.warning.assert_called_once_with(
        "Python test failure reason: TestFailure: PQCDA not set"
    )


def test_test_stop_without_exception_does_not_log_failure() -> None:
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())

    with mock.patch(
        "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
        ".logger"
    ) as mock_logger:
        instance.test_stop(exception=None, duration=1)

    assert instance.test_stop_called
    mock_logger.warning.assert_not_called()


def test_picklable_exception_hooks_sends_string_and_forwards_other_calls() -> None:
    import importlib.util
    import sys

    path = (
        Path(__file__).parents[2]
        / "python_testing/models/rpc_client/test_harness_client.py"
    )
    stubs = {
        name: mock.MagicMock()
        for name in (
            "matter",
            "matter.logging",
            "matter.testing",
            "matter.testing.CommissioningPreTest",
            "matter.testing.matter_testing",
            "matter.testing.runner",
        )
    }
    with mock.patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location("th_client_under_test", path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

    proxy = mock.MagicMock()
    hooks = module.PicklableExceptionHooks(proxy)

    hooks.test_stop(exception=ValueError("boom"), duration=3)
    proxy.test_stop.assert_called_once_with(exception="ValueError: boom", duration=3)

    # mobly-style signal: use `details` instead of the noisy str()
    class FakeSignal(Exception):
        details = "real assertion failure"

        def __str__(self) -> str:
            return "real assertion failure\nExtras: {}"

    proxy.test_stop.reset_mock()
    hooks.test_stop(exception=FakeSignal(), duration=5)
    proxy.test_stop.assert_called_once_with(
        exception="FakeSignal: real assertion failure", duration=5
    )

    proxy.test_stop.reset_mock()
    hooks.test_stop(exception=None, duration=4)
    proxy.test_stop.assert_called_once_with(exception=None, duration=4)

    hooks.step_start("step")
    proxy.step_start.assert_called_once_with("step")


NATIVE_LINE = "\x1b[0;32m[1794955401.307] [35:44] [EM] >>> message\x1b[0m"
FORMATTED_LINE = "[MatterTest] 11-17 22:43:21.307 INFO >>> message"
TEST_CASE_LOGGER = (
    "test_collections.matter.sdk_tests.support.python_testing.models.test_case"
    ".logger"
)


def _test_case_instance(output_file: Path) -> PythonTestCase:
    test = python_test_instance()
    case_class: Type[PythonTestCase] = PythonTestCase.class_factory(
        test=test, python_test_version="version", mandatory=False
    )
    instance = case_class(TestCaseExecution())
    instance.file_output_path = output_file
    return instance


@pytest.mark.asyncio
async def test_display_step_logs_formats_native_log_lines(tmp_path: Path) -> None:
    output_file = tmp_path / "test_output.txt"
    output_file.write_text(f"***** Test Step 1 : first\n{NATIVE_LINE}")
    instance = _test_case_instance(output_file)
    instance.current_python_step_name = "1"

    with mock.patch(TEST_CASE_LOGGER) as mock_logger:
        await instance._display_step_logs()

    mock_logger.log.assert_any_call(PYTHON_TEST_LEVEL, FORMATTED_LINE)


@pytest.mark.asyncio
async def test_log_remaining_content_formats_native_log_lines(tmp_path: Path) -> None:
    output_file = tmp_path / "test_output.txt"
    output_file.write_text(NATIVE_LINE)
    instance = _test_case_instance(output_file)

    with mock.patch(TEST_CASE_LOGGER) as mock_logger:
        await instance._log_remaining_content()

    mock_logger.log.assert_called_once_with(PYTHON_TEST_LEVEL, FORMATTED_LINE)


@pytest.mark.asyncio
async def test_display_batch_logs_formats_native_log_lines(tmp_path: Path) -> None:
    output_file = tmp_path / "test_output.txt"
    output_file.write_text(f"{NATIVE_LINE}\n")
    instance = _test_case_instance(output_file)

    with mock.patch(TEST_CASE_LOGGER) as mock_logger:
        await instance.display_batch_logs()

    mock_logger.log.assert_called_once_with(PYTHON_TEST_LEVEL, FORMATTED_LINE)
