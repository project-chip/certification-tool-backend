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

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator, Iterable, cast

import loguru

from app.constants.shared_constants import NFC_PAIRING_MODES, DutPairingModeEnum
from app.schemas.test_environment_config import ThreadAutoConfig
from app.test_engine.logger import PYTHON_TEST_LEVEL
from app.test_engine.logger import test_engine_logger as logger
from app.user_prompt_support import UserPromptSupport
from test_collections.matter.sdk_tests.support.otbr_manager.otbr_manager import (
    ThreadBorderRouter,
)
from test_collections.matter.test_environment_config import (
    TestEnvironmentConfigMatter,
    ThreadExternalConfig,
)

from ...sdk_container import DOCKER_PAA_CERTS_PATH, SDKContainer
from ...utils import (
    ADMIN_STORAGE_FILE_CONTAINER_DEFAULT_PATH,
    ADMIN_STORAGE_FILE_DEFAULT_NAME,
    ADMIN_STORAGE_FILE_HOST,
    ADMIN_STORAGE_FILE_HOST_PATH,
    PromptOption,
    prompt_reuse_commissioning,
)
from ...yaml_tests import YAML_PARAMETER_NAMES
from ..runner_options import (
    describe_invalid_test_parameters,
    parse_runner_options,
    strip_runner_help_preamble,
    yaml_only_parameters,
)

# Command line params
RUNNER_CLASS_PATH = "/root/python_testing/scripts/sdk/matter_testing_infrastructure/chip/testing/test_harness_client.py"  # noqa
EXECUTABLE = "python3"

# Test output file path relative to sdk_tests directory
TEST_OUTPUT_FILE_PATH = "sdk_checkout/python_testing/test_output.txt"

TEST_PARAMETER_STORAGE_PATH_KEY = "storage-path"
TEST_PARAMETER_PAA_TRUST_STORE_PATH_KEY = "paa-trust-store-path"

# Typed SDK argument flags that accept NAME:VALUE pairs and require special
# handling to survive the container shell without mangling.
_SPLIT_ARGS = {"json-arg", "string-arg", "int-arg", "float-arg", "bool-arg", "hex-arg"}

# Native SDK log line: "\x1b[0;32m[1794955401.307] [35:44] [EM] <message>\x1b[0m"
_NATIVE_LOG_LINE = re.compile(
    r"^\x1b\[(?P<color>[0-9;]+)m\[(?P<seconds>\d+)\.(?P<millis>\d{3})\] "
    r"\[\d+:\d+\] \[[^\]]*\] (?P<message>.*?)(?:\x1b\[0m)?$"
)
# Python log level of each native SDK log color, as mapped by the SDK's
# redirect of native logs to Python logging
_NATIVE_LOG_LEVELS = {"1;31": "ERROR", "0;32": "INFO", "0;34": "DEBUG"}

# Characters that trigger shell brace expansion or word splitting.
_SHELL_SPECIAL = set("{[}\"'")


async def generate_command_arguments(
    config: TestEnvironmentConfigMatter,
    omit_commissioning_method: bool = False,
    runner_options: set[str] | None = None,
) -> list:
    """Command line arguments for the SDK Python test runner.

    `runner_options` are the options the runner accepts, as returned by
    `validate_test_parameters`. With them, test parameters used only by YAML tests
    are left out; without them, every test parameter is passed.
    """
    dut_config = config.dut_config
    test_parameters = config.test_parameters

    # Map TH pairing modes to SDK commissioning method names
    pairing_mode = (
        "on-network"
        if dut_config.pairing_mode == DutPairingModeEnum.ON_NETWORK
        else dut_config.pairing_mode
    )

    arguments = []
    # Increase log level by adding trace log
    if dut_config.trace_log:
        arguments.append("--trace-to json:log")

    # Use the PAA certs mounted in the SDK container, as chip-tool does. Without
    # this the SDK falls back to the development PAAs only, so DUTs with a
    # production DAC fail attestation. An explicit test parameter takes precedence.
    paa_path = (test_parameters or {}).get(TEST_PARAMETER_PAA_TRUST_STORE_PATH_KEY)
    if dut_config.chip_use_paa_certs and not paa_path:
        arguments.append(
            f"--{TEST_PARAMETER_PAA_TRUST_STORE_PATH_KEY} {DOCKER_PAA_CERTS_PATH}"
        )

    if dut_config.enhanced_setup_flow:
        arguments.append("--require-tc-acknowledgements 1")
        arguments.append(
            f"--tc-acknowledgements {dut_config.enhanced_setup_flow.tc_user_response}"
        )
        arguments.append(
            f"--tc-acknowledgements-version {dut_config.enhanced_setup_flow.tc_version}"
        )

    if omit_commissioning_method:
        arguments.append(f"--in-test-commissioning-method {pairing_mode}")

    else:
        arguments.append(f"--commissioning-method {pairing_mode}")

    if pairing_mode in (DutPairingModeEnum.BLE_WIFI, DutPairingModeEnum.NFC_WIFI):
        arguments.append(f"--wifi-ssid {config.network.wifi.ssid}")
        arguments.append(f"--wifi-passphrase {config.network.wifi.password}")
    elif pairing_mode in (
        DutPairingModeEnum.BLE_THREAD,
        DutPairingModeEnum.NFC_THREAD,
        DutPairingModeEnum.THREAD_MESHCOP,
    ):
        dataset_hex = await __thread_dataset_hex(config.network.thread)
        arguments.append(f"--thread-dataset-hex {dataset_hex}")

        # Add Border Agent parameters for THREAD_MESHCOP
        if pairing_mode == DutPairingModeEnum.THREAD_MESHCOP:
            thread_config = config.network.thread
            if thread_config.ba_host:
                arguments.append(f"--thread-ba-host {thread_config.ba_host}")
            if thread_config.ba_port:
                arguments.append(f"--thread-ba-port {thread_config.ba_port}")

    # NFC pairing modes don't need discriminator and passcode in the arguments,
    # since it is provided directly by the NFC tag.
    # Also, if manual-code or qr-code and also discriminator and passcode are provided,
    # the test will think that we're trying to commission 2 DUTs and it will fail
    if pairing_mode in NFC_PAIRING_MODES:
        if dut_config.discriminator is not None or dut_config.setup_code is not None:
            logger.warning(
                f"pairing_mode is {pairing_mode}: discriminator and setup_code from"
                " project config are ignored. Onboarding data is read from the NFC tag."
            )
        # Ensure NFC_Reader_index is always passed to the SDK runner.
        # If not already present in int-arg, prepend NFC_Reader_index:0 so it
        # goes through the existing _SPLIT_ARGS loop as a single --int-arg block.
        int_arg = (test_parameters.get("int-arg") or "") if test_parameters else ""
        if "NFC_Reader_index" not in int_arg:
            # Use a local copy to avoid side effects on the config object
            test_parameters = test_parameters.copy() if test_parameters else {}
            test_parameters["int-arg"] = (
                f"NFC_Reader_index:0 {int_arg}".strip()
                if int_arg
                else "NFC_Reader_index:0"
            )
    elif (
        "manual-code" not in test_parameters.keys() if test_parameters else True
    ) and ("qr-code" not in test_parameters.keys() if test_parameters else True):
        # Retrieve arguments from dut_config
        arguments.append(f"--discriminator {dut_config.discriminator}")
        arguments.append(f"--passcode {dut_config.setup_code}")

    # Retrieve arguments from test_parameters.
    # Typed SDK args (--json-arg, --string-arg, etc.) may contain special
    # characters such as braces and quotes that the container shell would
    # mangle if embedded in a single string token.
    # Emit the flag and each NAME:VALUE pair as separate list entries.
    # Single-quote pairs that contain shell-special characters so the
    # container shell does not perform brace expansion or word splitting.
    # json-arg is always a single NAME:JSON token — never split on spaces,
    # as the JSON value itself may contain spaces.
    # Other typed args (int-arg, string-arg, etc.) use plain NAME:VALUE pairs
    # with no spaces, so splitting on spaces is safe for them.
    if test_parameters:
        skipped = (
            yaml_only_parameters(test_parameters, runner_options, YAML_PARAMETER_NAMES)
            if runner_options is not None
            else set()
        )
        if skipped:
            logger.info(
                "Test parameters used only by YAML tests, not passed to the SDK Python"
                f" test runner: {', '.join(sorted(skipped))}"
            )
        for name, value in test_parameters.items():
            if name in skipped:
                continue
            # An empty PAA path would emit a flag with no value; it is either
            # replaced by the default above or omitted.
            if name == TEST_PARAMETER_PAA_TRUST_STORE_PATH_KEY and not paa_path:
                continue
            if isinstance(value, (dict, list)):
                arg_value = json.dumps(value, separators=(",", ":"))
            elif value is not None:
                arg_value = str(value)
            else:
                arg_value = ""
            if name in _SPLIT_ARGS:
                arguments.append(f"--{name}")
                pairs = [arg_value] if name == "json-arg" else arg_value.split(" ")
                for pair in pairs:
                    if pair:
                        if any(c in pair for c in _SHELL_SPECIAL):
                            arguments.append(f"'{pair}'")
                        else:
                            arguments.append(pair)
            else:
                arguments.append(f"--{name} {arg_value}")

    return arguments


def format_native_log_line(line: str) -> str:
    """Formats a native SDK log line as the SDK's Python log lines are formatted,
    "[MatterTest] MM-DD HH:MM:SS.mmm LEVEL <message>". Other lines are returned
    unchanged.
    """
    match = _NATIVE_LOG_LINE.match(line)
    if not match or match["color"] not in _NATIVE_LOG_LEVELS:
        return line
    timestamp = datetime.fromtimestamp(int(match["seconds"]), tz=timezone.utc)
    return (
        f"[MatterTest] {timestamp:%m-%d %H:%M:%S}.{match['millis']}"
        f" {_NATIVE_LOG_LEVELS[match['color']]} {match['message']}"
    )


def handle_logs(log_generator: Iterable[bytes], logger: loguru.Logger) -> None:
    for chunk in log_generator:
        decoded_log = chunk.decode().strip()
        log_lines = decoded_log.splitlines()
        for line in log_lines:
            logger.log(PYTHON_TEST_LEVEL, format_native_log_line(line))


class DUTCommissioningError(Exception):
    pass


class InvalidTestParametersError(Exception):
    """Raised when test_parameters contain options the SDK test runner rejects."""


def read_runner_help(sdk_container: SDKContainer) -> str | None:
    """The full --help text of the SDK test runner (no side effects).

    Blocking: it runs a command in the SDK container. Returns None if it cannot be
    read.
    """
    exec_result = sdk_container.send_command(
        "--help", prefix=f"{EXECUTABLE} {RUNNER_CLASS_PATH}"
    )
    output = exec_result.output
    if exec_result.exit_code != 0 or not isinstance(output, (bytes, str)):
        return None
    text = output.decode(errors="replace") if isinstance(output, bytes) else output
    return strip_runner_help_preamble(text) or None


def read_runner_options(sdk_container: SDKContainer) -> set[str] | None:
    """Options the SDK test runner accepts, read from its --help (no side effects).

    Blocking: it runs a command in the SDK container. Returns None if they cannot be
    determined.
    """
    exec_result = sdk_container.send_command(
        "--help", prefix=f"{EXECUTABLE} {RUNNER_CLASS_PATH}"
    )
    output = exec_result.output
    help_text = (
        output.decode(errors="replace") if isinstance(output, bytes) else str(output)
    )
    runner_options = parse_runner_options(help_text)
    if exec_result.exit_code != 0 or not runner_options:
        logger.warning(
            "Could not read the SDK test runner options"
            f" (exit code: {exec_result.exit_code})"
        )
        return None
    return runner_options


async def validate_test_parameters(
    sdk_container: SDKContainer, test_parameters: dict | None
) -> set[str] | None:
    """Fail fast if test_parameters contain options the SDK test runner rejects.

    This is the safety net behind the check done when a test run is created through
    the API (which uses the options cached at test generation time): it asks the
    runner in the container directly, before any DUT interaction, so a typo such as
    `--prompt_timeout` ends the run immediately with a clear message.

    If the runner's options cannot be determined, validation is skipped: the runner
    itself still rejects bad arguments, this check only makes that failure earlier.

    Returns:
        The runner's options, to pass to `generate_command_arguments`. None if there
        are no test parameters or the options cannot be determined.

    Raises:
        InvalidTestParametersError: if one or more test parameters are unknown.
    """
    if not test_parameters:
        return None

    try:
        runner_options = await asyncio.to_thread(read_runner_options, sdk_container)
    except Exception as error:
        # The probe is optional: it must never be what fails the suite setup.
        logger.warning(
            "Could not read the SDK test runner options, skipping test parameter"
            f" validation: {error}"
        )
        return None

    if runner_options is None:
        # read_runner_options already logged why the options are unavailable.
        return None

    message = describe_invalid_test_parameters(
        test_parameters, runner_options, YAML_PARAMETER_NAMES
    )
    if message:
        raise InvalidTestParametersError(message)
    return runner_options


def __retrieve_storage_path(config: TestEnvironmentConfigMatter) -> Path:
    storage_path = ADMIN_STORAGE_FILE_CONTAINER_DEFAULT_PATH.joinpath(
        ADMIN_STORAGE_FILE_DEFAULT_NAME
    )

    if (
        config.test_parameters
        and TEST_PARAMETER_STORAGE_PATH_KEY in config.test_parameters
        and config.test_parameters[TEST_PARAMETER_STORAGE_PATH_KEY]
    ):
        storage_path = Path(config.test_parameters[TEST_PARAMETER_STORAGE_PATH_KEY])
    return storage_path


def _container_logs_enabled(config: TestEnvironmentConfigMatter) -> bool:
    """Whether container-operation logging is enabled.

    Controlled by the project's th_config.enable_container_logs; when not set,
    container logs are disabled.
    """
    enable_container_logs = (
        config.th_config.enable_container_logs if config.th_config else None
    )
    return bool(enable_container_logs)


def __copy_admin_storage_file(
    config: TestEnvironmentConfigMatter,
    logger: loguru.Logger,
) -> None:
    sdk_container = SDKContainer(logger)

    storage_path = __retrieve_storage_path(config)

    logger.info(f"Copy file '{storage_path}' from container")
    sdk_container.copy_file_from_container(
        container_file_path=Path(storage_path),
        destination_path=ADMIN_STORAGE_FILE_HOST_PATH,
        destination_file_name=ADMIN_STORAGE_FILE_DEFAULT_NAME,
        enable_container_logs=_container_logs_enabled(config),
    )


def capture_admin_storage_file(
    config: TestEnvironmentConfigMatter,
    logger: loguru.Logger,
) -> None:
    """Re-capture admin_storage.json from the still-running container to the host
    snapshot, so the snapshot reflects the message counters as they stood at the end
    of this run rather than only as they stood right after the last commissioning.
    """
    __copy_admin_storage_file(config, logger)


def _test_output_file_path() -> Path:
    # Navigate up to the sdk_tests directory
    sdk_tests_path = next(
        (p for p in Path(__file__).resolve().parents if p.name == "sdk_tests"),
        Path(__file__).parents[3],
    )
    return sdk_tests_path / TEST_OUTPUT_FILE_PATH


def remove_stale_test_output_file(logger: loguru.Logger) -> None:
    """Remove test_output.txt left over from a previous execution.

    The SDK only (re)creates this file once it gets past argument parsing. If it
    fails earlier (e.g. no NFC tag on the reader), the file from the previous run
    would otherwise be logged as if it belonged to the current one.
    """
    try:
        _test_output_file_path().unlink(missing_ok=True)
    except OSError as e:
        logger.warning(f"Could not remove stale test_output.txt: {e}")


def log_test_output_file(logger: loguru.Logger) -> None:
    """Log the entire content of test_output.txt file.

    Args:
        logger: Logger instance to write logs to
    """
    try:
        file_output_path = _test_output_file_path()

        if file_output_path.exists():
            with open(file_output_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
                if content.strip():  # Only log if there's actual content
                    lines = content.split("\n")
                    content = "\n".join(format_native_log_line(line) for line in lines)
                    logger.log(PYTHON_TEST_LEVEL, content)
        else:
            logger.debug(f"test_output.txt not found at {file_output_path}")
    except (OSError, IndexError) as e:
        logger.warning(f"Could not read test_output.txt: {e}")


async def commission_device(
    config: TestEnvironmentConfigMatter,
    logger: loguru.Logger,
    runner_options: set[str] | None = None,
) -> None:
    sdk_container = SDKContainer(logger)

    command = [f"{RUNNER_CLASS_PATH} --commission"]
    command_arguments = await generate_command_arguments(
        config, runner_options=runner_options
    )
    command.extend(command_arguments)

    remove_stale_test_output_file(logger)

    # Every call below is a blocking Docker API call or local file I/O
    # (send_command/exec_exit_code hit the Docker daemon; handle_logs blocks
    # for the full commissioning conversation with the DUT, reading a live
    # Docker exec socket). Offload each to a thread so a long commissioning
    # exchange doesn't freeze the whole backend's event loop (issue: a ~14s
    # full-process freeze was observed with these calls made directly).
    exec_result = await asyncio.to_thread(
        sdk_container.send_command,
        command,
        prefix=EXECUTABLE,
        is_stream=True,
        is_socket=False,
        enable_container_logs=_container_logs_enabled(config),
    )

    await asyncio.to_thread(handle_logs, cast(Generator, exec_result.output), logger)

    exit_code = await asyncio.to_thread(
        sdk_container.exec_exit_code, exec_result.exec_id
    )

    # Print all content from test_output.txt file after commissioning. This is
    # done before checking the exit code, since the reason for a commissioning
    # failure is only present in this file.
    logger.info("---- Start of commissioning test output ----")
    await asyncio.to_thread(log_test_output_file, logger)
    logger.info("---- End of commissioning test output ----")

    if exit_code:
        raise DUTCommissioningError("Failed to commission DUT")

    # Copy admin_storage.json file from container, in case the user wants to
    # reuse this information in the next execution. This duplicates the capture
    # PythonTestSuite.cleanup() does unconditionally at the end of the suite run,
    # but is kept intentionally: if the container is torn down abnormally before
    # cleanup() runs, this is the only snapshot that survives.
    await asyncio.to_thread(__copy_admin_storage_file, config, logger)


async def __thread_dataset_hex(
    thread_config: ThreadAutoConfig | ThreadExternalConfig,
) -> str:
    hex_dataset = ""

    if isinstance(thread_config, ThreadExternalConfig):
        hex_dataset = thread_config.operational_dataset_hex
    elif isinstance(thread_config, ThreadAutoConfig):
        if thread_config.operational_dataset_hex:
            hex_dataset = thread_config.operational_dataset_hex
        else:
            border_router: ThreadBorderRouter = ThreadBorderRouter()

            # Expecting false as the OTBR is started in the suite's setup.
            # Either way, if true, we try to start and configure the container in case
            # there's no OTBR application running.
            if await border_router.start_device(thread_config):
                await border_router.form_thread_topology()

            hex_dataset = border_router.active_dataset

    return hex_dataset


async def should_perform_new_commissioning(
    prompt_support: UserPromptSupport,
    config: TestEnvironmentConfigMatter,
    logger: loguru.Logger,
) -> bool:
    sdk_container = SDKContainer(logger)

    # If the admin storage file exists, prompt user if the execution should retrieve
    # the previous commissioning information or if it should perform a
    # new commissioning
    if ADMIN_STORAGE_FILE_HOST.exists():
        user_response = await prompt_reuse_commissioning(prompt_support, logger)
        if user_response == PromptOption.PASS:
            logger.info(f"Copying file {str(ADMIN_STORAGE_FILE_HOST)} to container")

            storage_path = __retrieve_storage_path(config)

            sdk_container.copy_file_to_container(
                host_file_path=ADMIN_STORAGE_FILE_HOST,
                destination_container_path=storage_path,
                enable_container_logs=_container_logs_enabled(config),
            )
            return False

    return True
