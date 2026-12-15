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

import asyncio
import logging
import sys
from typing import Optional

from app.schemas.test_collections import ScriptError
from app.test_engine.models.test_declarations import TestCollectionDeclaration
from test_collections.matter.sdk_tests.support.sdk_container import SDKContainer

from .list_python_tests_classes import (
    CUSTOM_PYTHON_SCRIPTS_FOLDER,
    CUSTOM_PYTHON_TESTS_PARSED_FILE,
    PYTHON_SCRIPTS_FOLDER,
    PYTHON_TESTS_PARSED_FILE,
    get_command_list,
    process_test_commands_with_container,
)
from .models.utils import read_runner_help, read_runner_options
from .runner_options import (
    clear_runner_help,
    clear_runner_options,
    save_runner_help,
    save_runner_options,
)
from .sdk_python_tests import (
    _create_custom_python_test_collection,
    sdk_mandatory_python_test_collection,
    sdk_python_test_collection,
)

logger = logging.getLogger(__name__)


def _has_custom_tests() -> bool:
    """Check if custom test folder contains any test files.

    Returns:
        True if custom folder has test files matching the pattern, False otherwise
    """
    if not CUSTOM_PYTHON_SCRIPTS_FOLDER.path.exists():
        return False

    # Check if any files match the TC* pattern in the custom folder
    return any(CUSTOM_PYTHON_SCRIPTS_FOLDER.path.glob("TC*.py"))


def _update_module_collections(
    sdk_collection: TestCollectionDeclaration,
    mandatory_collection: TestCollectionDeclaration,
    custom_collection: TestCollectionDeclaration | None,
) -> None:
    """
    Update module references for Python test collections.

    This handles the critical step of updating both the python_testing module
    and the matter module that imports these collections.
    """
    # Update python_testing module
    init_module = sys.modules[__name__.rsplit(".", 1)[0]]
    collections = {
        "sdk_python_collection": sdk_collection,
        "sdk_mandatory_python_collection": mandatory_collection,
        "custom_python_collection": custom_collection,
    }

    for name, collection in collections.items():
        setattr(init_module, name, collection)
        init_module.__dict__[name] = collection

    # Update matter module's imported references
    matter_module = sys.modules.get("test_collections.matter")
    if matter_module:
        logger.debug(
            "Updating matter module references after Python test initialization"
        )
        for name, collection in collections.items():
            setattr(matter_module, name, collection)
            matter_module.__dict__[name] = collection


async def _refresh_runner_options(sdk_container: SDKContainer) -> None:
    """Cache the options the SDK test runner accepts, to validate test parameters.

    Never fails the test file generation: if the options cannot be read or the cache
    cannot be written, the old cache is dropped so no stale list from a previous SDK
    version is used, and validation falls back to the check done when the suite
    starts.
    """
    try:
        options = await asyncio.to_thread(read_runner_options, sdk_container)
    except Exception as e:
        logger.warning(f"Failed to read the SDK test runner options: {e}")
        options = None

    try:
        if options:
            save_runner_options(options)
            logger.info(f"Cached {len(options)} SDK test runner options")
        else:
            clear_runner_options()
    except OSError as e:
        logger.warning(f"Could not update the SDK test runner options cache: {e}")
        # Make sure an older list is not used for the new SDK (never raises).
        clear_runner_options()


async def _refresh_runner_help(sdk_container: SDKContainer) -> None:
    """Cache the runner's --help text, so its option descriptions can be shown.

    Best effort and informational only: never fails the test file generation, and a
    stale text from a previous SDK version is dropped if the new one cannot be read.
    """
    try:
        help_text = await asyncio.to_thread(read_runner_help, sdk_container)
        if help_text:
            save_runner_help(help_text)
        else:
            clear_runner_help()
    except Exception as e:
        logger.warning(f"Could not update the SDK test runner help cache: {e}")
        clear_runner_help()


async def _generate_all_test_files(
    script_errors: Optional[list[ScriptError]] = None,
) -> None:
    """Generate standard and custom test JSON files in a single container session.

    Scripts that fail to parse are appended to script_errors, if given."""
    logger.info("Starting test file generation with shared container session")

    try:
        # Create and start a single SDK container for both test generations
        sdk_container = SDKContainer()
        await sdk_container.start()

        await _refresh_runner_options(sdk_container)
        await _refresh_runner_help(sdk_container)

        # Generate standard SDK tests
        logger.info("Generating standard SDK tests...")
        standard_commands = get_command_list(
            test_folder=PYTHON_SCRIPTS_FOLDER, script_errors=script_errors
        )
        await process_test_commands_with_container(
            sdk_container=sdk_container,
            commands=standard_commands,
            json_output_file=PYTHON_TESTS_PARSED_FILE,
            grouped_commands=True,
            script_errors=script_errors,
        )
        logger.info("Standard SDK tests generated successfully")

        # Generate custom tests if custom folder has test files
        if _has_custom_tests():
            logger.info("Generating custom tests...")
            custom_commands = get_command_list(
                test_folder=CUSTOM_PYTHON_SCRIPTS_FOLDER, script_errors=script_errors
            )
            await process_test_commands_with_container(
                sdk_container=sdk_container,
                commands=custom_commands,
                json_output_file=CUSTOM_PYTHON_TESTS_PARSED_FILE,
                grouped_commands=True,
                script_errors=script_errors,
            )
            logger.info("Custom tests generated successfully")
        else:
            logger.info("No custom tests found, skipping custom test generation")
            # Clean custom test JSON file by writing empty structure
            CUSTOM_PYTHON_TESTS_PARSED_FILE.write_text('{"tests": []}')
            logger.info(f"Cleaned custom test file: {CUSTOM_PYTHON_TESTS_PARSED_FILE}")

    except Exception as e:
        logger.error(f"Failed to generate test files: {e}")
        raise
    finally:
        # Destroy the container in finally block to ensure cleanup
        sdk_container.destroy()
        logger.info("SDK container destroyed after test file generation")


def _create_collections() -> tuple[
    TestCollectionDeclaration,
    TestCollectionDeclaration,
    TestCollectionDeclaration | None,
]:
    """Create and return all Python test collection declarations."""
    return (
        sdk_python_test_collection(),
        sdk_mandatory_python_test_collection(),
        _create_custom_python_test_collection(),
    )


def initialize_python_tests_sync() -> tuple[
    TestCollectionDeclaration,
    TestCollectionDeclaration,
    TestCollectionDeclaration | None,
]:
    """
    Synchronous version for test environments.

    Uses asyncio.run() which is safe in test environments without a running event loop.

    Returns:
        Tuple of (sdk_collection, mandatory_collection, custom_collection)
    """
    logger.info("Initializing Python test collections (sync)")

    try:
        # Generate test files and create collections
        asyncio.run(_generate_all_test_files())
        sdk_collection, mandatory_collection, custom_collection = _create_collections()

        # Update module references
        _update_module_collections(
            sdk_collection, mandatory_collection, custom_collection
        )

        logger.info("Python test collections initialized successfully (sync)")
        return sdk_collection, mandatory_collection, custom_collection

    except Exception as e:
        logger.error(f"Failed to initialize Python test collections (sync): {e}")
        raise


async def initialize_python_tests(
    script_errors: Optional[list[ScriptError]] = None,
) -> tuple[
    TestCollectionDeclaration,
    TestCollectionDeclaration,
    TestCollectionDeclaration | None,
]:
    """
    Async version for application startup.

    Generates test JSON files using a single container session and creates
    test collection declarations for use in the application.

    Args:
        script_errors: Optional list that scripts that failed to parse are
            appended to, so callers (e.g. rescan) can report them.

    Returns:
        Tuple of (sdk_collection, mandatory_collection, custom_collection)
    """
    logger.info("Initializing Python test collections (async)")

    try:
        # Generate test files and create collections
        await _generate_all_test_files(script_errors)
        sdk_collection, mandatory_collection, custom_collection = _create_collections()

        # Update module references
        _update_module_collections(
            sdk_collection, mandatory_collection, custom_collection
        )

        logger.info("Python test collections initialized successfully (async)")
        return sdk_collection, mandatory_collection, custom_collection

    except Exception as e:
        logger.error(f"Failed to initialize Python test collections (async): {e}")
        raise
