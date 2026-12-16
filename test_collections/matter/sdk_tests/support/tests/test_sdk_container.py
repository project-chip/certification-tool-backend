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

# type: ignore
# Ignore mypy type check for this file

from pathlib import Path
from unittest import mock

import pytest

from app.container_manager import container_manager
from app.tests.conftest import real_sdk_container  # noqa: F401
from app.tests.utils.docker import make_fake_container
from test_collections.matter.config import matter_settings

from ..exec_run_in_container import ExecResultExtended


@pytest.fixture(autouse=True)
def th_started_with_start_sh(monkeypatch) -> None:
    # Set by scripts/start.sh on the TH, and required to start the SDK container
    monkeypatch.setenv(
        "BACKEND_FILEPATH_ON_HOST", "/home/anyone/certification-tool/backend"
    )


@pytest.mark.asyncio
async def test_start(real_sdk_container) -> None:  # noqa
    # Values to verify
    docker_image = f"{matter_settings.SDK_DOCKER_IMAGE}:\
{matter_settings.SDK_DOCKER_TAG}"

    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ) as mock_create_container:
        await real_sdk_container.start()

    # Literal values on purpose: the exchange folder is the contract with the tests
    # running in the container (host side follows the install directory).
    expected_run_parameters = {
        **real_sdk_container.run_parameters,
        "environment": {"TH_EXCHANGE_DIR": "/var/th-exchange"},
        "volumes": {
            **real_sdk_container.run_parameters["volumes"],
            Path("/home/anyone/certification-tool/th-exchange"): {
                "bind": "/var/th-exchange",
                "mode": "rw",
            },
        },
    }
    mock_create_container.assert_called_once_with(
        docker_image, expected_run_parameters, enable_container_logs=None
    )
    assert real_sdk_container._SDKContainer__container is not None

    # clean up:
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_not_start_when_running(real_sdk_container) -> None:  # noqa
    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=True
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ) as mock_create_container:
        await real_sdk_container.start()

    mock_create_container.assert_not_called()
    assert real_sdk_container._SDKContainer__container is None


@pytest.mark.asyncio
async def test_destroy_container_running(real_sdk_container) -> None:  # noqa
    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="destroy"
    ) as mock_destroy, mock.patch.object(
        target=container_manager, attribute="create_container"
    ):
        await real_sdk_container.start()

        assert real_sdk_container._SDKContainer__container is not None

        real_sdk_container.destroy()

    mock_destroy.assert_called()
    assert real_sdk_container._SDKContainer__container is None


@pytest.mark.asyncio
async def test_destroy_container_not_running(real_sdk_container) -> None:  # noqa
    with mock.patch.object(
        target=container_manager, attribute="destroy"
    ) as mock_destroy:
        real_sdk_container.destroy()

    mock_destroy.assert_not_called()
    assert real_sdk_container._SDKContainer__container is None


@pytest.mark.asyncio
async def test_destroy_container_once(real_sdk_container) -> None:  # noqa
    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="destroy"
    ) as mock_destroy, mock.patch.object(
        target=container_manager,
        attribute="create_container",
        return_value=make_fake_container(),
    ):
        await real_sdk_container.start()

        real_sdk_container.destroy()
        real_sdk_container.destroy()

    mock_destroy.assert_called_once()
    assert real_sdk_container._SDKContainer__container is None


def test_send_command_without_starting(real_sdk_container) -> None:  # noqa
    try:
        real_sdk_container.send_command("--help", prefix="cmd-prefix")
        assert False
    except Exception as e:
        # Not able to check SDKContainerNotRunning type since it's mocked at conftest.py
        assert type(e).__name__ == "SDKContainerNotRunning"
        assert True


@pytest.mark.asyncio
async def test_send_command_default_prefix(real_sdk_container) -> None:  # noqa
    fake_container = make_fake_container()
    cmd = "--help"
    cmd_prefix = "cmd-prefix"
    mock_result = ExecResultExtended(0, "log output".encode(), "ID", mock.MagicMock())

    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager,
        attribute="create_container",
        return_value=fake_container,
    ), mock.patch(
        target=(
            "test_collections.matter.sdk_tests.support.sdk_container"
            ".exec_run_in_container"
        ),
        return_value=mock_result,
    ) as mock_exec_run:
        await real_sdk_container.start()

        result = real_sdk_container.send_command(cmd, prefix=cmd_prefix)

    mock_exec_run.assert_called_once_with(
        fake_container,
        f"{cmd_prefix} {cmd}",
        socket=False,
        stream=False,
        stdin=True,
        detach=False,
    )
    assert result == mock_result

    # clean up:
    real_sdk_container._SDKContainer__last_exec_id = None
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_send_command_logs_shell_command_when_enabled(
    real_sdk_container,  # noqa
) -> None:
    fake_container = make_fake_container()
    mock_result = ExecResultExtended(0, "log output".encode(), "ID", mock.MagicMock())
    real_sdk_container._SDKContainer__container = fake_container

    with mock.patch(
        target=(
            "test_collections.matter.sdk_tests.support.sdk_container"
            ".exec_run_in_container"
        ),
        return_value=mock_result,
    ), mock.patch.object(real_sdk_container, "logger") as mock_logger:
        real_sdk_container.send_command(
            "--help", prefix="cmd-prefix", enable_container_logs=True
        )

    mock_logger.info.assert_any_call(mock.ANY)
    # One "Sending command..." line plus one for the equivalent shell command.
    assert mock_logger.info.call_count == 2

    # clean up:
    real_sdk_container._SDKContainer__last_exec_id = None
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_send_command_does_not_log_shell_command_when_disabled(
    real_sdk_container,  # noqa
) -> None:
    fake_container = make_fake_container()
    mock_result = ExecResultExtended(0, "log output".encode(), "ID", mock.MagicMock())
    real_sdk_container._SDKContainer__container = fake_container

    with mock.patch(
        target=(
            "test_collections.matter.sdk_tests.support.sdk_container"
            ".exec_run_in_container"
        ),
        return_value=mock_result,
    ), mock.patch.object(real_sdk_container, "logger") as mock_logger:
        real_sdk_container.send_command(
            "--help", prefix="cmd-prefix", enable_container_logs=False
        )

    # Only the "Sending command..." line, no equivalent shell command line.
    assert mock_logger.info.call_count == 1

    # clean up:
    real_sdk_container._SDKContainer__last_exec_id = None
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_send_command_custom_prefix(real_sdk_container) -> None:  # noqa
    fake_container = make_fake_container()
    cmd = "--help"
    cmd_prefix = "cat"
    mock_result = ExecResultExtended(0, "log output".encode(), "ID", mock.MagicMock())

    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager,
        attribute="create_container",
        return_value=fake_container,
    ), mock.patch(
        target=(
            "test_collections.matter.sdk_tests.support.sdk_container"
            ".exec_run_in_container"
        ),
        return_value=mock_result,
    ) as mock_exec_run:
        await real_sdk_container.start()

        result = real_sdk_container.send_command(cmd, prefix=cmd_prefix)

    mock_exec_run.assert_called_once_with(
        fake_container,
        f"{cmd_prefix} {cmd}",
        socket=False,
        stream=False,
        stdin=True,
        detach=False,
    )
    assert result == mock_result

    # clean up:
    real_sdk_container._SDKContainer__last_exec_id = None
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_start_mounts_apps_dir_read_only(real_sdk_container) -> None:  # noqa
    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ) as mock_create_container:
        await real_sdk_container.start(apps_dir="/opt/apps")

    run_parameters = mock_create_container.call_args.args[1]
    assert run_parameters["volumes"]["/opt/apps"] == {
        "bind": "/launch_dir/apps",
        "mode": "ro",
    }
    # The shared class-level parameters must not be mutated
    assert "/opt/apps" not in real_sdk_container.run_parameters["volumes"]

    # clean up:
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
@pytest.mark.parametrize("backend_filepath_on_host", [None, ""])
async def test_start_fails_without_backend_filepath_on_host(
    real_sdk_container,  # noqa
    monkeypatch,
    backend_filepath_on_host,
) -> None:
    # docker compose passes a blank value, not a missing one, when it isn't exported
    if backend_filepath_on_host is None:
        monkeypatch.delenv("BACKEND_FILEPATH_ON_HOST")
    else:
        monkeypatch.setenv("BACKEND_FILEPATH_ON_HOST", backend_filepath_on_host)

    with mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ) as mock_get_container, mock.patch.object(
        target=container_manager, attribute="create_container"
    ) as mock_create_container:
        with pytest.raises(RuntimeError, match="BACKEND_FILEPATH_ON_HOST"):
            await real_sdk_container.start()

    # It fails before touching an existing container or creating a new one
    mock_get_container.assert_not_called()
    mock_create_container.assert_not_called()
