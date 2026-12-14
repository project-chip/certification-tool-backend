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

from typing import Iterator
from unittest import mock

import pytest

_PYTHON_TESTING_MODELS = (
    "test_collections.matter.sdk_tests.support.python_testing.models"
)


@pytest.fixture(autouse=True)
def no_real_test_output_cleanup() -> Iterator[None]:
    """Keep tests from deleting a real sdk_tests/.../test_output.txt.

    commission_device() and PythonTestCase.execute() remove the stale output file
    from the real checkout. Tests that exercise them must not touch it. Tests of
    remove_stale_test_output_file() itself import the real function and redirect
    its path explicitly.
    """
    with mock.patch(
        f"{_PYTHON_TESTING_MODELS}.utils.remove_stale_test_output_file"
    ), mock.patch(f"{_PYTHON_TESTING_MODELS}.test_case.remove_stale_test_output_file"):
        yield
