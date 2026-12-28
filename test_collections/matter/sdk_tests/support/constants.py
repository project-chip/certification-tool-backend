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

USER_ACTIONS = ["UserPrompt", "PromptWithResponse", "VerifyVideoStream"]

# YAML config entries that are not test parameters: nodeId is passed separately by the
# YAML runner and cluster cannot be overridden, so a test_parameters entry with either
# name is ignored.
YAML_NON_OVERRIDABLE_PARAMETERS = frozenset({"nodeId", "cluster"})
