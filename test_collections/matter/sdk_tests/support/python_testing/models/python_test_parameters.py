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
finds those reads statically, in the test class and in the classes it inherits from.
Base classes are looked up in the same file, and in the folders the SDK runner imports
from, in its order (`custom/` before `sdk/`), so a side-loaded helper that shadows an SDK
one is the one scanned.

Tests that declare their parameters with the SDK's `@pixit(name, type, description, ...)`
decorator are read from the declaration, which also gives a description and whether the
parameter is required. Those tests read their values with `self.pixit("name")`, which is
not a read of `user_params`, so without this they would show no parameters.

It cannot see keys that are built dynamically, or reads that happen in code outside
those classes, so the result is a list of known parameters, not a complete contract.
"""

import ast
import math
from collections import Counter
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

# Python types that a @pixit declaration can name, as the type names of the API
_PIXIT_TYPES = {"str": "string", "int": "int", "bool": "bool", "float": "float"}

_ModuleCache = dict[Path, Optional[ast.Module]]
_FunctionNode = (ast.FunctionDef, ast.AsyncFunctionDef)


def scan_test_parameters(script_file: Path, class_name: str) -> list[dict[str, Any]]:
    """List the user parameters read by a test class.

    Args:
        script_file: Path of the test script (the .py file).
        class_name: Name of the test class in that script.

    Returns:
        list[dict]: One entry per parameter, sorted by name, each with a name, a
        default (None when none is given or it is not a finite literal) and a type
        (None when it cannot be inferred from the default). Empty when the script or
        class cannot be found or parsed.
    """
    return scan_test_parameters_cached(script_file, class_name, {})


def scan_test_parameters_cached(
    script_file: Path, class_name: str, module_cache: _ModuleCache
) -> list[dict[str, Any]]:
    """Same as scan_test_parameters, sharing parsed modules through module_cache."""
    parameters: dict[str, Any] = {}
    declared: dict[str, dict[str, Any]] = {}
    search_folders = _search_folders(script_file)
    classes = _class_with_bases(
        script_file, class_name, module_cache, set(), search_folders
    )
    for class_def, module in classes:
        constants = _module_constants(module)
        for name, default in _user_param_reads(class_def, constants):
            if name.startswith(IGNORED_PARAMETER_PREFIXES):
                continue
            # Keep the first default that is not None, since a later read may omit it
            if name not in parameters or parameters[name] is None:
                parameters[name] = default
        for declaration in _pixit_declarations(class_def, constants):
            if not declaration["name"].startswith(IGNORED_PARAMETER_PREFIXES):
                # The class comes before its bases, so the first declaration wins
                declared.setdefault(declaration["name"], declaration)

    result = []
    for name in sorted(set(parameters) | set(declared)):
        if name in declared:
            result.append(declared[name])
        else:
            default = parameters[name]
            result.append(
                {
                    "name": name,
                    "default": default,
                    "type": infer_parameter_type(default),
                }
            )
    return result


def _search_folders(script_file: Path) -> list[Path]:
    """The folders a flat or package import in a test is looked up in.

    The SDK runner puts `custom/` before `sdk/` on its import path, so a helper in
    custom/ shadows an SDK helper of the same name. The folder of the script comes
    last, for scripts that are not under a custom/ or sdk/ folder.
    """
    scripts_root = script_file.parent.parent
    return [scripts_root / "custom", scripts_root / "sdk", script_file.parent]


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
    search_folders: list[Path],
) -> list[tuple[ast.ClassDef, ast.Module]]:
    """The class and its ancestors that can be found, each with the module it is in."""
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
            classes += _class_with_bases(
                path, base.id, module_cache, visited, search_folders
            )
            continue
        imported = _imported_class(module, base.id, path.parent, search_folders)
        if imported is not None:
            imported_path, imported_name = imported
            classes += _class_with_bases(
                imported_path, imported_name, module_cache, visited, search_folders
            )
    return classes


def _imported_class(
    module: ast.Module,
    local_name: str,
    importing_folder: Path,
    search_folders: list[Path],
) -> Optional[tuple[Path, str]]:
    """The file and the original class name behind a name bound by `from x import Name
    [as Alias]`, when the module is a .py file we can find.

    A relative import is looked up from the folder of the importing file. Any other
    import is looked up in the folders the runner imports from, in order, where a dotted
    name is a path below the folder.
    """
    for node in module.body:
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        for alias in node.names:
            if (alias.asname or alias.name) != local_name:
                continue
            relative_path = Path(*node.module.split(".")).with_suffix(".py")
            if node.level > 0:
                base = importing_folder
                for _ in range(node.level - 1):
                    base = base.parent
                folders = [base]
            else:
                folders = search_folders
            for folder in folders:
                if (folder / relative_path).is_file():
                    return folder / relative_path, alias.name
    return None


def _module_constants(module: ast.Module) -> dict[str, Any]:
    """Module-level `NAME = <literal>` constants, used to resolve defaults.

    A name that is assigned more than once is left out, since its value at the time of
    a read is not known.
    """
    assignments: Counter[str] = Counter()
    literals: dict[str, Any] = {}
    for node in module.body:
        if isinstance(node, (*_FunctionNode, ast.ClassDef)):
            assignments[node.name] += 1  # a def or class binds its name, not its locals
        else:
            for name in _assigned_names(node):
                assignments[name] += 1
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            value = _literal_default(node.value, {})
            if value is not None:
                literals[node.targets[0].id] = value
    return {name: value for name, value in literals.items() if assignments[name] == 1}


def _assigned_names(node: ast.AST) -> list[str]:
    """Names bound by this node and the nodes inside it."""
    return [
        child.id
        for child in ast.walk(node)
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store)
    ]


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


def _function_aliases(function: ast.AST) -> set[str]:
    """Local names that always hold the parameters in this function, e.g.
    `params = getattr(self, "user_params", {})`. A name that is also bound to anything
    else in the function is not an alias.
    """
    bindings = Counter(_assigned_names(function))
    alias_assignments: Counter[str] = Counter()
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and _is_user_params_expression(node.value)
        ):
            alias_assignments[node.targets[0].id] += 1
    return {
        name for name, count in alias_assignments.items() if bindings[name] == count
    }


def _function_local_names(function: ast.AST) -> set[str]:
    """Names bound inside a function: its arguments and everything it assigns."""
    names = set(_assigned_names(function))
    if isinstance(function, _FunctionNode):
        arguments = function.args
        every_argument = arguments.posonlyargs + arguments.args + arguments.kwonlyargs
        names |= {argument.arg for argument in every_argument}
        names |= {a.arg for a in (arguments.vararg, arguments.kwarg) if a}
    return names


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
    if value is None or isinstance(value, (bool, int, str)):
        return True
    if isinstance(value, float):
        # The JSON response rejects nan and inf, which would fail the whole response
        return math.isfinite(value)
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
    """Find the reads of the parameters in the methods of a class, as (name, default)
    pairs: `user_params.get("K"[, default])`, `user_params["K"]` and `"K" in user_params`.
    Also for global_test_params, and for a local alias of either, which only counts in the
    method that defines it.
    """
    reads: list[tuple[str, Any]] = []
    for function in ast.walk(class_def):
        if isinstance(function, _FunctionNode):
            reads += _function_reads(function, constants)
    return reads


def _function_reads(
    function: ast.AST, constants: dict[str, Any]
) -> list[tuple[str, Any]]:
    aliases = _function_aliases(function)
    # A constant is not resolved where the function binds the same name itself
    local_names = _function_local_names(function)
    visible_constants = {k: v for k, v in constants.items() if k not in local_names}

    def is_params(node: ast.expr) -> bool:
        return _is_user_params_expression(node) or (
            isinstance(node, ast.Name) and node.id in aliases
        )

    reads: list[tuple[str, Any]] = []
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "pixit"
            and node.args
        ):
            # self.pixit("name"): how a test reads a parameter it declared with @pixit
            name = _resolved_string(node.args[0], visible_constants)
            if name is not None:
                reads.append((name, None))
        elif (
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
                    _literal_default(default_node, visible_constants)
                    if default_node
                    else None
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
            # In a chain such as `a == b in params`, each operator compares the operand
            # before it with the one after it
            left = node.left
            for operator, comparator in zip(node.ops, node.comparators):
                if isinstance(operator, (ast.In, ast.NotIn)) and is_params(comparator):
                    name = _string_constant(left)
                    if name is not None:
                        reads.append((name, None))
                left = comparator
    return reads


def _resolved_string(
    node: Optional[ast.expr], constants: dict[str, Any]
) -> Optional[str]:
    """A string given as a literal or as a module constant."""
    if isinstance(node, ast.Name):
        value = constants.get(node.id)
        return value if isinstance(value, str) else None
    return _string_constant(node)


def _is_pixit_call(node: ast.expr) -> bool:
    """True for the call `pixit(...)` or `module.pixit(...)`."""
    return isinstance(node, ast.Call) and (
        (isinstance(node.func, ast.Name) and node.func.id == "pixit")
        or (isinstance(node.func, ast.Attribute) and node.func.attr == "pixit")
    )


def _pixit_arguments(call: ast.Call) -> dict[str, ast.expr]:
    """The arguments of a @pixit call by name: pixit(name, value_type, description,
    required=True, default=<none>, sensitive=False).
    """
    names = ["name", "value_type", "description", "required", "default", "sensitive"]
    arguments = dict(zip(names, call.args))
    arguments.update({kw.arg: kw.value for kw in call.keywords if kw.arg})
    return arguments


def _pixit_declarations(
    class_def: ast.ClassDef, constants: dict[str, Any]
) -> list[dict[str, Any]]:
    """The parameters declared with `@pixit(...)` on the methods of a class.

    Each has a name, a default (None when required, when it has none or is not a finite
    literal, or when the parameter is sensitive), a type, a description and whether it is
    required. A declaration whose name is not a string literal or a module constant is
    skipped.
    """
    declarations: list[dict[str, Any]] = []
    for function in class_def.body:
        if not isinstance(function, _FunctionNode):
            continue
        for decorator in function.decorator_list:
            if not _is_pixit_call(decorator):
                continue
            arguments = _pixit_arguments(decorator)
            name = _resolved_string(arguments.get("name"), constants)
            if name is None:
                continue
            required = (
                _literal_default(arguments["required"], constants)
                if "required" in arguments
                else True
            )
            required = required is not False  # only an explicit False makes it optional
            value_type = arguments.get("value_type")
            type_name = (
                _PIXIT_TYPES.get(value_type.id)
                if isinstance(value_type, ast.Name)
                else None
            )
            sensitive = (
                _literal_default(arguments["sensitive"], constants) is True
                if "sensitive" in arguments
                else False
            )
            default = None
            if not required and not sensitive and "default" in arguments:
                default = _literal_default(arguments["default"], constants)
            declarations.append(
                {
                    "name": name,
                    "default": default,
                    "type": type_name,
                    "description": _resolved_string(
                        arguments.get("description"), constants
                    ),
                    "required": required,
                }
            )
    return declarations
