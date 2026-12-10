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

from unittest import mock

import pytest

from app.container_manager import container_manager
from app.tests.conftest import real_sdk_container  # noqa: F401
from app.tests.utils.docker import make_fake_container
from test_collections.matter.config import matter_settings

from ..exec_run_in_container import ExecResultExtended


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

    mock_create_container.assert_called_once_with(
        docker_image, real_sdk_container.run_parameters, enable_container_logs=None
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
async def test_start_mounts_exchange_folder_and_sets_env_var_when_present(
    real_sdk_container,  # noqa
    tmp_path,
) -> None:
    with mock.patch(
        "test_collections.matter.sdk_tests.support.sdk_container.EXCHANGE_PATH",
        tmp_path,
    ), mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ) as mock_create_container:
        await real_sdk_container.start()

    run_parameters = mock_create_container.call_args.args[1]
    # Same path inside and outside, so there is nothing to translate
    assert run_parameters["volumes"][tmp_path] == {
        "bind": str(tmp_path),
        "mode": "rw",
    }
    assert run_parameters["environment"] == {"TH_EXCHANGE_DIR": str(tmp_path)}
    # The shared class-level parameters must not be mutated
    assert tmp_path not in real_sdk_container.run_parameters["volumes"]
    assert "environment" not in real_sdk_container.run_parameters

    # clean up:
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_start_creates_exchange_subdirs_when_root_exists(
    real_sdk_container,  # noqa
    tmp_path,
) -> None:
    with mock.patch(
        "test_collections.matter.sdk_tests.support.sdk_container.EXCHANGE_PATH",
        tmp_path,
    ), mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ):
        await real_sdk_container.start()

    assert (tmp_path / "in").is_dir()
    assert (tmp_path / "out").is_dir()

    # clean up:
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_start_does_not_create_missing_exchange_root(
    real_sdk_container,  # noqa
    tmp_path,
) -> None:
    missing_root = tmp_path / "th-exchange"
    with mock.patch(
        "test_collections.matter.sdk_tests.support.sdk_container.EXCHANGE_PATH",
        missing_root,
    ), mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ) as mock_create_container:
        await real_sdk_container.start()

    # Container still starts; nothing is mounted and the root is left for the host
    mock_create_container.assert_called_once()
    run_parameters = mock_create_container.call_args.args[1]
    assert missing_root not in run_parameters["volumes"]
    assert "environment" not in run_parameters
    assert not missing_root.exists()

    # clean up:
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_start_continues_when_exchange_folder_cannot_be_checked(
    real_sdk_container,  # noqa
) -> None:
    # Path.is_dir() only turns "not found" into False. Other errors (permission,
    # I/O) are raised, and must not stop the SDK container from starting.
    unreadable = mock.MagicMock()
    unreadable.is_dir.side_effect = PermissionError("Permission denied")
    unreadable.__str__.return_value = "/var/th-exchange"

    with mock.patch(
        "test_collections.matter.sdk_tests.support.sdk_container.EXCHANGE_PATH",
        unreadable,
    ), mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=real_sdk_container, attribute="logger"
    ) as mock_logger, mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ) as mock_create_container:
        await real_sdk_container.start()

    mock_create_container.assert_called_once()
    run_parameters = mock_create_container.call_args.args[1]
    assert "environment" not in run_parameters
    assert not any(str(key) == "/var/th-exchange" for key in run_parameters["volumes"])

    # Logged once as an error with the cause, not as the "not found" warning
    mock_logger.error.assert_called_once()
    assert "Permission denied" in mock_logger.error.call_args.args[0]
    mock_logger.warning.assert_not_called()

    # clean up:
    real_sdk_container._SDKContainer__container = None


@pytest.mark.asyncio
async def test_start_warns_without_error_when_exchange_folder_missing(
    real_sdk_container,  # noqa
    tmp_path,
) -> None:
    missing_root = tmp_path / "th-exchange"
    with mock.patch(
        "test_collections.matter.sdk_tests.support.sdk_container.EXCHANGE_PATH",
        missing_root,
    ), mock.patch.object(
        target=real_sdk_container, attribute="is_running", return_value=False
    ), mock.patch.object(
        target=real_sdk_container, attribute="logger"
    ) as mock_logger, mock.patch.object(
        target=container_manager, attribute="get_container", return_value=None
    ), mock.patch.object(
        target=container_manager, attribute="create_container"
    ):
        await real_sdk_container.start()

    mock_logger.error.assert_not_called()
    assert any(
        "not found" in call.args[0] for call in mock_logger.warning.call_args_list
    )

    # clean up:
    real_sdk_container._SDKContainer__container = None
