#
# Copyright (c) 2026 Project CHIP Authors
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
# flake8: noqa
# Ignore flake8 check for this file
import json
from pathlib import Path

from ...python_testing.models.python_test_parameters import scan_test_parameters
from ...python_testing.models.python_test_parser import parse_python_script
from ...python_testing.models.test_declarations import PythonCaseDeclaration

SCRIPT = """
from helpers import CommonBase


class LocalBase:
    def read_base(self):
        return self.user_params.get("base_param", 7)


class TC_Params(LocalBase, CommonBase):
    def test_TC_Params_1_1(self):
        self.a = self.user_params.get("PIXIT.FLAG", False)
        self.b = self.user_params.get("PIXIT.COUNT", 3)
        self.c = self.matter_test_config.user_params.get("name", "abc")
        self.d = self.user_params.get("PIXIT.NO_DEFAULT")
        self.e = self.user_params["subscripted"]
        self.f = "membership" in self.user_params
        self.g = self.user_params.get("PIXIT.COMPUTED", compute())
        self.h = self.user_params.get("PIXIT.KW", default=1.5)
        self.i = self.matter_test_config.global_test_params.get("PIXIT.GLOBAL", 1)
        self.user_params["written"] = 1  # a write is not a read
        self.user_params.get(dynamic_key, 1)  # not a constant key


class TC_Other:
    def test_TC_Other_1_1(self):
        self.user_params.get("only_in_other", 1)
"""

HELPER = """
class CommonBase:
    def read_common(self):
        return self.user_params.get("common_param", "x")
"""


def _write(folder: Path) -> Path:
    sdk = folder / "sdk"
    sdk.mkdir()
    (sdk / "helpers.py").write_text(HELPER)
    script = sdk / "TC_Params.py"
    script.write_text(SCRIPT)
    return script


def test_scan_finds_reads_in_class_and_its_bases(tmp_path: Path) -> None:
    script = _write(tmp_path)

    parameters = {p["name"]: p for p in scan_test_parameters(script, "TC_Params")}

    assert parameters["PIXIT.FLAG"] == {
        "name": "PIXIT.FLAG",
        "default": False,
        "type": "bool",
    }
    assert parameters["PIXIT.COUNT"]["default"] == 3
    assert parameters["PIXIT.COUNT"]["type"] == "int"
    assert parameters["name"]["type"] == "string"
    assert parameters["PIXIT.KW"]["type"] == "float"
    # No default, or a default that is not a literal
    assert parameters["PIXIT.NO_DEFAULT"] == {
        "name": "PIXIT.NO_DEFAULT",
        "default": None,
        "type": None,
    }
    assert parameters["PIXIT.COMPUTED"]["default"] is None
    assert "subscripted" in parameters
    assert "membership" in parameters
    # Inherited from a class in the same file and from a sibling module
    assert parameters["base_param"]["default"] == 7
    assert parameters["common_param"]["default"] == "x"


def test_scan_ignores_writes_dynamic_keys_and_other_classes(tmp_path: Path) -> None:
    script = _write(tmp_path)

    names = [p["name"] for p in scan_test_parameters(script, "TC_Params")]

    assert "written" not in names
    assert "only_in_other" not in names
    assert len(names) == len(set(names))
    assert names == sorted(names)
    assert len(names) == 11


def test_scan_missing_file_class_or_syntax_error(tmp_path: Path) -> None:
    script = _write(tmp_path)
    broken = tmp_path / "sdk" / "TC_Broken.py"
    broken.write_text("def (:\n")

    assert scan_test_parameters(tmp_path / "nope.py", "TC_Params") == []
    assert scan_test_parameters(script, "NoSuchClass") == []
    assert scan_test_parameters(broken, "TC_Broken") == []


def test_scan_survives_base_class_cycles(tmp_path: Path) -> None:
    script = tmp_path / "TC_Cycle.py"
    script.write_text(
        "class A(B):\n    def f(self):\n        self.user_params.get('a', 1)\n"
        "class B(A):\n    pass\n"
    )

    assert [p["name"] for p in scan_test_parameters(script, "A")] == ["a"]


def test_parser_attaches_parameters_and_declaration_exposes_them(
    tmp_path: Path,
) -> None:
    _write(tmp_path)
    info = {
        "tests": [
            {
                "function": "test_TC_Params_1_1",
                "desc": "d",
                "pics": [],
                "path": "sdk/TC_Params",
                "class_name": "TC_Params",
                "steps": [{"description": "step"}],
            },
            {
                "function": "test_TC_Missing_1_1",
                "desc": "d",
                "pics": [],
                "path": "sdk/TC_Missing",
                "class_name": "TC_Missing",
                "steps": [{"description": "step"}],
            },
        ]
    }
    info_file = tmp_path / "info.json"
    info_file.write_text(json.dumps(info))

    tests = parse_python_script(info_file, scripts_path=tmp_path)

    assert "PIXIT.FLAG" in [p["name"] for p in tests[0].parameters]
    # A script that cannot be found has no parameters, and is still parsed
    assert tests[1].parameters == []

    declaration = PythonCaseDeclaration(
        test=tests[0], python_test_version="v", mandatory=False
    )
    exposed = declaration.as_dict()["parameters"]
    assert {"name": "PIXIT.FLAG", "default": False, "type": "bool"} in exposed


def test_scan_leaves_out_ci_only_parameters(tmp_path: Path) -> None:
    script = tmp_path / "TC_Ci.py"
    script.write_text(
        "class TC_Ci:\n"
        "    def f(self):\n"
        "        self.user_params.get('ci_only_linux_skip_ota', False)\n"
        "        self.user_params.get('PIXIT.REAL', 1)\n"
    )

    assert [p["name"] for p in scan_test_parameters(script, "TC_Ci")] == ["PIXIT.REAL"]


def test_scan_follows_package_imports_aliases_and_constant_defaults(
    tmp_path: Path,
) -> None:
    """A base class imported from a package folder, a local alias of the parameters
    (`params = getattr(self, "user_params", {}) or {}`), and a default that is a
    module constant, as in the COMPRO tests."""
    package = tmp_path / "sdk" / "support_modules"
    package.mkdir(parents=True)
    (package / "base.py").write_text(
        "DEFAULT_TIMEOUT = 150\n"
        "class Base:\n"
        "    def f(self):\n"
        "        params = getattr(self, 'user_params', {}) or {}\n"
        "        int(params.get('ed_discriminator', 3841))\n"
        "        params.get('ed_app_path')\n"
        "        params.get('timeout', DEFAULT_TIMEOUT)\n"
    )
    script = tmp_path / "sdk" / "TC_Pkg.py"
    script.write_text(
        "from support_modules.base import Base\n"
        "class TC_Pkg(Base):\n"
        "    def g(self):\n"
        "        cfg = self.matter_test_config.global_test_params\n"
        "        cfg.get('direct', True)\n"
        "        getattr(self, 'user_params', {}).get('chained', 'x')\n"
        "        other.get('not_a_parameter', 1)\n"
    )

    parameters = {p["name"]: p for p in scan_test_parameters(script, "TC_Pkg")}

    assert parameters["ed_discriminator"]["default"] == 3841
    assert parameters["ed_discriminator"]["type"] == "int"
    assert parameters["ed_app_path"]["default"] is None
    assert parameters["timeout"]["default"] == 150
    assert parameters["direct"]["type"] == "bool"
    assert parameters["chained"]["default"] == "x"
    assert "not_a_parameter" not in parameters
