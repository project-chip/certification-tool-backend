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
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Union

import loguru
from docker.models.containers import Container

from app.container_manager import container_manager
from app.container_manager.container_manager import resolve_container_logs_enabled
from app.container_manager.docker_shell_commands import (
    SHELL_CMD_LOG_PREFIX,
    docker_exec_command,
)
from app.schemas.pics import PICS, PICSError
from app.singleton import Singleton
from app.test_engine.logger import test_engine_logger as logger
from test_collections.matter.config import matter_settings

from .exec_run_in_container import ExecResultExtended, exec_run_in_container
from .pics import set_pics_command
from .wifi_container import WIFI_FIXTURE_ROOT

# Trace mount
LOCAL_LOGS_PATH = Path("/var/tmp")
DOCKER_LOGS_PATH = "/logs"

# Exchange folder mount: a git-ignored folder in the TH install directory, created by
# scripts/start.sh, to pass files in and out of the tests (e.g. provider_log_path).
# The TH never cleans it up.
DOCKER_EXCHANGE_PATH = "/var/th-exchange"
# Set in the SDK container, so tests can detect they run in the TH and where to put
# their files.
EXCHANGE_ENV_VAR = "TH_EXCHANGE_DIR"


def exchange_host_path(backend_filepath_on_host: Optional[str]) -> Optional[Path]:
    """Host path of the exchange folder: th-exchange, next to the backend folder.

    BACKEND_FILEPATH_ON_HOST (set by scripts/start.sh, passed by docker-compose) is the
    backend folder on the host, so this doesn't depend on the user name. Without it
    (e.g. plain docker compose) the host path is unknown and None is returned, instead
    of guessing: Docker would create the wrong folder on the host.
    """
    if not backend_filepath_on_host:
        return None
    return Path(backend_filepath_on_host).parent / "th-exchange"


def exchange_run_parameters(backend_filepath_on_host: Optional[str]) -> Dict[str, Any]:
    """Volume and environment sharing the exchange folder with the SDK container.

    Both are empty when the host path is unknown.
    """
    host_path = exchange_host_path(backend_filepath_on_host)
    if host_path is None:
        return {"volumes": {}, "environment": {}}
    return {
        "volumes": {host_path: {"bind": DOCKER_EXCHANGE_PATH, "mode": "rw"}},
        "environment": {EXCHANGE_ENV_VAR: DOCKER_EXCHANGE_PATH},
    }


EXCHANGE_RUN_PARAMETERS = exchange_run_parameters(os.getenv("BACKEND_FILEPATH_ON_HOST"))
if not EXCHANGE_RUN_PARAMETERS["volumes"]:
    logger.warning(
        "BACKEND_FILEPATH_ON_HOST is not set, so the exchange folder is not mounted"
        " into the SDK container. Start the TH with scripts/start.sh to use it."
    )

# PAA Cert mount
LOCAL_PAA_CERTS_PATH = Path("/var/paa-root-certs")
DOCKER_PAA_CERTS_PATH = "/paa-root-certs"

# Credentials Development mount
LOCAL_CREDENTIALS_DEVELOPMENT_PATH = Path("/var/credentials/development")
DOCKER_CREDENTIALS_DEVELOPMENT_PATH = "/credentials/development"

# Helper app binaries mount (e.g. chip-ota-provider-app), matches the path used when
# running the tests from the SDK docker image directly.
DOCKER_APPS_PATH = "/launch_dir/apps"

# wpa_supplicant mount (required for CNET tests to manage Wi-Fi networks)
LOCAL_WPA_SUPPLICANT_PATH = Path("/var/run/wpa_supplicant")
DOCKER_WPA_SUPPLICANT_PATH = "/var/run/wpa_supplicant"

# Python Testing Folder
LOCAL_TEST_COLLECTIONS_PATH = (
    "/home/ubuntu/certification-tool/backend/test_collections/matter"
)

LOCAL_PYTHON_TESTING_PATH = Path(
    LOCAL_TEST_COLLECTIONS_PATH + "/sdk_tests/sdk_checkout/python_testing"
)
DOCKER_PYTHON_TESTING_PATH = "/root/python_testing"

# RPC Client Running on SDK Container
LOCAL_RPC_PYTHON_TESTING_PATH = Path(
    LOCAL_TEST_COLLECTIONS_PATH + "/sdk_tests/support/python_testing/models/rpc_client/"
    "test_harness_client.py"
)
DOCKER_RPC_PYTHON_TESTING_PATH = "/root/python_testing/scripts/sdk/matter_testing_infrastructure/chip/testing/test_harness_client.py"  # noqa


class SDKContainerNotRunning(Exception):
    """Raised when we attempt to use the docker container, but it is not running"""


class SDKContainerRetrieveExitCodeError(Exception):
    """Raised when there's an error in the attempt to retrieve an execution's exit
    code"""


class SDKContainer(metaclass=Singleton):
    """
    Base class for the SDK container to be setup and managed.

    Usage:
    Create an instance by calling initializer. When ready to use, ...
    """

    container_name = matter_settings.SDK_CONTAINER_NAME
    image_tag = f"{matter_settings.SDK_DOCKER_IMAGE}:{matter_settings.SDK_DOCKER_TAG}"
    run_parameters: Dict[str, Any] = {
        "privileged": True,
        "detach": True,
        "network": "host",
        "name": container_name,
        "command": "tail -f /dev/null",  # while true
        "environment": EXCHANGE_RUN_PARAMETERS["environment"],
        "volumes": {
            "/var/run/dbus/system_bus_socket": {
                "bind": "/var/run/dbus/system_bus_socket",
                "mode": "rw",
            },
            # Shared with the Wi-Fi fixture container. Mounted unconditionally
            # because this container is a singleton started before the configuration
            # is read, and docker creates the directory if no fixture has ever run.
            # A test therefore has to reach a control socket to know it has a
            # fixture, rather than trusting what it finds here.
            WIFI_FIXTURE_ROOT: {
                "bind": WIFI_FIXTURE_ROOT,
                "mode": "rw",
            },
            LOCAL_LOGS_PATH: {
                "bind": DOCKER_LOGS_PATH,
                "mode": "rw",
            },
            **EXCHANGE_RUN_PARAMETERS["volumes"],
            LOCAL_PAA_CERTS_PATH: {
                "bind": DOCKER_PAA_CERTS_PATH,
                "mode": "ro",
            },
            LOCAL_CREDENTIALS_DEVELOPMENT_PATH: {
                "bind": DOCKER_CREDENTIALS_DEVELOPMENT_PATH,
                "mode": "ro",
            },
            LOCAL_PYTHON_TESTING_PATH: {
                "bind": DOCKER_PYTHON_TESTING_PATH,
                "mode": "rw",
            },
            LOCAL_RPC_PYTHON_TESTING_PATH: {
                "bind": DOCKER_RPC_PYTHON_TESTING_PATH,
                "mode": "rw",
            },
        },
    }

    def __init__(
        self,
        logger: loguru.Logger = logger,
    ) -> None:
        """
        Args:
            logger (Logger, optional): Optional logger injection. Defaults to standard
            self.logger.
        """
        self.__container: Optional[Container] = None

        self.__pics_file_created = False
        self.logger = logger

    @property
    def pics_file_created(self) -> bool:
        return self.__pics_file_created

    def __destroy_existing_container(
        self, enable_container_logs: Optional[bool] = None
    ) -> None:
        """This will kill and remove any existing container using the same name."""
        existing_container = container_manager.get_container(self.container_name)
        if existing_container is not None:
            logger.info(
                f'Existing container named "{self.container_name}" found. Destroying.'
            )
            container_manager.destroy(
                existing_container, enable_container_logs=enable_container_logs
            )

    def is_running(self) -> bool:
        if self.__container is None:
            return False
        else:
            return container_manager.is_running(self.__container)

    @staticmethod
    def __optional_volumes(apps_dir: Optional[str] = None) -> Dict[Any, Any]:
        # Only mount paths that exist on the host, so hosts without them
        # (no Wi-Fi hardware, Docker Desktop for Mac, rootless Docker) can
        # still start the SDK container.
        volumes: Dict[Any, Any] = {}

        if LOCAL_WPA_SUPPLICANT_PATH.is_dir():
            volumes[LOCAL_WPA_SUPPLICANT_PATH] = {
                "bind": DOCKER_WPA_SUPPLICANT_PATH,
                "mode": "rw",
            }

        # The path is resolved by the Docker host, so it can't be verified here.
        if apps_dir:
            volumes[apps_dir] = {"bind": DOCKER_APPS_PATH, "mode": "ro"}

        return volumes

    async def start(
        self,
        enable_container_logs: Optional[bool] = None,
        apps_dir: Optional[str] = None,
    ) -> None:
        """Creates the SDK container.

        Args:
            enable_container_logs: Per-project container logging override.
            apps_dir: Host folder mounted read-only at DOCKER_APPS_PATH.

        Returns only when the container is created.
        """

        if self.is_running():
            self.logger.info(
                "SDK container already running, no need to start a new container"
            )
            return

        # Ensure there's no existing container running using the same name.
        self.__destroy_existing_container(enable_container_logs)

        run_parameters = {
            **self.run_parameters,
            "volumes": {
                **self.run_parameters["volumes"],
                **self.__optional_volumes(apps_dir),
            },
        }

        # Async return when the container is running
        self.__container = await container_manager.create_container(
            self.image_tag,
            run_parameters,
            enable_container_logs=enable_container_logs,
        )

        self.logger.info(
            f"{self.container_name} container started"
            f" with configuration: {run_parameters}"
        )

    def destroy(self, enable_container_logs: Optional[bool] = None) -> None:
        """Destroy the container."""
        if self.__container is not None:
            container_manager.destroy(
                self.__container, enable_container_logs=enable_container_logs
            )
        self.__container = None

    def send_command(
        self,
        command: Union[str, list],
        prefix: str,
        is_stream: bool = False,
        is_socket: bool = False,
        is_detach: bool = False,
        enable_container_logs: Optional[bool] = None,
    ) -> ExecResultExtended:
        if self.__container is None:
            raise SDKContainerNotRunning()

        full_cmd = [prefix]
        if isinstance(command, list):
            full_cmd += command
        else:
            full_cmd.append(str(command))

        full_cmd_str = " ".join(full_cmd)
        self.logger.info("Sending command to SDK container: " + full_cmd_str)

        # Log equivalent shell command
        if resolve_container_logs_enabled(enable_container_logs):
            shell_cmd = docker_exec_command(
                self.container_name,
                full_cmd_str,
                stdin=True,
                detach=is_detach,
            )
            self.logger.info(f"{SHELL_CMD_LOG_PREFIX}{shell_cmd}")

        result = exec_run_in_container(
            self.__container,
            full_cmd_str,
            socket=is_socket,
            stream=is_stream,
            stdin=True,
            detach=is_detach,
        )

        return result

    def exec_exit_code(self, exec_id: str) -> Optional[int]:
        if self.__container is None:
            raise SDKContainerRetrieveExitCodeError(
                "No SDK container, cannot get execution exit code"
            )

        exec_data = self.__container.client.api.exec_inspect(exec_id)

        if exec_data is None:
            raise SDKContainerRetrieveExitCodeError(
                f"Docker didn't return any execution metadata for exec_id {exec_id}"
            )

        return exec_data.get("ExitCode")

    def set_pics(self, pics: PICS) -> None:
        """Sends command to create pics file.

        Args:
            pics (PICS): PICS that contains all the pics codes

        Raises:
            PICSError: If creating PICS file inside the container fails.
        """
        # List of default PICS which needs to set specifically in TH are added here.
        # These PICS are applicable for CI / Chip tool testing purposes only.
        # These PICS are unknown / not visible to external users.

        prefix, cmd = set_pics_command(pics)

        exec_result = self.send_command(cmd, prefix=prefix)

        if exec_result.exit_code != 0:
            raise PICSError("Creating PICS file failed")

        self.__pics_file_created = True

    def reset_pics_state(self) -> None:
        self.__pics_file_created = False

    def copy_file_from_container(
        self,
        container_file_path: Path,
        destination_path: Path,
        destination_file_name: str,
        enable_container_logs: Optional[bool] = None,
    ) -> None:
        container_manager.copy_file_from_container(
            container=self.__container,
            container_file_path=container_file_path,
            destination_path=destination_path,
            destination_file_name=destination_file_name,
            enable_container_logs=enable_container_logs,
        )

    def copy_file_to_container(
        self,
        host_file_path: Path,
        destination_container_path: Path,
        enable_container_logs: Optional[bool] = None,
    ) -> None:
        container_manager.copy_file_to_container(
            container=self.__container,
            host_file_path=host_file_path,
            destination_container_path=destination_container_path,
            enable_container_logs=enable_container_logs,
        )
