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
"""Best-effort discovery of the parameters a Python (SDK) test reads.

The SDK tests read their parameters at run time, with calls such as
`self.user_params.get("PIXIT.FOO", False)`, and declare them nowhere. This module
finds those reads statically, in the test class and in the classes it inherits from
when they are in the same file or in a sibling module of the same folder.

It cannot see keys that are built dynamically, or reads that happen in code outside
those classes, so the result is a list of known parameters, not a complete contract.
"""

import ast
from pathlib import Path
from typing import Any, Optional

from app.test_engine.models.test_case import infer_parameter_type

# The SDK exposes the runner arguments under both names (self.user_params and
# self.matter_test_config.global_test_params).
USER_PARAMS_NAMES = ("user_params", "global_test_params")

# Parameters with these prefixes are switches of the SDK's own CI (e.g.
# "ci_only_linux_skip_ota_cluster_disallowed_for_certification"), not something to set in
# a certification run, so they are not listed.
IGNORED_PARAMETER_PREFIXES = ("ci_only_",)

_ModuleCache = dict[Path, Optional[ast.Module]]


def scan_test_parameters(script_file: Path, class_name: str) -> list[dict[str, Any]]:
    """List the user parameters read by a test class.

    Args:
        script_file: Path of the test script (the .py file).
        class_name: Name of the test class in that script.

    Returns:
        list[dict]: One entry per parameter, sorted by name, each with a name, a
        default (None when none is given or it is not a literal) and a type (None
        when it cannot be inferred from the default). Empty when the script or
        class cannot be found or parsed.
    """
    return scan_test_parameters_cached(script_file, class_name, {})


def scan_test_parameters_cached(
    script_file: Path, class_name: str, module_cache: _ModuleCache
) -> list[dict[str, Any]]:
    """Same as scan_test_parameters, sharing parsed modules through module_cache."""
    parameters: dict[str, Any] = {}
    classes = _class_with_bases(
        script_file, class_name, module_cache, set(), script_file.parent
    )
    for class_def, module in classes:
        constants = _module_constants(module)
        for name, default in _user_param_reads(class_def, constants):
            if name.startswith(IGNORED_PARAMETER_PREFIXES):
                continue
            # Keep the first default that is not None, since a later read may omit it
            if name not in parameters or parameters[name] is None:
                parameters[name] = default

    return [
        {"name": name, "default": default, "type": infer_parameter_type(default)}
        for name, default in sorted(parameters.items())
    ]


def _parse_module(path: Path, module_cache: _ModuleCache) -> Optional[ast.Module]:
    if path not in module_cache:
        try:
            module_cache[path] = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
            module_cache[path] = None
    return module_cache[path]


def _class_with_bases(
    path: Path,
    class_name: str,
    module_cache: _ModuleCache,
    visited: set[tuple[Path, str]],
    root: Path,
) -> list[tuple[ast.ClassDef, ast.Module]]:
    """The class and its ancestors that can be found, each with the module it is in.

    Imports are looked up next to the importing file and in root, the folder of the
    test script, which is where the SDK runs the scripts from (so a base class from
    `from support_modules.helpers import Base` is found in root/support_modules).
    """
    key = (path, class_name)
    module = _parse_module(path, module_cache)
    if module is None or key in visited:
        return []
    visited.add(key)

    class_def = next(
        (
            node
            for node in module.body
            if isinstance(node, ast.ClassDef) and node.name == class_name
        ),
        None,
    )
    if class_def is None:
        return []

    classes = [(class_def, module)]
    for base in class_def.bases:
        if not isinstance(base, ast.Name):
            continue
        if any(
            isinstance(node, ast.ClassDef) and node.name == base.id
            for node in module.body
        ):
            classes += _class_with_bases(path, base.id, module_cache, visited, root)
            continue
        imported = _imported_module_path(module, base.id, [path.parent, root])
        if imported is not None:
            classes += _class_with_bases(imported, base.id, module_cache, visited, root)
    return classes


def _imported_module_path(
    module: ast.Module, name: str, folders: list[Path]
) -> Optional[Path]:
    """Path of the module a name is imported from with `from x[.y] import name`, when
    it is a .py file in one of the folders (a dotted name is a path below the folder).
    """
    for node in module.body:
        if (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module
            and any(alias.asname is None and alias.name == name for alias in node.names)
        ):
            for folder in folders:
                candidate = folder.joinpath(*node.module.split(".")).with_suffix(".py")
                if candidate.is_file():
                    return candidate
    return None


def _module_constants(module: ast.Module) -> dict[str, Any]:
    """Module-level `NAME = <literal>` assignments, used to resolve defaults."""
    constants: dict[str, Any] = {}
    for node in module.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            value = _literal_default(node.value, {})
            if value is not None:
                constants[node.targets[0].id] = value
    return constants


def _names_user_params(node: ast.expr) -> bool:
    """True for `<anything>.user_params` and a bare `user_params` name, and the same
    for global_test_params.
    """
    return (isinstance(node, ast.Attribute) and node.attr in USER_PARAMS_NAMES) or (
        isinstance(node, ast.Name) and node.id in USER_PARAMS_NAMES
    )


def _is_user_params_expression(node: ast.expr) -> bool:
    """True for an expression that evaluates to the parameters: the attribute itself,
    `getattr(self, "user_params", {})`, or either of them followed by `or {}`.
    """
    if _names_user_params(node):
        return True
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 2
    ):
        return _string_constant(node.args[1]) in USER_PARAMS_NAMES
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return any(_is_user_params_expression(value) for value in node.values)
    return False


def _user_params_aliases(class_def: ast.ClassDef) -> set[str]:
    """Local names bound to the parameters, e.g. `params = getattr(self, "user_params", {})`."""
    aliases: set[str] = set()
    for node in ast.walk(class_def):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and _is_user_params_expression(node.value)
        ):
            aliases.add(node.targets[0].id)
    return aliases


def _string_constant(node: Optional[ast.expr]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _literal_default(node: ast.expr, constants: dict[str, Any]) -> Any:
    """The default as a JSON-friendly literal, or None when it is not one. A name is
    looked up in the constants of the module.
    """
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    return value if _is_json_friendly(value) else None


def _is_json_friendly(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, list):
        return all(_is_json_friendly(item) for item in value)
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _is_json_friendly(item)
            for key, item in value.items()
        )
    return False


def _user_param_reads(
    class_def: ast.ClassDef, constants: dict[str, Any]
) -> list[tuple[str, Any]]:
    """Find `user_params.get("K"[, default])`, `user_params["K"]` and
    `"K" in user_params`, as (name, default) pairs. Also for global_test_params, and
    for a local alias of either (`params = getattr(self, "user_params", {})`).
    """
    aliases = _user_params_aliases(class_def)

    def is_params(node: ast.expr) -> bool:
        return _is_user_params_expression(node) or (
            isinstance(node, ast.Name) and node.id in aliases
        )

    reads: list[tuple[str, Any]] = []
    for node in ast.walk(class_def):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and is_params(node.func.value)
            and node.args
        ):
            name = _string_constant(node.args[0])
            if name is not None:
                default_node = node.args[1] if len(node.args) > 1 else None
                if default_node is None:
                    default_node = next(
                        (kw.value for kw in node.keywords if kw.arg == "default"),
                        None,
                    )
                default = (
                    _literal_default(default_node, constants) if default_node else None
                )
                reads.append((name, default))
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Load)
            and is_params(node.value)
        ):
            name = _string_constant(node.slice)
            if name is not None:
                reads.append((name, None))
        elif isinstance(node, ast.Compare):
            for operator, comparator in zip(node.ops, node.comparators):
                if isinstance(operator, (ast.In, ast.NotIn)) and is_params(comparator):
                    name = _string_constant(node.left)
                    if name is not None:
                        reads.append((name, None))
    return reads
