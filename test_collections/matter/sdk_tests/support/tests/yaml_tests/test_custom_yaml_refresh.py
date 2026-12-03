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
import sys
from types import ModuleType
from unittest import mock

from ... import yaml_tests as YAML_MODULE
from ...yaml_tests import refresh_custom_yaml_collection, set_custom_collection


def test_refresh_publishes_new_collection_and_returns_previous() -> None:
    previous = YAML_MODULE.custom_collection
    new_collection = mock.MagicMock()
    matter_module = ModuleType("test_collections.matter")

    try:
        with mock.patch.dict(
            sys.modules, {"test_collections.matter": matter_module}
        ), mock.patch.object(
            YAML_MODULE, "custom_yaml_test_collection", return_value=new_collection
        ):
            returned = refresh_custom_yaml_collection()

            assert returned is previous
            assert YAML_MODULE.custom_collection is new_collection
            assert matter_module.custom_collection is new_collection  # type: ignore
    finally:
        set_custom_collection(previous)


def test_refresh_clears_collection_when_no_custom_yaml_left() -> None:
    previous = YAML_MODULE.custom_collection
    matter_module = ModuleType("test_collections.matter")
    matter_module.custom_collection = mock.MagicMock()  # type: ignore

    try:
        with mock.patch.dict(
            sys.modules, {"test_collections.matter": matter_module}
        ), mock.patch.object(
            YAML_MODULE, "custom_yaml_test_collection", return_value=None
        ):
            refresh_custom_yaml_collection()

            assert YAML_MODULE.custom_collection is None
            assert matter_module.custom_collection is None  # type: ignore
    finally:
        set_custom_collection(previous)
