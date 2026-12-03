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
from typing import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.schemas.test_collections import ScriptError
from app.test_engine.models.test_declarations import (
    TestCaseDeclaration,
    TestCollectionDeclaration,
    TestSuiteDeclaration,
)
from app.test_engine.test_script_manager import (
    TestCaseNotFound,
    TestCollectionNotFound,
    TestSuiteNotFound,
    test_script_manager,
)


@pytest.fixture
def restore_test_collections() -> Generator:
    """Save and restore test_script_manager.test_collections around a test.

    test_script_manager is a singleton shared across the test session, so
    tests that call rescan() must not leak mutated state to other tests.
    """
    saved_collections = test_script_manager.test_collections
    yield
    test_script_manager.test_collections = saved_collections


@pytest.mark.asyncio
async def test_validate_test_selection_OK() -> None:
    selected_tests = {
        "tool_unit_tests": {
            "TestSuiteExpected": {"TCTRExpectedPass": 1},
            "TestSuiteAsync": {"TCTRInstantPass": 1, "TCTRNeverEnding": 3},
        },
        "sample_tests": {"SampleTestSuite1": {"TCSS1001": 1}},
    }

    test_script_manager.validate_test_selection(selected_tests)


@pytest.mark.asyncio
async def test_validate_test_selection_invalid_test_collection() -> None:
    selected_tests = {
        "tool_unit_tests": {
            "TestSuiteExpected": {"TCTRExpectedPass": 1},
            "TestSuiteAsync": {"TCTRInstantPass": 1, "TCTRNeverEnding": 3},
        },
        # Following test collection does not exist
        "invalid_name": {
            "TestSuiteExpected": {"TCTRExpectedPass": 1},
        },
    }
    with pytest.raises(TestCollectionNotFound):
        test_script_manager.validate_test_selection(selected_tests)


@pytest.mark.asyncio
async def test_validate_test_selection_invalid_test_suite() -> None:
    # Test non existing test
    selected_tests = {
        "tool_unit_tests": {
            "TestSuiteExpected": {"TCTRExpectedPass": 1},
            # Following test suite does not exist
            "invalid_test_suite": {"TCTRExpectedPass": 1},
        }
    }
    with pytest.raises(TestSuiteNotFound):
        test_script_manager.validate_test_selection(selected_tests)

    # Test existing test suite from other collection
    selected_tests = {
        "tool_unit_tests": {
            "TestSuiteExpected": {"TCTRExpectedPass": 1},
            "TestSuiteAsync": {"TCTRInstantPass": 1, "TCTRNeverEnding": 3},
        },
        "sample_tests": {
            # Following test suite is not in this collection
            "TestSuiteExpected": {"TCTRExpectedPass": 1},
        },
    }
    with pytest.raises(TestSuiteNotFound):
        test_script_manager.validate_test_selection(selected_tests)


@pytest.mark.asyncio
async def test_validate_test_selection_invalid_test_case() -> None:
    # Test non existing test
    selected_tests = {
        "tool_unit_tests": {
            "TestSuiteExpected": {
                "TCTRExpectedPass": 1,
                # Following test case does not exist
                "invalid_test_case": 1,
            },
        }
    }
    with pytest.raises(TestCaseNotFound):
        test_script_manager.validate_test_selection(selected_tests)

    # Test existing test case from other test suite
    selected_tests = {
        "tool_unit_tests": {
            "TestSuiteAsync": {
                "TCTRInstantPass": 1,
                "TCTRNeverEnding": 3,
                # Following test case is not in this collection
                "TCTRExpectedPass": 1,
            },
        }
    }
    with pytest.raises(TestCaseNotFound):
        test_script_manager.validate_test_selection(selected_tests)


@pytest.mark.asyncio
async def test_rescan_refreshes_test_collections(
    restore_test_collections: None,
) -> None:
    expected_collections = {"tool_unit_tests": MagicMock()}

    with patch(
        "test_collections.matter.sdk_tests.support.python_testing."
        "initialize_python_tests",
        new_callable=AsyncMock,
    ) as mock_init, patch.object(
        test_script_manager,
        "_discover_test_collections",
        return_value=expected_collections,
    ):
        await test_script_manager.rescan()

    mock_init.assert_awaited_once()
    assert test_script_manager.test_collections == expected_collections
    assert test_script_manager._python_tests_initialized is True


@pytest.mark.asyncio
async def test_rescan_reports_changes_and_script_errors(
    restore_test_collections: None,
) -> None:
    def make_collection(case_ids: list[str]) -> TestCollectionDeclaration:
        collection = TestCollectionDeclaration(path="", name="custom")
        suite = TestSuiteDeclaration(MagicMock())
        suite.class_ref.public_id.return_value = "suite"
        for case_id in case_ids:
            case_ref = MagicMock()
            case_ref.metadata = {"public_id": case_id, "description": "d"}
            case_ref.public_id.return_value = case_id
            case_ref.pics.return_value = set()
            case_ref.python_test = None
            suite.add_test_case(TestCaseDeclaration(case_ref))
        collection.add_test_suite(suite)
        return collection

    before = {"custom": make_collection(["TC-OLD-1.1-custom", "TC-KEEP-1.1"])}
    after = {"custom": make_collection(["TC-KEEP-1.1", "TC-NEW-1.1-custom"])}

    async def fake_initialize(script_errors: list[ScriptError]) -> None:
        script_errors.append(ScriptError(script="TC_BAD_1_1.py", reason="boom"))

    with (
        patch.object(test_script_manager, "test_collections", before),
        patch(
            "test_collections.matter.sdk_tests.support.python_testing."
            "initialize_python_tests",
            side_effect=fake_initialize,
        ),
        patch.object(
            test_script_manager, "_discover_test_collections", return_value=after
        ),
        patch.object(
            test_script_manager,
            "_custom_files_snapshot",
            {"TC_SUTestBase.py": "1", "TC_ACE_1_3.py": "1", "Gone.py": "1"},
        ),
        patch(
            "app.test_engine.test_script_manager._snapshot_custom_files",
            return_value={"TC_SUTestBase.py": "2", "TC_ACE_1_3.py": "1", "New.py": "1"},
        ),
        patch(
            "test_collections.matter.sdk_tests.support.python_testing."
            "list_python_tests_classes.sdk_modules_replaced_by_name",
            return_value={"TC_SUTestBase.py"},
        ),
    ):
        changes = await test_script_manager.rescan()

    assert [(c.name, c.replaces_sdk) for c in changes.custom_files.modified] == [
        ("TC_SUTestBase.py", True)
    ]
    assert [c.name for c in changes.custom_files.added] == ["New.py"]
    assert [c.name for c in changes.custom_files.removed] == ["Gone.py"]
    assert [c.test_case for c in changes.added] == ["TC-NEW-1.1-custom"]
    assert [c.test_case for c in changes.removed] == ["TC-OLD-1.1-custom"]
    assert changes.modified == []
    assert changes.errors == [ScriptError(script="TC_BAD_1_1.py", reason="boom")]


@pytest.mark.asyncio
async def test_rescan_reports_no_custom_file_changes_without_a_baseline(
    restore_test_collections: None,
) -> None:
    """Without a snapshot from before the rescan nothing can be said about custom/."""
    with (
        patch(
            "test_collections.matter.sdk_tests.support.python_testing."
            "initialize_python_tests",
        ),
        patch.object(
            test_script_manager, "_discover_test_collections", return_value={}
        ),
        patch.object(test_script_manager, "_custom_files_snapshot", None),
        patch(
            "app.test_engine.test_script_manager._snapshot_custom_files",
            return_value={"New.py": "1"},
        ),
    ):
        changes = await test_script_manager.rescan()

        # The snapshot taken now is the baseline for the next rescan.
        assert test_script_manager._custom_files_snapshot == {"New.py": "1"}

    assert changes.custom_files.added == []
    assert changes.custom_files.modified == []
    assert changes.custom_files.removed == []


@pytest.mark.asyncio
async def test_rescan_reports_no_custom_file_changes_when_folder_unreadable(
    restore_test_collections: None,
) -> None:
    """An unreadable custom/ folder must not fail the rescan."""
    with (
        patch(
            "test_collections.matter.sdk_tests.support.python_testing."
            "initialize_python_tests",
        ),
        patch.object(
            test_script_manager, "_discover_test_collections", return_value={}
        ),
        patch.object(test_script_manager, "_custom_files_snapshot", {"A.py": "1"}),
        patch(
            "test_collections.matter.sdk_tests.support.python_testing."
            "list_python_tests_classes.snapshot_custom_files",
            side_effect=OSError("permission denied"),
        ),
    ):
        changes = await test_script_manager.rescan()

    assert changes.custom_files.removed == []


@pytest.mark.asyncio
async def test_rescan_keeps_previous_collections_on_failure(
    restore_test_collections: None,
) -> None:
    previous_collections = {"tool_unit_tests": MagicMock()}

    with patch.object(
        test_script_manager, "test_collections", previous_collections
    ), patch(
        "test_collections.matter.sdk_tests.support.python_testing."
        "initialize_python_tests",
        new_callable=AsyncMock,
        side_effect=RuntimeError("side-loaded script is invalid"),
    ):
        with pytest.raises(RuntimeError, match="side-loaded script is invalid"):
            await test_script_manager.rescan()

        # Previously loaded test collections must remain available so the
        # backend keeps working without needing a restart.
        assert test_script_manager.test_collections == previous_collections


@pytest.mark.asyncio
async def test_rescan_handles_missing_python_testing_module(
    restore_test_collections: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the python_testing package doesn't expose initialize_python_tests
    (e.g. DRY_RUN mode), rescan() should not raise: non-Python collections
    are still discovered."""
    expected_collections = {"tool_unit_tests": MagicMock()}

    import test_collections.matter.sdk_tests.support.python_testing as python_testing

    monkeypatch.delattr(python_testing, "initialize_python_tests")

    with patch.object(
        test_script_manager,
        "_discover_test_collections",
        return_value=expected_collections,
    ):
        await test_script_manager.rescan()

    assert test_script_manager.test_collections == expected_collections


@pytest.mark.asyncio
async def test_rescan_keeps_previous_collections_on_import_error(
    restore_test_collections: None,
) -> None:
    """An ImportError raised while *running* initialize_python_tests() (e.g.
    a bad import inside a side-loaded script) must be treated as a rescan
    failure, not mistaken for the python_testing-module-not-available case:
    the previous test collections must be restored and the error re-raised.
    """
    previous_collections = {"tool_unit_tests": MagicMock()}

    with patch.object(
        test_script_manager, "test_collections", previous_collections
    ), patch(
        "test_collections.matter.sdk_tests.support.python_testing."
        "initialize_python_tests",
        new_callable=AsyncMock,
        side_effect=ImportError("bad import in side-loaded script"),
    ):
        with pytest.raises(ImportError, match="bad import in side-loaded script"):
            await test_script_manager.rescan()

        assert test_script_manager.test_collections == previous_collections


@pytest.mark.asyncio
async def test_rescan_refreshes_custom_yaml_collection(
    restore_test_collections: None,
) -> None:
    """Side-loaded custom YAML tests are re-read by rescan(), before discovery."""
    calls: list[str] = []

    with patch(
        "test_collections.matter.sdk_tests.support.python_testing."
        "initialize_python_tests",
        new_callable=AsyncMock,
    ), patch(
        "test_collections.matter.sdk_tests.support.yaml_tests."
        "refresh_custom_yaml_collection",
        side_effect=lambda: calls.append("yaml"),
    ) as mock_refresh, patch.object(
        test_script_manager,
        "_discover_test_collections",
        side_effect=lambda: calls.append("discover") or {},
    ):
        await test_script_manager.rescan()

    mock_refresh.assert_called_once()
    assert calls == ["yaml", "discover"]


@pytest.mark.asyncio
async def test_rescan_restores_custom_yaml_collection_on_failure(
    restore_test_collections: None,
) -> None:
    previous_yaml_collection = MagicMock()

    with patch(
        "test_collections.matter.sdk_tests.support.python_testing."
        "initialize_python_tests",
        new_callable=AsyncMock,
        side_effect=RuntimeError("side-loaded script is invalid"),
    ), patch(
        "test_collections.matter.sdk_tests.support.yaml_tests."
        "refresh_custom_yaml_collection",
        return_value=previous_yaml_collection,
    ), patch(
        "test_collections.matter.sdk_tests.support.yaml_tests."
        "set_custom_collection"
    ) as mock_set:
        with pytest.raises(RuntimeError, match="side-loaded script is invalid"):
            await test_script_manager.rescan()

    mock_set.assert_called_once_with(previous_yaml_collection)
