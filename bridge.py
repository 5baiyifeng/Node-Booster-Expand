# SPDX-FileCopyrightText: 2026 LaTeX to Expression contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Runtime bridge between *LaTeX to Expression* and Node-Booster.

The reference add-on is never edited on disk.  Instead, while this add-on is
enabled we temporarily extend the two Geometry-Nodes expression classes with a
string ``latex`` input, and restore their original methods on unregister.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
import time
import traceback
from typing import Iterator

import bpy


ADDON_ID = "node_booster_expand"
LATEX_IDNAME = "GeometryNodeNodeBoosterLaTeXExpression"
PARAMETER_IDNAME = "GeometryNodeNodeBoosterParameter"
LATEX_SOCKET = "latex"
PARAMETER_SOCKET = "parameter"
EXPRESSION_SOCKET = "expression"

MATH_IDNAMES = {"GeometryNodeNodeBoosterMathExpression"}
VECTOR_IDNAMES = {"GeometryNodeNodeBoosterVectorExpression"}
TARGET_IDNAMES = MATH_IDNAMES | VECTOR_IDNAMES
DG_FORMULA_IDNAMES = {
    "GeometryNodeDGFormulaVectorField",
    "GeometryNodeDGFormula2DSurface",
    "GeometryNodeDGIntrinsicMetric",
    "GeometryNodeDGCustomChristoffel",
}
BRIDGE_SOCKETS = (LATEX_SOCKET, PARAMETER_SOCKET)
BRIDGE_SOCKET_TYPES = {
    LATEX_SOCKET: "NodeSocketString",
    PARAMETER_SOCKET: "NodeSocketBundle",
}
PARAM_LINK_PROP = "_latex_parameter_links"
PARAM_UNPACK_NODE = "_LaTeXParameterUnpack"

MISSING_REFERENCE_MESSAGE = (
    "【Node-Booster-Expand】无法启用：未检测到已启用的 Node-Booster（参考插件）。\n\n"
    "本插件只是 Node-Booster 的配套扩展，不能单独使用。\n"
    "请先在 Blender 中安装并启用 Node-Booster 2.0 或更高版本，"
    "然后再启用 Node-Booster-Expand。\n\n"
    "安装位置：Blender 首选项 → 扩展（或插件）→ 从磁盘安装。"
)

INCOMPATIBLE_REFERENCE_MESSAGE = (
    "【Node-Booster-Expand】无法启用：当前 Node-Booster 版本缺少必要的节点接口。\n\n"
    "本插件需要 Node-Booster 2.0+ 的 Geometry Nodes 版 "
    "Math Expression / Vector Expression（包含 digest_user_expression、"
    "apply_user_expression、get_variable_socket_type）。\n"
    "请更新 Node-Booster 后重试。"
)


class ReferenceNotReady(RuntimeError):
    """Raised when Node-Booster is missing or incompatible."""


# ---------------------------------------------------------------------------
# Reference discovery
# ---------------------------------------------------------------------------

_ROOT: str | None = None
_MATH_MODULE = None
_VEC_MODULE = None

_REQUIRED_METHODS = (
    "init",
    "digest_user_expression",
    "apply_user_expression",
    "get_variable_socket_type",
)


def _candidate_roots() -> Iterator[str]:
    seen: set[str] = set()
    own_pkg = (__package__ or "").lower()

    try:
        for addon in bpy.context.preferences.addons:
            module_name = getattr(addon, "module", "")
            if not module_name:
                continue
            low = module_name.lower()
            if (own_pkg and low == own_pkg) or ("node_booster_expand" in low) or ("node-booster-expand" in low):
                continue
            if ("nodebooster" in low) or ("node-booster" in low):
                if module_name not in seen:
                    seen.add(module_name)
                    yield module_name
    except Exception:
        pass

    # Fallback: a module of the reference is already imported, so we can
    # recover its package name from sys.modules even if preferences changed.
    for name in list(sys.modules.keys()):
        if name.endswith(".customnodes.mathexpression") or name == "customnodes.mathexpression":
            root = name[: -len(".customnodes.mathexpression")]
            if root and root not in seen:
                seen.add(root)
                yield root


def _try_root(root: str):
    try:
        math_module = importlib.import_module(root + ".customnodes.mathexpression")
        vec_module = importlib.import_module(root + ".customnodes.vectorexpression")
    except Exception:
        return None
    if not hasattr(math_module, "NODEBOOSTER_NG_GN_MathExpression"):
        return None
    if not hasattr(vec_module, "NODEBOOSTER_NG_GN_VectorExpression"):
        return None
    math_cls = math_module.NODEBOOSTER_NG_GN_MathExpression
    vec_cls = vec_module.NODEBOOSTER_NG_GN_VectorExpression
    if not getattr(math_cls, "is_registered", True):
        return None
    if not getattr(vec_cls, "is_registered", True):
        return None
    return math_module, vec_module


def get_reference():
    """Return (root, math_module, vector_module) or raise ReferenceNotReady."""

    global _ROOT, _MATH_MODULE, _VEC_MODULE

    if _ROOT is not None and _MATH_MODULE is not None and _VEC_MODULE is not None:
        return _ROOT, _MATH_MODULE, _VEC_MODULE

    for root in _candidate_roots():
        loaded = _try_root(root)
        if loaded is not None:
            _ROOT = root
            _MATH_MODULE, _VEC_MODULE = loaded
            return _ROOT, _MATH_MODULE, _VEC_MODULE

    raise ReferenceNotReady(MISSING_REFERENCE_MESSAGE)


def reference_available() -> bool:
    try:
        get_reference()
        return True
    except Exception:
        return False


def ensure_reference_ready() -> None:
    """Validate that the reference nodes expose the API we hook into."""

    _root, math_module, vec_module = get_reference()
    classes = [
        math_module.NODEBOOSTER_NG_GN_MathExpression,
        vec_module.NODEBOOSTER_NG_GN_VectorExpression,
    ]
    for cls in classes:
        for method in _REQUIRED_METHODS:
            if not hasattr(cls, method):
                raise ReferenceNotReady(INCOMPATIBLE_REFERENCE_MESSAGE)
        if not hasattr(cls, "node_tree"):
            # node_tree is a registered property; hasattr on the class is not
            # reliable in every Blender version, so only reject when the
            # instance helper is entirely absent.
            pass


def reference_version() -> str:
    try:
        root, _math, _vec = get_reference()
        root_module = importlib.import_module(root)
        info = getattr(root_module, "bl_info", None)
        if isinstance(info, dict) and "version" in info:
            return ".".join(str(v) for v in info["version"])

        manifest_path = os.path.join(os.path.dirname(getattr(root_module, "__file__", "")), "blender_manifest.toml")
        if os.path.isfile(manifest_path):
            try:
                import tomllib

                with open(manifest_path, "rb") as handle:
                    data = tomllib.load(handle)
                if "version" in data:
                    return str(data["version"])
            except Exception:
                with open(manifest_path, "r", encoding="utf-8") as handle:
                    match = re.search(r'^\s*version\s*=\s*"([^"]+)"', handle.read(), re.MULTILINE)
                if match:
                    return match.group(1)
    except Exception:
        pass
    return "unknown"


# ---------------------------------------------------------------------------
# Node interface helpers
# ---------------------------------------------------------------------------


def _input_interface_items(ng) -> list:
    try:
        return [
            item
            for item in ng.interface.items_tree
            if getattr(item, "in_out", "") == "INPUT" and hasattr(item, "socket_type")
        ]
    except Exception:
        return []


def _find_bridge_item(ng, name: str):
    for item in _input_interface_items(ng):
        if item.name == name:
            return item
    return None


def _ensure_one_socket(ng, name: str, socket_type: str, description: str) -> bool:
    item = _find_bridge_item(ng, name)
    if item is not None and getattr(item, "socket_type", "") != socket_type:
        # Someone/something changed the socket type.  Rebuild it with the expected type.
        try:
            ng.interface.remove(item)
        except Exception:
            return False
        item = None

    created = False
    if item is None:
        try:
            ng.interface.new_socket(name, in_out="INPUT", socket_type=socket_type)
        except Exception:
            item = _find_bridge_item(ng, name)
            if item is None:
                return False
        else:
            item = _find_bridge_item(ng, name)
            created = True

    if item is not None:
        try:
            if not getattr(item, "description", ""):
                item.description = description
        except Exception:
            pass
    return created or (item is not None)


def ensure_bridge_sockets(node) -> bool:
    """Ensure the target custom node has ``latex`` (String) and ``parameter`` (Bundle) inputs.

    They are kept above the automatically generated variable ports, in the
    order ``latex``, ``parameter``.
    """

    ng = getattr(node, "node_tree", None)
    if ng is None:
        return False

    descriptions = {
        LATEX_SOCKET: "LaTeX expression from the LaTeX to Expression node",
        PARAMETER_SOCKET: "Bundled parameters from the Parameter node",
    }
    ok = True
    for name in BRIDGE_SOCKETS:
        ok = _ensure_one_socket(ng, name, BRIDGE_SOCKET_TYPES[name], descriptions[name]) and ok

    # Keep both bridge ports above the generated variables, in a stable order.
    # Two passes are needed because Blender can update the interface order
    # lazily after the first insertion/move.
    try:
        for _pass in range(2):
            for target_index, name in enumerate(BRIDGE_SOCKETS):
                items = _input_interface_items(ng)
                if target_index >= len(items):
                    continue
                index = next((i for i, it in enumerate(items) if it.name == name), None)
                if index is not None and index != target_index:
                    ng.interface.move(items[index], target_index)
    except Exception:
        pass

    return ok


# Backwards-compatible internal name used by the older code paths.
def ensure_latex_socket(node) -> bool:
    return ensure_bridge_sockets(node)


def data_ready() -> bool:
    """``bpy.data`` is restricted while Blender is enabling an extension."""

    try:
        return hasattr(bpy.data, "node_groups")
    except Exception:
        return False


def _iter_nodes_in_groups() -> Iterator:
    if not data_ready():
        return
    for ng in list(bpy.data.node_groups):
        try:
            nodes = list(ng.nodes)
        except Exception:
            continue
        for node in nodes:
            yield node


def iter_target_nodes() -> Iterator:
    for node in _iter_nodes_in_groups():
        try:
            if node.bl_idname in TARGET_IDNAMES:
                yield node
        except Exception:
            continue


def ensure_all_target_sockets() -> int:
    count = 0
    for node in iter_target_nodes():
        if ensure_bridge_sockets(node):
            count += 1
    return count


def remove_all_bridge_sockets() -> int:
    """Remove our inputs from every target node (used on unregister)."""

    count = 0
    for node in iter_target_nodes():
        ng = getattr(node, "node_tree", None)
        if ng is None:
            continue
        remove_parameter_unpack(node)
        remove_all_parameter_links(node)
        for name in reversed(BRIDGE_SOCKETS):
            item = _find_bridge_item(ng, name)
            if item is None:
                continue
            try:
                ng.interface.remove(item)
                count += 1
            except Exception:
                continue
    return count


# ---------------------------------------------------------------------------
# Method patching
# ---------------------------------------------------------------------------

_ORIGINALS: dict[type, dict[str, object]] = {}
_MODULE_FUNC_ORIGINALS: list[tuple[object, str, object]] = []


def normalize_group_io_names(ng) -> None:
    """Ensure Group Input / Group Output nodes keep English names under zh_HANS UI.

    When Blender's ``use_translate_new_dataname`` is enabled in Chinese UI,
    ``ng.nodes.new('NodeGroupInput')`` creates a node named ``'组输入'``, which
    causes Node-Booster's ``ng.nodes['Group Input']`` lookups to raise KeyError.
    """

    if ng is None:
        return
    try:
        nodes = ng.nodes
    except Exception:
        return
    for n in nodes:
        try:
            bid = getattr(n, "bl_idname", "")
            if bid == "NodeGroupInput" and n.name != "Group Input":
                n.name = "Group Input"
            elif bid == "NodeGroupOutput" and n.name != "Group Output":
                n.name = "Group Output"
        except Exception:
            continue


def _patch_nodebooster_i18n_io(root: str) -> None:
    """Wrap Node-Booster's nodegroup creation/socket helpers to normalize Group Input/Output names."""

    try:
        node_utils = importlib.import_module(root + ".utils.node_utils")
    except Exception:
        return

    orig_create_ng = getattr(node_utils, "create_new_nodegroup", None)
    orig_create_sock = getattr(node_utils, "create_ng_socket", None)

    wrapped_create_ng = None
    wrapped_create_sock = None

    if orig_create_sock is not None and not getattr(orig_create_sock, "_dg_i18n_wrapped", False):
        def _wrapped_create_ng_socket(ng, *args, **kwargs):
            normalize_group_io_names(ng)
            return orig_create_sock(ng, *args, **kwargs)

        _wrapped_create_ng_socket._dg_i18n_wrapped = True
        wrapped_create_sock = _wrapped_create_ng_socket

    if orig_create_ng is not None and not getattr(orig_create_ng, "_dg_i18n_wrapped", False):
        def _wrapped_create_new_nodegroup(*args, **kwargs):
            ng = orig_create_ng(*args, **kwargs)
            normalize_group_io_names(ng)
            return ng

        _wrapped_create_new_nodegroup._dg_i18n_wrapped = True
        wrapped_create_ng = _wrapped_create_new_nodegroup

    # Patch node_utils and any already-imported Node-Booster module holding a direct reference
    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if mod_name != root and not mod_name.startswith(root + "."):
            continue
        if wrapped_create_sock is not None and getattr(mod, "create_ng_socket", None) is orig_create_sock:
            _MODULE_FUNC_ORIGINALS.append((mod, "create_ng_socket", orig_create_sock))
            setattr(mod, "create_ng_socket", wrapped_create_sock)
        if wrapped_create_ng is not None and getattr(mod, "create_new_nodegroup", None) is orig_create_ng:
            _MODULE_FUNC_ORIGINALS.append((mod, "create_new_nodegroup", orig_create_ng))
            setattr(mod, "create_new_nodegroup", wrapped_create_ng)

    # Also normalize Group Input/Output on PyExpression / Expression if present
    for submod, cls_names in (
        (".customnodes.expression", ("NODEBOOSTER_NG_GN_Expression",)),
        (".customnodes.pyexpression", ("NODEBOOSTER_NG_GN_PyExpression",)),
    ):
        try:
            m = importlib.import_module(root + submod)
        except Exception:
            continue
        for cname in cls_names:
            cls = getattr(m, cname, None)
            if cls is None or getattr(cls, "_latex_i18n_owner", None) == ADDON_ID:
                continue
            orig_init = getattr(cls, "init", None)
            if orig_init is not None:
                _MODULE_FUNC_ORIGINALS.append((cls, "init", orig_init))

                def _make_init(fn):
                    def init(self, context):
                        res = fn(self, context)
                        normalize_group_io_names(getattr(self, "node_tree", None))
                        return res
                    return init

                cls.init = _make_init(orig_init)
            orig_apply = getattr(cls, "apply_user_expression", None)
            if orig_apply is not None:
                _MODULE_FUNC_ORIGINALS.append((cls, "apply_user_expression", orig_apply))

                def _make_apply(fn):
                    def apply_user_expression(self):
                        normalize_group_io_names(getattr(self, "node_tree", None))
                        return fn(self)
                    return apply_user_expression

                cls.apply_user_expression = _make_apply(orig_apply)
            cls._latex_i18n_owner = ADDON_ID


def _safe_ensure(node) -> None:
    try:
        ensure_bridge_sockets(node)
    except Exception:
        # Never let UI housekeeping break the reference node.
        traceback.print_exc()


def _safe_apply_parameter_values(node) -> None:
    try:
        apply_parameter_values(node)
    except Exception:
        traceback.print_exc()


def _snapshot_target_defaults(target) -> dict:
    """Remember manual values so an expression rebuild does not reset them."""

    data = {}
    try:
        sockets = list(target.inputs)
    except Exception:
        return data
    for socket in sockets:
        try:
            if socket.name in BRIDGE_SOCKETS:
                continue
            value = socket.default_value
            if hasattr(value, "__len__") and not isinstance(value, str):
                value = tuple(value)
            data[socket.name] = value
        except Exception:
            continue
    return data


def _restore_target_defaults(target, data: dict) -> None:
    if not data:
        return
    try:
        sockets = list(target.inputs)
    except Exception:
        return
    for socket in sockets:
        if socket.name in BRIDGE_SOCKETS or socket.name not in data:
            continue
        try:
            socket.default_value = data[socket.name]
        except Exception:
            continue


def _patch_class(cls) -> None:
    if getattr(cls, "_latex_bridge_owner", None) == ADDON_ID:
        return

    originals: dict[str, object] = {}
    for method in _REQUIRED_METHODS:
        if hasattr(cls, method):
            originals[method] = getattr(cls, method)
    _ORIGINALS[cls] = originals

    if "digest_user_expression" in originals:
        original_digest = originals["digest_user_expression"]

        def digest_user_expression(self, expression):
            result = original_digest(self, expression)
            try:
                self.elemVar = sorted(set(self.elemVar) | set(BRIDGE_SOCKETS))
            except Exception:
                pass
            return result

        cls.digest_user_expression = digest_user_expression

    if "get_variable_socket_type" in originals:
        original_type = originals["get_variable_socket_type"]

        def get_variable_socket_type(self, var_name):
            if var_name in BRIDGE_SOCKET_TYPES:
                return BRIDGE_SOCKET_TYPES[var_name]
            return original_type(self, var_name)

        cls.get_variable_socket_type = get_variable_socket_type

    if "init" in originals:
        original_init = originals["init"]

        def init(self, context):
            result = original_init(self, context)
            normalize_group_io_names(getattr(self, "node_tree", None))
            _safe_ensure(self)
            return result

        cls.init = init

    if "apply_user_expression" in originals:
        original_apply = originals["apply_user_expression"]

        def apply_user_expression(self):
            normalize_group_io_names(getattr(self, "node_tree", None))
            _safe_ensure(self)
            snapshot = _snapshot_target_defaults(self)
            try:
                result = original_apply(self)
            finally:
                normalize_group_io_names(getattr(self, "node_tree", None))
                _safe_ensure(self)
                _restore_target_defaults(self, snapshot)
                _safe_apply_parameter_values(self)
                _safe_apply_parameter_bundle(self)
            return result

        cls.apply_user_expression = apply_user_expression

    cls._latex_bridge_owner = ADDON_ID


def patch_reference_classes() -> None:
    root, math_module, vec_module = get_reference()
    _patch_nodebooster_i18n_io(root)
    _patch_class(math_module.NODEBOOSTER_NG_GN_MathExpression)
    _patch_class(vec_module.NODEBOOSTER_NG_GN_VectorExpression)


def restore_reference_classes() -> None:
    global _ORIGINALS, _MODULE_FUNC_ORIGINALS

    for obj, attr_name, orig_fn in reversed(_MODULE_FUNC_ORIGINALS):
        try:
            setattr(obj, attr_name, orig_fn)
        except Exception:
            pass
        if hasattr(obj, "_latex_i18n_owner"):
            try:
                delattr(obj, "_latex_i18n_owner")
            except Exception:
                pass
    _MODULE_FUNC_ORIGINALS = []

    for cls, originals in list(_ORIGINALS.items()):
        if getattr(cls, "_latex_bridge_owner", None) != ADDON_ID:
            continue
        for method, function in originals.items():
            try:
                setattr(cls, method, function)
            except Exception:
                pass
        try:
            delattr(cls, "_latex_bridge_owner")
        except Exception:
            pass
    _ORIGINALS = {}


def reference_is_patched() -> bool:
    return bool(_ORIGINALS)


# ---------------------------------------------------------------------------
# Syncing LaTeX node -> reference node
# ---------------------------------------------------------------------------

_SYNCING = False
_LAST_SYNC = 0.0
_LATEX_SEEN = False
_PARAMETER_SEEN = False


def note_latex_node() -> None:
    global _LATEX_SEEN
    _LATEX_SEEN = True


def note_parameter_node() -> None:
    global _PARAMETER_SEEN
    _PARAMETER_SEEN = True


def note_bridge_node() -> None:
    note_latex_node()
    note_parameter_node()


def _split_params(text: str) -> list[str]:
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def _parameter_values(parameter_node, _visited: set[int] | None = None) -> dict[str, float]:
    """Read a Parameter node's effective name -> value mapping, including chained upstream Parameters."""

    if _visited is None:
        _visited = set()
    try:
        ptr = parameter_node.as_pointer()
    except Exception:
        ptr = id(parameter_node)
    if ptr in _visited:
        return {}
    _visited.add(ptr)

    upstream_values: dict[str, float] = {}
    param_in = _parameter_input_socket(parameter_node)
    if param_in is not None:
        try:
            for link in list(param_in.links):
                up_node = _resolve_parameter_source(link)
                if up_node is not None:
                    upstream_values.update(_parameter_values(up_node, _visited))
        except Exception:
            pass

    local_values: dict[str, float] = {}
    try:
        items = parameter_node.parameters
    except Exception:
        items = ()

    for item in items:
        try:
            name = (item.param_name or "").strip()
            if not name:
                continue
            local_values[name] = float(item.value)
        except Exception:
            continue

    mode = getattr(parameter_node, "override_mode", "LOCAL")
    if mode == "UPSTREAM":
        merged = dict(local_values)
        merged.update(upstream_values)
        return merged
    merged = dict(upstream_values)
    merged.update(local_values)
    return merged


def _parameter_input_socket(target):
    try:
        for socket in target.inputs:
            if socket.name == PARAMETER_SOCKET:
                return socket
    except Exception:
        pass
    return None


def apply_parameter_values(target) -> int:
    """Apply matching Parameter rows to a target node's generated inputs.

    Only sockets whose names match are touched.  Unmatched target sockets keep
    their manual default value, and Parameter rows without a target socket are
    ignored.
    """

    parameter_socket = _parameter_input_socket(target)
    if parameter_socket is None:
        return 0

    values: dict[str, float] = {}
    try:
        links = list(parameter_socket.links)
    except Exception:
        links = []
    for link in links:
        try:
            source = _resolve_parameter_source(link)
            if source is not None:
                values.update(_parameter_values(source))
        except Exception:
            continue

    if not values:
        return 0

    changed = 0
    for socket in target.inputs:
        try:
            if socket.name in BRIDGE_SOCKETS:
                continue
            if socket.name not in values:
                continue
            if getattr(socket, "type", "") not in {"VALUE", "INT"}:
                continue
            new_value = values[socket.name]
            if abs(float(socket.default_value) - new_value) > 1e-9:
                socket.default_value = new_value
                changed += 1
        except Exception:
            continue
    return changed


def _find_node_socket(node, identifier: str, in_out: str):
    if not identifier:
        return None
    sockets = node.outputs if in_out == "OUTPUT" else node.inputs
    try:
        for socket in sockets:
            if socket.identifier == identifier:
                return socket
    except Exception:
        pass
    return None


def _load_param_link_records(target) -> list[dict]:
    try:
        raw = target.get(PARAM_LINK_PROP, "")
    except Exception:
        return []
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    records = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        if not all(key in entry for key in ("owner", "source_node", "source_socket", "target_socket")):
            continue
        records.append(entry)
    return records


def _save_param_link_records(target, records: list[dict]) -> None:
    try:
        if records:
            target[PARAM_LINK_PROP] = json.dumps(records, separators=(",", ":"))
        elif PARAM_LINK_PROP in target:
            del target[PARAM_LINK_PROP]
    except Exception:
        pass


def _remove_recorded_link(target, record: dict) -> bool:
    tree = target.id_data
    target_socket = _find_node_socket(target, record.get("target_socket", ""), "INPUT")
    source_node = tree.nodes.get(record.get("source_node", ""))
    if target_socket is None or source_node is None:
        return False
    for link in list(target_socket.links):
        try:
            if link.from_node == source_node and link.from_socket.identifier == record.get("source_socket", ""):
                tree.links.remove(link)
                return True
        except Exception:
            continue
    return False


def _parameter_row_sources(parameter_node) -> dict[str, tuple[str, str] | None]:
    """Map table name -> (source node name, source socket id), or None."""

    from .node import is_numeric_link

    rows: dict[str, tuple[str, str] | None] = {}
    try:
        items = parameter_node.parameters
    except Exception:
        return rows
    for item in items:
        try:
            name = (item.param_name or "").strip()
            if not name:
                continue
            socket = _find_node_socket(parameter_node, item.socket_id, "INPUT")
            source = None
            if socket is not None and socket.links:
                link = socket.links[0]
                if is_numeric_link(link):
                    source = (link.from_node.name, link.from_socket.identifier)
            rows[name] = source
        except Exception:
            continue
    return rows


def apply_parameter_links(parameter_node, target) -> int:
    """Link Parameter float inputs directly to matching target inputs.

    A connected row input is live data, so it cannot be read as a Python
    default value.  We therefore mirror the source link onto the target's
    generated input and remember the links in an ID property so they can be
    removed when the row is unlinked or the add-on is disabled.
    """

    try:
        tree = target.id_data
    except Exception:
        return 0

    rows = _parameter_row_sources(parameter_node)
    target_sockets = {}
    for socket in target.inputs:
        try:
            if socket.name in BRIDGE_SOCKETS:
                continue
            if getattr(socket, "type", "") not in {"VALUE", "INT"}:
                continue
            target_sockets[socket.name] = socket
        except Exception:
            continue

    desired = {}
    for name, source in rows.items():
        if source is None or name not in target_sockets:
            continue
        desired[target_sockets[name].identifier] = source

    records = _load_param_link_records(target)
    owned = [record for record in records if record.get("owner") == parameter_node.name]
    foreign = [record for record in records if record.get("owner") != parameter_node.name]

    kept = []
    changed = 0
    for record in owned:
        target_socket = _find_node_socket(target, record.get("target_socket", ""), "INPUT")
        source_node = tree.nodes.get(record.get("source_node", ""))
        source_socket = _find_node_socket(source_node, record.get("source_socket", ""), "OUTPUT") if source_node else None
        if target_socket is None or source_socket is None:
            continue  # stale record; its link (if any) is gone with the socket
        link = None
        for candidate in target_socket.links:
            if candidate.from_socket == source_socket:
                link = candidate
                break
        if link is None:
            continue  # user replaced/removed the link; drop our record
        source = desired.get(target_socket.identifier)
        if source == (record["source_node"], record["source_socket"]):
            kept.append(record)
        else:
            tree.links.remove(link)
            changed += 1

    kept_targets = {record["target_socket"] for record in kept}
    for target_identifier, (source_node_name, source_socket_identifier) in desired.items():
        if target_identifier in kept_targets:
            continue
        target_socket = _find_node_socket(target, target_identifier, "INPUT")
        source_node = tree.nodes.get(source_node_name)
        source_socket = _find_node_socket(source_node, source_socket_identifier, "OUTPUT")
        if target_socket is None or source_socket is None:
            continue
        # Respect a manual link the user has put on this target socket.
        if target_socket.links:
            continue
        try:
            tree.links.new(source_socket, target_socket)
            changed += 1
        except Exception:
            continue
        kept.append(
            {
                "owner": parameter_node.name,
                "source_node": source_node_name,
                "source_socket": source_socket_identifier,
                "target_socket": target_identifier,
            }
        )

    _save_param_link_records(target, foreign + kept)
    return changed


def _resolve_parameter_source(link):
    """Follow NodeReroute upstream from a parameter link and return the Parameter node."""

    visited = set()
    node = getattr(link, "from_node", None)
    while node is not None and getattr(node, "bl_idname", "") == "NodeReroute":
        ptr = node.as_pointer()
        if ptr in visited:
            return None
        visited.add(ptr)
        if not node.inputs or not node.inputs[0].links:
            return None
        node = node.inputs[0].links[0].from_node
    if node is not None and getattr(node, "bl_idname", "") == PARAMETER_IDNAME:
        return node
    return None


def _parameter_names(parameter_node, _visited: set[int] | None = None) -> list[str]:
    """Return ordered unique non-empty parameter names from this Parameter and any chained upstream Parameters."""

    if _visited is None:
        _visited = set()
    try:
        ptr = parameter_node.as_pointer()
    except Exception:
        ptr = id(parameter_node)
    if ptr in _visited:
        return []
    _visited.add(ptr)

    names: list[str] = []
    seen: set[str] = set()

    param_in = _parameter_input_socket(parameter_node)
    if param_in is not None:
        try:
            for link in list(param_in.links):
                up_node = _resolve_parameter_source(link)
                if up_node is None:
                    continue
                for name in _parameter_names(up_node, _visited):
                    if name not in seen:
                        seen.add(name)
                        names.append(name)
        except Exception:
            pass

    try:
        items = parameter_node.parameters
    except Exception:
        items = ()
    for item in items:
        try:
            name = (item.param_name or "").strip()
            if not name:
                continue
            if name in seen:
                names.remove(name)
            seen.add(name)
            names.append(name)
        except Exception:
            continue
    return names


def remove_parameter_unpack(target) -> int:
    """Restore Group Input links and remove the internal Separate Bundle node."""

    ng = getattr(target, "node_tree", None)
    if ng is None:
        return 0
    unpack = ng.nodes.get(PARAM_UNPACK_NODE)
    if unpack is None:
        return 0

    in_nod = ng.nodes.get("Group Input") or next(
        (n for n in ng.nodes if getattr(n, "bl_idname", "") == "NodeGroupInput"), None
    )
    if in_nod is not None:
        for out_sock in list(unpack.outputs):
            group_out = in_nod.outputs.get(out_sock.name)
            for link in list(out_sock.links):
                to_sock = link.to_socket
                try:
                    ng.links.remove(link)
                except Exception:
                    continue
                if group_out is not None and to_sock is not None:
                    try:
                        ng.links.new(group_out, to_sock)
                    except Exception:
                        pass
    try:
        ng.nodes.remove(unpack)
    except Exception:
        return 0
    return 1


def apply_parameter_bundle(target) -> int:
    """Unpack a connected Parameter Bundle inside *target*'s internal node_tree.

    Matched variables (that do not have a manual external link on *target*) are
    fed directly from ``NodeSeparateBundle`` inside *target.node_tree*, so only
    a single ``parameter`` Bundle wire exists on the user's canvas.
    """

    ng = getattr(target, "node_tree", None)
    if ng is None:
        return 0
    in_nod = ng.nodes.get("Group Input") or next(
        (n for n in ng.nodes if getattr(n, "bl_idname", "") == "NodeGroupInput"), None
    )
    if in_nod is None:
        return 0

    parameter_socket = _parameter_input_socket(target)
    if parameter_socket is None or not parameter_socket.links:
        return remove_parameter_unpack(target)

    bundle_names: list[str] = []
    seen_names: set[str] = set()
    for link in list(parameter_socket.links):
        source = _resolve_parameter_source(link)
        if source is None:
            continue
        for name in _parameter_names(source):
            if name not in seen_names:
                seen_names.add(name)
                bundle_names.append(name)

    if not bundle_names:
        return remove_parameter_unpack(target)

    # Match against generated numeric inputs on target that are NOT manually linked.
    manual_linked = set()
    for sock in target.inputs:
        try:
            if sock.name not in BRIDGE_SOCKETS and sock.links:
                manual_linked.add(sock.name)
        except Exception:
            continue

    matched: list[str] = []
    for name in bundle_names:
        if name in BRIDGE_SOCKETS or name in manual_linked:
            continue
        in_sock = in_nod.outputs.get(name)
        if in_sock is None:
            continue
        if getattr(in_sock, "type", "") not in {"VALUE", "INT"}:
            continue
        matched.append(name)

    if not matched:
        return remove_parameter_unpack(target)

    param_group_out = in_nod.outputs.get(PARAMETER_SOCKET)
    if param_group_out is None:
        return 0

    existing = ng.nodes.get(PARAM_UNPACK_NODE)
    if (
        existing is not None
        and getattr(existing, "bl_idname", "") == "NodeSeparateBundle"
        and [it.name for it in existing.bundle_items] == matched
    ):
        bundle_in = existing.inputs.get("Bundle")
        linked_ok = bundle_in is not None and any(l.from_socket == param_group_out for l in bundle_in.links)
        if linked_ok:
            # Ensure no newly added links remain on Group Input for matched vars.
            rewired = 0
            for name in matched:
                in_sock = in_nod.outputs.get(name)
                out_sock = existing.outputs.get(name)
                if in_sock is None or out_sock is None:
                    continue
                for link in list(in_sock.links):
                    to_sock = link.to_socket
                    try:
                        ng.links.remove(link)
                        ng.links.new(out_sock, to_sock)
                        rewired += 1
                    except Exception:
                        continue
            return rewired

    # Rebuild unpack node cleanly: restore existing links to Group Input first.
    remove_parameter_unpack(target)

    unpack = ng.nodes.new("NodeSeparateBundle")
    unpack.name = PARAM_UNPACK_NODE
    unpack.location = (in_nod.location.x + 180, in_nod.location.y + 180)
    for name in matched:
        unpack.bundle_items.new("FLOAT", name)

    bundle_in = unpack.inputs.get("Bundle")
    if bundle_in is not None:
        ng.links.new(param_group_out, bundle_in)

    for name in matched:
        in_sock = in_nod.outputs.get(name)
        out_sock = unpack.outputs.get(name)
        if in_sock is None or out_sock is None:
            continue
        for link in list(in_sock.links):
            to_sock = link.to_socket
            try:
                ng.links.remove(link)
                ng.links.new(out_sock, to_sock)
            except Exception:
                continue

    return 1


def _safe_apply_parameter_bundle(target) -> None:
    try:
        apply_parameter_bundle(target)
    except Exception:
        traceback.print_exc()


def cleanup_orphan_parameter_unpacks() -> int:
    changed = 0
    for target in iter_target_nodes():
        try:
            changed += apply_parameter_bundle(target)
        except Exception:
            continue
    return changed


def apply_parameter_links_for_target(target) -> int:
    return apply_parameter_bundle(target)


def _safe_apply_parameter_links(target) -> None:
    _safe_apply_parameter_bundle(target)


def cleanup_parameter_links_for_target(target) -> int:
    """Remove recorded links whose Parameter owner is no longer connected."""

    records = _load_param_link_records(target)
    if not records:
        return 0

    parameter_socket = _parameter_input_socket(target)
    connected = set()
    if parameter_socket is not None:
        for link in parameter_socket.links:
            try:
                source = link.from_node
                if source is not None and source.bl_idname == PARAMETER_IDNAME:
                    connected.add(source.name)
            except Exception:
                continue

    kept = []
    changed = 0
    for record in records:
        if record.get("owner") in connected:
            kept.append(record)
            continue
        if _remove_recorded_link(target, record):
            changed += 1
    _save_param_link_records(target, kept)
    return changed


def cleanup_orphan_parameter_links() -> int:
    changed = 0
    for target in iter_target_nodes():
        try:
            changed += cleanup_parameter_links_for_target(target)
        except Exception:
            continue
    return changed


def remove_all_parameter_links(target) -> None:
    """Remove every link this add-on created on a target node."""

    tree = target.id_data
    for record in _load_param_link_records(target):
        _remove_recorded_link(target, record)
    _save_param_link_records(target, [])
    for socket in target.inputs:
        try:
            if socket.name in BRIDGE_SOCKETS:
                continue
            for link in list(socket.links):
                if link.from_node is not None and link.from_node.bl_idname == PARAMETER_IDNAME:
                    tree.links.remove(link)
        except Exception:
            continue


def _push_to_target(latex_node, target) -> str:
    """Push the converted expression and parameters.  Returns a warning."""

    expression = getattr(latex_node, "plain_text", "") or ""
    if not expression:
        return ""

    target_id = target.bl_idname
    mode = getattr(latex_node, "mode", "MATH")
    warning = ""

    if mode == "MATH" and target_id in VECTOR_IDNAMES:
        warning = "当前是 Math Expression 标量输出，连接到 Vector Expression 会报错；请切换到 Vector Expression 标签页。"
    elif mode == "VECTOR" and target_id in MATH_IDNAMES:
        warning = "当前是 Vector Expression 向量输出，连接到 Math Expression 会报错；请切换到 Math Expression 标签页。"

    try:
        if getattr(target, "user_mathexp", None) != expression:
            target.user_mathexp = expression
    except Exception as exc:
        return f"写入目标节点表达式失败：{type(exc).__name__}: {exc}"

    pinned = ", ".join(_split_params(getattr(latex_node, "param_names_text", "")))
    try:
        if getattr(target, "user_variables_float", "") != pinned:
            target.user_variables_float = pinned
    except Exception as exc:
        return f"写入目标节点参数失败：{type(exc).__name__}: {exc}"

    apply_parameter_values(target)
    apply_parameter_bundle(target)

    try:
        if getattr(target, "error_message", ""):
            warning = (warning + "\n" if warning else "") + f"目标节点报错：{target.error_message}"
    except Exception:
        pass

    return warning


def sync_latex_node(latex_node) -> int:
    """Push one LaTeX node's current result to every connected target."""

    global _SYNCING

    if _SYNCING:
        return 0

    try:
        output = latex_node.outputs.get(EXPRESSION_SOCKET)
    except Exception:
        return 0
    if output is None:
        return 0

    warning = ""
    pushed = 0
    _SYNCING = True
    try:
        for link in list(output.links):
            target = getattr(link, "to_node", None)
            if target is None or target.bl_idname not in TARGET_IDNAMES:
                continue
            if getattr(link, "to_socket", None) is None:
                continue
            if link.to_socket.name != LATEX_SOCKET:
                continue

            ensure_bridge_sockets(target)
            message = _push_to_target(latex_node, target)
            pushed += 1
            if message:
                warning = (warning + "\n" if warning else "") + message

        try:
            if getattr(latex_node, "link_warning", "") != warning:
                latex_node.link_warning = warning
        except Exception:
            pass
    finally:
        _SYNCING = False

    return pushed


def sync_all_latex_nodes() -> int:
    global _LATEX_SEEN

    if not data_ready():
        return 0

    count = 0
    try:
        for ng in list(bpy.data.node_groups):
            for node in list(ng.nodes):
                try:
                    if node.bl_idname != LATEX_IDNAME:
                        continue
                    count += 1
                    node.sync_links()
                except Exception:
                    continue
    except Exception:
        traceback.print_exc()
        return count

    if count == 0:
        _LATEX_SEEN = False
    else:
        _LATEX_SEEN = True
    return count


def _collect_downstream_targets(parameter_node) -> list:
    """Walk outgoing parameter links through Reroutes and chained Parameter nodes."""

    targets = []
    seen_nodes: set[int] = set()
    stack = [parameter_node]
    while stack:
        current = stack.pop()
        try:
            ptr = current.as_pointer()
        except Exception:
            ptr = id(current)
        if ptr in seen_nodes:
            continue
        seen_nodes.add(ptr)

        if getattr(current, "bl_idname", "") == PARAMETER_IDNAME:
            out_sock = current.outputs.get(PARAMETER_SOCKET)
        elif getattr(current, "bl_idname", "") == "NodeReroute":
            out_sock = current.outputs[0] if current.outputs else None
        else:
            continue
        if out_sock is None:
            continue

        for link in list(out_sock.links):
            to_node = getattr(link, "to_node", None)
            to_sock = getattr(link, "to_socket", None)
            if to_node is None or to_sock is None:
                continue
            to_id = getattr(to_node, "bl_idname", "")
            if to_id in TARGET_IDNAMES and to_sock.name == PARAMETER_SOCKET:
                targets.append(to_node)
            elif to_id == PARAMETER_IDNAME and to_sock.name == PARAMETER_SOCKET:
                stack.append(to_node)
            elif to_id == "NodeReroute":
                stack.append(to_node)
    return targets


def sync_parameter_node(parameter_node) -> int:
    """Push a Parameter node's table/bundle to every downstream connected target."""

    global _SYNCING

    if _SYNCING:
        return 0

    try:
        if hasattr(parameter_node, "pull_socket_values"):
            parameter_node.pull_socket_values()
        parameter_node.sync_sockets()
    except Exception:
        pass

    try:
        output = parameter_node.outputs.get(PARAMETER_SOCKET)
    except Exception:
        return 0
    if output is None:
        return 0

    pushed = 0
    _SYNCING = True
    try:
        for target in _collect_downstream_targets(parameter_node):
            ensure_bridge_sockets(target)
            remove_all_parameter_links(target)
            apply_parameter_values(target)
            apply_parameter_bundle(target)
            pushed += 1
    finally:
        _SYNCING = False

    return pushed


def sync_parameter_item(item) -> int:
    """Called by a Parameter row's property update callback.

    Only the owning node is refreshed, so typing in a table does not scan the
    whole file.
    """

    try:
        item_path = item.path_from_id()
    except Exception:
        item_path = ""

    for ng in list(bpy.data.node_groups):
        try:
            nodes = list(ng.nodes)
        except Exception:
            continue
        for node in nodes:
            try:
                if node.bl_idname != PARAMETER_IDNAME:
                    continue
                for candidate in node.parameters:
                    if candidate == item or (item_path and candidate.path_from_id() == item_path):
                        if hasattr(node, "on_parameter_item_changed"):
                            node.on_parameter_item_changed(item)
                            return 1
                        return sync_parameter_node(node)
            except Exception:
                continue
    return 0


def sync_all_dg_formula_nodes() -> int:
    """Auto-rebuild DG Formula Vector Field / 2D Surface nodes when their parameter Bundle link changes."""

    if not data_ready():
        return 0
    rebuilt = 0
    try:
        for ng in list(bpy.data.node_groups):
            for node in list(ng.nodes):
                if getattr(node, "bl_idname", "") not in DG_FORMULA_IDNAMES:
                    continue
                param_in = node.inputs.get(PARAMETER_SOCKET)
                linked = param_in is not None and bool(param_in.links)
                if linked != bool(getattr(node, "using_bundle", False)):
                    try:
                        node.rebuild()
                        rebuilt += 1
                    except Exception:
                        traceback.print_exc()
    except Exception:
        pass
    return rebuilt


def sync_all_parameter_nodes() -> int:
    global _PARAMETER_SEEN

    if not data_ready():
        return 0

    count = 0
    try:
        for ng in list(bpy.data.node_groups):
            for node in list(ng.nodes):
                try:
                    if node.bl_idname != PARAMETER_IDNAME:
                        continue
                    count += 1
                    sync_parameter_node(node)
                except Exception:
                    continue
    except Exception:
        traceback.print_exc()
        return count

    cleanup_orphan_parameter_links()
    cleanup_orphan_parameter_unpacks()
    sync_all_dg_formula_nodes()
    _PARAMETER_SEEN = count > 0
    return count


def rebuild_all_dg_nodes() -> int:
    """Refresh internal node_trees of existing DG nodes on file load/enable.

    Because all DG nodes use link- and default-preserving incremental rebuilds,
    this safely upgrades nodes saved in older .blend files (e.g. arrow cone
    junction fix, two-stage RK4 Start Time) without breaking user links.
    """

    if not data_ready():
        return 0
    for k_ng in list(bpy.data.node_groups):
        if k_ng.name.startswith(".DG_Kernel_"):
            try:
                k_ng.nodes.clear()
            except Exception:
                pass
    count = 0
    for node in _iter_nodes_in_groups():
        try:
            bid = getattr(node, "bl_idname", "")
            if not bid.startswith("GeometryNodeDG"):
                continue
            if hasattr(node, "rebuild"):
                node.rebuild()
                count += 1
            elif hasattr(node, "_build"):
                node._build()
                count += 1
        except Exception:
            traceback.print_exc()
    return count


def rebuild_all_latex_nodes() -> int:
    count = 0
    for node in _iter_nodes_in_groups():
        try:
            if node.bl_idname != LATEX_IDNAME:
                continue
            count += 1
            node.rebuild_from_props()
        except Exception:
            traceback.print_exc()
    if count:
        note_latex_node()
    return count


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _sync_globals_if_idle():
    """Sync DG Global Set/Get only when not playing back animation (zero playback overhead)."""
    try:
        screen = getattr(bpy.context, "screen", None)
        if screen is not None and getattr(screen, "is_animation_playing", False):
            return
    except Exception:
        pass
    try:
        from .dg_globals import sync_all_global_nodes

        sync_all_global_nodes(pull_sockets=True)
    except Exception:
        pass


@bpy.app.handlers.persistent
def _depsgraph_update_handler(scene, depsgraph):
    global _LAST_SYNC

    if _SYNCING or not data_ready():
        return
    now = time.monotonic()
    if (now - _LAST_SYNC) < 0.2:
        return
    _LAST_SYNC = now
    try:
        if _LATEX_SEEN or _PARAMETER_SEEN:
            sync_all_latex_nodes()
            sync_all_parameter_nodes()
        else:
            sync_all_dg_formula_nodes()
        _sync_globals_if_idle()
    except Exception:
        traceback.print_exc()


@bpy.app.handlers.persistent
def _load_post_handler(scene, depsgraph=None):
    if not data_ready():
        return
    try:
        ensure_all_target_sockets()
        rebuild_all_latex_nodes()
        rebuild_all_dg_nodes()
        _sync_globals_if_idle()
        sync_all_latex_nodes()
        sync_all_parameter_nodes()
    except Exception:
        traceback.print_exc()


_HANDLERS_REGISTERED = False


def _register_handlers() -> None:
    global _HANDLERS_REGISTERED
    if _HANDLERS_REGISTERED:
        return
    handlers = bpy.app.handlers.depsgraph_update_post
    if _depsgraph_update_handler not in handlers:
        handlers.append(_depsgraph_update_handler)
    load_handlers = bpy.app.handlers.load_post
    if _load_post_handler not in load_handlers:
        load_handlers.append(_load_post_handler)
    _HANDLERS_REGISTERED = True


def _unregister_handlers() -> None:
    global _HANDLERS_REGISTERED
    try:
        bpy.app.handlers.depsgraph_update_post.remove(_depsgraph_update_handler)
    except Exception:
        pass
    try:
        bpy.app.handlers.load_post.remove(_load_post_handler)
    except Exception:
        pass
    _HANDLERS_REGISTERED = False


# ---------------------------------------------------------------------------
# Add menu integration
# ---------------------------------------------------------------------------

_MENU_TARGET = None
_MENU_ENTRIES = []
_FALLBACK_MENU = None


def _draw_fallback_menu(self, context):
    try:
        if context.space_data.tree_type != "GeometryNodeTree":
            return
    except Exception:
        return
    layout = self.layout
    layout.separator()
    for idname, label in (
        (LATEX_IDNAME, "LaTeX to Expression"),
        (PARAMETER_IDNAME, "Parameter"),
    ):
        op = layout.operator("node.add_node", text=label)
        op.type = idname
        op.use_transform = True


def install_menu(latex_class, parameter_class) -> None:
    """Insert both nodes into Node-Booster's Add > NodeBooster > Expressions menu."""

    global _MENU_TARGET, _MENU_ENTRIES, _FALLBACK_MENU

    entries = [
        (latex_class, "LaTeX to Expression"),
        (parameter_class, "Parameter"),
    ]

    try:
        _root, _math, _vec = get_reference()
        menus = importlib.import_module(_root + ".ui.menus")
        target = None
        for cls in getattr(menus, "PROCEDURAL_ADDMENUS", ()):
            if getattr(cls, "bl_label", "") == "Expressions":
                target = cls
                break
        if target is not None and hasattr(target, "children_nodes"):
            for entry in entries:
                if not any(item[0] is entry[0] for item in target.children_nodes):
                    target.children_nodes.append(entry)
            _MENU_TARGET = target
            _MENU_ENTRIES = entries
            return
    except Exception:
        pass

    # Fallback: small entries at the bottom of the global Add menu.
    try:
        bpy.types.NODE_MT_add.append(_draw_fallback_menu)
        _FALLBACK_MENU = _draw_fallback_menu
    except Exception:
        pass


def remove_menu() -> None:
    global _MENU_TARGET, _MENU_ENTRIES, _FALLBACK_MENU

    if _MENU_TARGET is not None and _MENU_ENTRIES:
        try:
            children = getattr(_MENU_TARGET, "children_nodes", None)
            if children is not None:
                classes = {entry[0] for entry in _MENU_ENTRIES}
                _MENU_TARGET.children_nodes = [
                    item for item in children if item[0] not in classes
                ]
        except Exception:
            pass
    if _FALLBACK_MENU is not None:
        try:
            bpy.types.NODE_MT_add.remove(_FALLBACK_MENU)
        except Exception:
            pass
    _MENU_TARGET = None
    _MENU_ENTRIES = []
    _FALLBACK_MENU = None


# ---------------------------------------------------------------------------
# Public lifecycle
# ---------------------------------------------------------------------------


_INIT_TIMER = False


def _deferred_initial_scan():
    """Finish the data-dependent part of registration outside Blender's
    restricted extension-enable context."""

    global _INIT_TIMER

    if not _HANDLERS_REGISTERED:
        _INIT_TIMER = False
        return None
    if not data_ready():
        return 0.1
    try:
        ensure_all_target_sockets()
        rebuild_all_latex_nodes()
        rebuild_all_dg_nodes()
        sync_all_latex_nodes()
        sync_all_parameter_nodes()
    except Exception:
        traceback.print_exc()
    _INIT_TIMER = False
    return None


def register(latex_class, parameter_class) -> None:
    global _LATEX_SEEN, _PARAMETER_SEEN, _INIT_TIMER

    ensure_reference_ready()
    try:
        patch_reference_classes()
        install_menu(latex_class, parameter_class)
        _register_handlers()
        _LATEX_SEEN = True
        _PARAMETER_SEEN = True
        if data_ready():
            _deferred_initial_scan()
        elif not _INIT_TIMER:
            _INIT_TIMER = True
            bpy.app.timers.register(_deferred_initial_scan, first_interval=0.05)
    except Exception:
        unregister()
        raise


def unregister() -> None:
    global _ROOT, _MATH_MODULE, _VEC_MODULE
    global _LATEX_SEEN, _PARAMETER_SEEN, _SYNCING, _LAST_SYNC, _INIT_TIMER

    if _INIT_TIMER:
        try:
            bpy.app.timers.unregister(_deferred_initial_scan)
        except Exception:
            pass
        _INIT_TIMER = False

    _unregister_handlers()
    remove_menu()
    restore_reference_classes()
    try:
        remove_all_bridge_sockets()
    except Exception:
        traceback.print_exc()

    _ROOT = None
    _MATH_MODULE = None
    _VEC_MODULE = None
    _LATEX_SEEN = False
    _PARAMETER_SEEN = False
    _SYNCING = False
    _LAST_SYNC = 0.0
