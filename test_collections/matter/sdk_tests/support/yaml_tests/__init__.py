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
from typing import Optional

from app.test_engine.models.test_declarations import TestCollectionDeclaration

from .sdk_yaml_tests import (
    custom_yaml_test_collection,
    declared_parameter_names,
    sdk_yaml_test_collection,
)

# Test engine will auto load TestCollectionDeclarations declared inside the package
# initializer
sdk_collection: TestCollectionDeclaration = sdk_yaml_test_collection()

custom_collection: Optional[TestCollectionDeclaration] = custom_yaml_test_collection()


def set_custom_collection(collection: Optional[TestCollectionDeclaration]) -> None:
    """Publish the custom YAML collection where test collection discovery looks.

    Discovery reads module-level declarations, so both this module and the
    test_collections.matter module (which imported the object at start-up) are
    updated. None removes the collection.
    """
    global custom_collection
    custom_collection = collection

    matter_module = sys.modules.get("test_collections.matter")
    if matter_module is not None:
        setattr(matter_module, "custom_collection", collection)


def refresh_custom_yaml_collection() -> Optional[TestCollectionDeclaration]:
    """Re-read the custom YAML folder and publish the result.

    Returns the collection that was published before, so a caller can restore it
    with set_custom_collection() if a later step fails.
    """
    previous = custom_collection
    set_custom_collection(custom_yaml_test_collection())
    return previous


# Test parameter names that YAML tests accept, as declared in their config section.
YAML_PARAMETER_NAMES: frozenset[str] = declared_parameter_names(
    [sdk_collection, custom_collection]
)
