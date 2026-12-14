# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Cross-Node-Group Global Variables & Shared Closure Fields (DG Global Set / DG Global Get).

Uses a hidden shared provider GeometryNodeTree (``.DGGlobalProvider_<scope_id>``)
referenced natively by ``DG Global Get`` via ``GeometryNodeGroup`` so edits
propagate instantaneously through Blender's C++ depsgraph with zero per-frame
Python polling overhead during animation playback or rendering.
"""

from __future__ import annotations

import uuid

import bpy

from .dg_common import DGCustomGroupBase, GNBuilder


GLOBAL_SET_IDNAME = "GeometryNodeDGGlobalSet"
GLOBAL_GET_IDNAME = "GeometryNodeDGGlobalGet"

VAR_TYPE_ITEMS = [
    ("FLOAT", "Float", "浮点数"),
    ("INT", "Int", "整数"),
    ("BOOL", "Bool", "布尔值"),
    ("VECTOR", "Vector", "三维向量 (如 p0, u0)"),
    ("MATERIAL", "Material", "材质"),
    ("CLOSURE", "Closure (Field/Surface)", "矢量场或参数曲面 Closure"),
]

VAR_TYPE_TO_SOCKET = {
    "FLOAT": "NodeSocketFloat",
    "INT": "NodeSocketInt",
    "BOOL": "NodeSocketBool",
    "VECTOR": "NodeSocketVector",
    "MATERIAL": "NodeSocketMaterial",
    "CLOSURE": "NodeSocketClosure",
}


_SYNCING_GLOBALS = False
_PROVIDER_SIGS: dict[str, tuple] = {}


def _iter_user_geometry_trees():
    for ng in bpy.data.node_groups:
        if getattr(ng, "bl_idname", "") != "GeometryNodeTree":
            continue
        if ng.name.startswith("."):
            continue
        yield ng


def _find_global_set_node(context, node_name: str):
    try:
        tree = context.space_data.edit_tree
    except Exception:
        tree = None
    if tree is not None:
        node = tree.nodes.get(node_name)
        if node is not None and node.bl_idname == GLOBAL_SET_IDNAME:
            return node
    for ng in bpy.data.node_groups:
        node = ng.nodes.get(node_name)
        if node is not None and node.bl_idname == GLOBAL_SET_IDNAME:
            return node
    return None


def _on_global_prop_update(self, context):
    if _SYNCING_GLOBALS:
        return None
    sync_all_global_nodes()
    return None


class DGGlobalVarItem(bpy.types.PropertyGroup):
    var_name: bpy.props.StringProperty(
        name="Name",
        description="全局变量名（如 Field, p0, u0, b）",
        default="var",
        update=_on_global_prop_update,
    )
    var_type: bpy.props.EnumProperty(
        name="Type",
        description="变量类型",
        items=VAR_TYPE_ITEMS,
        default="FLOAT",
        update=_on_global_prop_update,
    )
    val_float: bpy.props.FloatProperty(name="Float", default=1.0, update=_on_global_prop_update)
    val_int: bpy.props.IntProperty(name="Int", default=1, update=_on_global_prop_update)
    val_bool: bpy.props.BoolProperty(name="Bool", default=False, update=_on_global_prop_update)
    val_vector: bpy.props.FloatVectorProperty(
        name="Vector", size=3, default=(0.0, 0.0, 0.0), update=_on_global_prop_update
    )
    val_material: bpy.props.PointerProperty(
        name="Material", type=bpy.types.Material, update=_on_global_prop_update
    )
    socket_id: bpy.props.StringProperty(default="", options={"HIDDEN"})


class DGGlobalTargetGroupItem(bpy.types.PropertyGroup):
    group_name: bpy.props.StringProperty(name="Node Group", default="")
    enabled: bpy.props.BoolProperty(
        name="Enabled",
        description="启用后，该 Node Group 内的 DG Global Get 将接收此全局变量作用域",
        default=False,
        update=_on_global_prop_update,
    )


class DG_OT_GlobalVarAdd(bpy.types.Operator):
    bl_idname = "dg.global_var_add"
    bl_label = "Add Global Variable"
    bl_description = "增加一条全局变量定义"
    bl_options = {"REGISTER", "UNDO"}

    node_name: bpy.props.StringProperty()

    def execute(self, context):
        node = _find_global_set_node(context, self.node_name)
        if node is None:
            return {"CANCELLED"}
        item = node.variables.add()
        item.var_name = f"var_{len(node.variables)}"
        sync_all_global_nodes()
        return {"FINISHED"}


class DG_OT_GlobalVarRemove(bpy.types.Operator):
    bl_idname = "dg.global_var_remove"
    bl_label = "Remove Global Variable"
    bl_description = "删除最后一条全局变量定义"
    bl_options = {"REGISTER", "UNDO"}

    node_name: bpy.props.StringProperty()

    def execute(self, context):
        node = _find_global_set_node(context, self.node_name)
        if node is None:
            return {"CANCELLED"}
        if len(node.variables) > 0:
            node.variables.remove(len(node.variables) - 1)
            sync_all_global_nodes()
        return {"FINISHED"}


class DG_OT_GlobalRefreshGroups(bpy.types.Operator):
    bl_idname = "dg.global_refresh_groups"
    bl_label = "Refresh Node Groups"
    bl_description = "刷新当前工程中的几何节点组列表"
    bl_options = {"REGISTER", "UNDO"}

    node_name: bpy.props.StringProperty()

    def execute(self, context):
        node = _find_global_set_node(context, self.node_name)
        if node is None:
            return {"CANCELLED"}
        node.refresh_target_groups()
        sync_all_global_nodes()
        return {"FINISHED"}


class NODEBOOSTER_NG_GN_DGGlobalSet(bpy.types.GeometryNode):
    bl_idname = GLOBAL_SET_IDNAME
    bl_label = "DG Global Set"
    bl_description = (
        "定义跨 Node Group 共享的全局变量与 Closure 场（支持 All / Selected Node Groups 作用域隔离）。\n"
        "底层采用共享隐藏 Provider 节点树，动画播放与渲染期间零 Python 性能开销。"
    )
    bl_icon = "WORLD"
    bl_width_default = 280
    tree_type = "GeometryNodeTree"

    scope_id: bpy.props.StringProperty(default="", options={"HIDDEN"})
    scope_mode: bpy.props.EnumProperty(
        name="Scope Mode",
        description="控制本节点定义的全局变量对哪些 GeometryNodeTree 生效",
        items=[
            ("ALL", "All Node Groups", "对当前工程中所有 GeometryNodeTree 生效"),
            ("SELECTED", "Selected Node Groups", "仅对下方勾选的指定 GeometryNodeTree 生效"),
        ],
        default="ALL",
        update=_on_global_prop_update,
    )
    variables: bpy.props.CollectionProperty(type=DGGlobalVarItem)
    target_groups: bpy.props.CollectionProperty(type=DGGlobalTargetGroupItem)

    @classmethod
    def poll(cls, context):
        return True

    def init(self, context):
        self.width = 280
        if not self.scope_id:
            self.scope_id = uuid.uuid4().hex[:8]
        self.refresh_target_groups()
        if len(self.variables) == 0:
            v1 = self.variables.add()
            v1.var_name = "Field"
            v1.var_type = "CLOSURE"
            v2 = self.variables.add()
            v2.var_name = "p0"
            v2.var_type = "VECTOR"
        sync_all_global_nodes()
        return None

    def copy(self, node):
        self.scope_id = uuid.uuid4().hex[:8]
        sync_all_global_nodes()
        return None

    def free(self):
        try:
            prov = bpy.data.node_groups.get(self.provider_tree_name())
            if prov is not None and prov.users <= 1:
                bpy.data.node_groups.remove(prov)
        except Exception:
            pass
        return None

    def draw_label(self):
        return self.label or "DG Global Set"

    def provider_tree_name(self) -> str:
        if not self.scope_id:
            self.scope_id = uuid.uuid4().hex[:8]
        return f".DGGlobalProvider_{self.scope_id}"

    def refresh_target_groups(self):
        existing = {it.group_name: it.enabled for it in self.target_groups}
        names = sorted(ng.name for ng in _iter_user_geometry_trees())
        self.target_groups.clear()
        for nm in names:
            entry = self.target_groups.add()
            entry.group_name = nm
            entry.enabled = existing.get(nm, False)

    def applies_to_tree(self, tree_name: str) -> bool:
        if not tree_name:
            return False
        if self.scope_mode == "ALL":
            return True
        return any(it.enabled and it.group_name == tree_name for it in self.target_groups)

    def _find_input_socket(self, identifier: str):
        if not identifier:
            return None
        for s in self.inputs:
            if s.identifier == identifier:
                return s
        return None

    def sync_sockets(self):
        """Ensure one input socket per variable (for linking Closure or inline editing)."""

        referenced = set()
        for idx, item in enumerate(self.variables):
            vname = (item.var_name or "").strip() or f"var_{idx + 1}"
            expected_type = VAR_TYPE_TO_SOCKET.get(item.var_type, "NodeSocketFloat")
            sock = self._find_input_socket(item.socket_id)
            if sock is None or getattr(sock, "bl_idname", "") != expected_type:
                if sock is not None:
                    try:
                        self.inputs.remove(sock)
                    except Exception:
                        pass
                try:
                    sock = self.inputs.new(expected_type, vname)
                except Exception:
                    continue
                item.socket_id = sock.identifier
            if sock.name != vname:
                try:
                    sock.name = vname
                except Exception:
                    pass
            # Sync non-linked socket defaults bidirectionally from item -> socket
            if not sock.links and item.var_type != "CLOSURE":
                try:
                    if item.var_type == "FLOAT" and abs(float(sock.default_value) - float(item.val_float)) > 1e-9:
                        sock.default_value = float(item.val_float)
                    elif item.var_type == "INT" and int(sock.default_value) != int(item.val_int):
                        sock.default_value = int(item.val_int)
                    elif item.var_type == "BOOL" and bool(sock.default_value) != bool(item.val_bool):
                        sock.default_value = bool(item.val_bool)
                    elif item.var_type == "VECTOR":
                        cur = tuple(sock.default_value)
                        tgt = tuple(item.val_vector)
                        if any(abs(a - b) > 1e-9 for a, b in zip(cur, tgt)):
                            sock.default_value = tgt
                    elif item.var_type == "MATERIAL" and sock.default_value != item.val_material:
                        sock.default_value = item.val_material
                except Exception:
                    pass
            referenced.add(sock.identifier)

        for s in list(self.inputs):
            if s.identifier not in referenced:
                try:
                    self.inputs.remove(s)
                except Exception:
                    pass

    def pull_socket_values(self):
        """Sync inline edits on unlinked sockets back into the variable items."""

        for item in self.variables:
            sock = self._find_input_socket(item.socket_id)
            if sock is None or sock.links or item.var_type == "CLOSURE":
                continue
            try:
                if item.var_type == "FLOAT" and abs(float(item.val_float) - float(sock.default_value)) > 1e-9:
                    item.val_float = float(sock.default_value)
                elif item.var_type == "INT" and int(item.val_int) != int(sock.default_value):
                    item.val_int = int(sock.default_value)
                elif item.var_type == "BOOL" and bool(item.val_bool) != bool(sock.default_value):
                    item.val_bool = bool(sock.default_value)
                elif item.var_type == "VECTOR":
                    cur = tuple(item.val_vector)
                    sv = tuple(sock.default_value)
                    if any(abs(a - b) > 1e-9 for a, b in zip(cur, sv)):
                        item.val_vector = sv
                elif item.var_type == "MATERIAL" and item.val_material != sock.default_value:
                    item.val_material = sock.default_value
            except Exception:
                continue

    def _provider_signature(self) -> tuple:
        entries = []
        for item in self.variables:
            nm = (item.var_name or "").strip()
            if not nm:
                continue
            sock = self._find_input_socket(item.socket_id)
            vt = item.var_type
            if vt == "FLOAT":
                val = round(float(item.val_float), 7)
            elif vt == "INT":
                val = int(item.val_int)
            elif vt == "BOOL":
                val = bool(item.val_bool)
            elif vt == "VECTOR":
                val = tuple(round(float(c), 7) for c in item.val_vector)
            elif vt == "MATERIAL":
                val = item.val_material.name if item.val_material else ""
            elif vt == "CLOSURE":
                if sock is not None and sock.links:
                    fn = sock.links[0].from_node
                    fs = sock.links[0].from_socket
                    nt = getattr(fn, "node_tree", None)
                    in_vals = tuple(
                        (
                            s.name,
                            tuple(s.default_value)
                            if hasattr(s.default_value, "__len__") and not isinstance(s.default_value, str)
                            else s.default_value,
                        )
                        for s in fn.inputs
                        if hasattr(s, "default_value")
                    )
                    val = (nt.name if nt else "", fs.name, in_vals)
                else:
                    val = None
            else:
                val = None
            entries.append((nm, vt, val))
        scope = (
            self.scope_mode,
            tuple((it.group_name, bool(it.enabled)) for it in self.target_groups),
        )
        return (scope, tuple(entries))

    def sync_provider_tree(self, force: bool = False):
        """Build/update the hidden shared ``.DGGlobalProvider_<scope_id>`` node tree."""

        self.sync_sockets()
        pname = self.provider_tree_name()
        sig = self._provider_signature()
        prov = bpy.data.node_groups.get(pname)
        if not force and prov is not None and _PROVIDER_SIGS.get(pname) == sig:
            return prov, False
        if prov is None:
            prov = bpy.data.node_groups.new(pname, "GeometryNodeTree")
            prov.use_fake_user = False

        b = GNBuilder(prov)
        b.begin_rebuild(None)

        # Deduplicate names (later overrides earlier)
        ordered: list[tuple[str, DGGlobalVarItem]] = []
        seen: dict[str, int] = {}
        for item in self.variables:
            nm = (item.var_name or "").strip()
            if not nm:
                continue
            if nm in seen:
                ordered[seen[nm]] = (nm, item)
            else:
                seen[nm] = len(ordered)
                ordered.append((nm, item))

        for nm, item in ordered:
            b.add_output(nm, VAR_TYPE_TO_SOCKET.get(item.var_type, "NodeSocketFloat"))

        out_nod = b.new("NodeGroupOutput", "Group Output", (420, 0))

        for row_idx, (nm, item) in enumerate(ordered):
            y = -row_idx * 140
            sock = self._find_input_socket(item.socket_id)
            vt = item.var_type

            if vt == "FLOAT":
                n = b.new("ShaderNodeValue", f"Val_{nm}", (0, y))
                n.outputs[0].default_value = float(item.val_float)
                b.link(n.outputs[0], out_nod.inputs[nm])
            elif vt == "INT":
                n = b.new("FunctionNodeInputInt", f"Int_{nm}", (0, y))
                n.integer = int(item.val_int)
                b.link(n.outputs[0], out_nod.inputs[nm])
            elif vt == "BOOL":
                n = b.new("FunctionNodeInputBool", f"Bool_{nm}", (0, y))
                n.boolean = bool(item.val_bool)
                b.link(n.outputs[0], out_nod.inputs[nm])
            elif vt == "VECTOR":
                n = b.new("ShaderNodeCombineXYZ", f"Vec_{nm}", (0, y))
                n.inputs["X"].default_value = float(item.val_vector[0])
                n.inputs["Y"].default_value = float(item.val_vector[1])
                n.inputs["Z"].default_value = float(item.val_vector[2])
                b.link(n.outputs["Vector"], out_nod.inputs[nm])
            elif vt == "MATERIAL":
                try:
                    n = b.new("GeometryNodeInputMaterial", f"Mat_{nm}", (0, y))
                    n.material = item.val_material
                    b.link(n.outputs[0], out_nod.inputs[nm])
                except Exception:
                    out_nod.inputs[nm].default_value = item.val_material
            elif vt == "CLOSURE":
                # Reference upstream CustomGroup/Group node's internal tree directly in provider!
                if sock is not None and sock.links:
                    from_node = sock.links[0].from_node
                    from_sock = sock.links[0].from_socket
                    src_tree = getattr(from_node, "node_tree", None)
                    if src_tree is not None:
                        grp = b.new("GeometryNodeGroup", f"Closure_{nm}", (0, y))
                        grp.node_tree = src_tree
                        # Copy scalar/vector/material input defaults from upstream formula node
                        for s_in in from_node.inputs:
                            dst_in = grp.inputs.get(s_in.name)
                            if dst_in is not None and hasattr(s_in, "default_value") and hasattr(dst_in, "default_value"):
                                try:
                                    dst_in.default_value = s_in.default_value
                                except Exception:
                                    pass
                        src_out = grp.outputs.get(from_sock.name) or (grp.outputs[0] if grp.outputs else None)
                        if src_out is not None:
                            b.link(src_out, out_nod.inputs[nm])

        b.end_rebuild(None)
        _PROVIDER_SIGS[pname] = sig
        prov.update_tag()
        return prov, True

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        row = col.row(align=True)
        row.prop(self, "scope_mode", text="")
        btns = row.row(align=True)
        btns.scale_x = 0.55
        op = btns.operator("dg.global_var_add", text="+")
        op.node_name = self.name
        op = btns.operator("dg.global_var_remove", text="-")
        op.node_name = self.name

        if self.scope_mode == "SELECTED":
            box = col.box()
            hdr = box.row(align=True)
            hdr.label(text="Target Node Groups")
            rop = hdr.operator("dg.global_refresh_groups", text="", icon="FILE_REFRESH")
            rop.node_name = self.name
            for it in self.target_groups:
                box.prop(it, "enabled", text=it.group_name)

        if len(self.variables) > 0:
            col.separator(factor=0.3)
            for item in self.variables:
                vrow = col.row(align=True)
                nf = vrow.row(align=True)
                nf.scale_x = 0.55
                nf.prop(item, "var_name", text="")
                vrow.prop(item, "var_type", text="")
        return None


class NODEBOOSTER_NG_GN_DGGlobalGet(DGCustomGroupBase):
    bl_idname = GLOBAL_GET_IDNAME
    bl_label = "DG Global Get"
    bl_description = (
        "读取当前 Node Group 命中的所有 DG Global Set 全局变量与 Closure 场。\n"
        "自动增量更新输出端口不断线，播放与渲染期间零 Python 开销。"
    )
    bl_icon = "IMPORT"
    bl_width_default = 220

    conflict_warning: bpy.props.StringProperty(default="", options={"HIDDEN"})

    def init(self, context):
        self.width = 220
        self.sync_from_globals()
        return None

    def draw_label(self):
        return self.label or "DG Global Get"

    def sync_from_globals(self):
        ng = self._ensure_tree("DGGlobalGet")
        parent_tree = getattr(self, "id_data", None)
        parent_name = getattr(parent_tree, "name", "") if parent_tree is not None else ""

        # Discover all DG Global Set nodes that apply to this parent tree
        providers: list[tuple[NODEBOOSTER_NG_GN_DGGlobalSet, bpy.types.NodeTree]] = []
        for g in bpy.data.node_groups:
            if g.name.startswith("."):
                continue
            for n in g.nodes:
                if getattr(n, "bl_idname", "") != GLOBAL_SET_IDNAME:
                    continue
                if n.applies_to_tree(parent_name):
                    prov = bpy.data.node_groups.get(n.provider_tree_name())
                    if prov is not None:
                        providers.append((n, prov))

        b = GNBuilder(ng)
        b.begin_rebuild(self)

        # Collect outputs across all matching providers and detect name conflicts
        var_sources: dict[str, tuple[str, bpy.types.NodeTree]] = {}
        conflicts: list[str] = []
        for set_node, prov in providers:
            for it in prov.interface.items_tree:
                if getattr(it, "in_out", "") != "OUTPUT" or not hasattr(it, "socket_type"):
                    continue
                if it.name in var_sources:
                    conflicts.append(it.name)
                var_sources[it.name] = (it.socket_type, prov)

        self.conflict_warning = (
            f"同名变量冲突: {', '.join(sorted(set(conflicts)))}" if conflicts else ""
        )

        for vname, (stype, _prov) in var_sources.items():
            b.add_output(vname, stype)

        out_nod = b.new("NodeGroupOutput", "Group Output", (360, 0))

        # Instantiate each referenced provider tree once and forward its outputs
        prov_nodes: dict[str, bpy.types.Node] = {}
        for idx, (_set_node, prov) in enumerate(providers):
            if prov.name in prov_nodes:
                continue
            grp = b.new("GeometryNodeGroup", f"Prov_{idx}", (-120, -idx * 160))
            grp.node_tree = prov
            prov_nodes[prov.name] = grp

        for vname, (_stype, prov) in var_sources.items():
            grp = prov_nodes.get(prov.name)
            if grp is not None and vname in grp.outputs and vname in out_nod.inputs:
                b.link(grp.outputs[vname], out_nod.inputs[vname])

        b.end_rebuild(self)
        return None

    def draw_buttons(self, context, layout):
        if self.conflict_warning:
            row = layout.row()
            row.alert = True
            row.label(text=self.conflict_warning, icon="ERROR")
        elif len(self.outputs) == 0:
            layout.label(text="No active Global Set", icon="INFO")
        return None


def sync_all_global_nodes(force: bool = False, pull_sockets: bool = False) -> int:
    """Sync all DG Global Set providers and refresh all DG Global Get nodes when dirty."""

    global _SYNCING_GLOBALS
    if _SYNCING_GLOBALS:
        return 0
    _SYNCING_GLOBALS = True
    count = 0
    any_changed = force
    try:
        # Pass 1: sync all Global Set provider trees
        for ng in list(bpy.data.node_groups):
            if ng.name.startswith("."):
                continue
            for n in list(ng.nodes):
                if getattr(n, "bl_idname", "") == GLOBAL_SET_IDNAME:
                    try:
                        if pull_sockets:
                            n.pull_socket_values()
                        _prov, changed = n.sync_provider_tree(force=force)
                        if changed:
                            any_changed = True
                        count += 1
                    except Exception:
                        pass

        # Pass 2: sync all Global Get nodes only if any provider changed (or forced)
        if any_changed:
            for ng in list(bpy.data.node_groups):
                if ng.name.startswith("."):
                    continue
                for n in list(ng.nodes):
                    if getattr(n, "bl_idname", "") == GLOBAL_GET_IDNAME:
                        try:
                            n.sync_from_globals()
                            count += 1
                        except Exception:
                            pass
    finally:
        _SYNCING_GLOBALS = False
    return count


GLOBALS_CLASSES = (
    DGGlobalVarItem,
    DGGlobalTargetGroupItem,
    DG_OT_GlobalVarAdd,
    DG_OT_GlobalVarRemove,
    DG_OT_GlobalRefreshGroups,
    NODEBOOSTER_NG_GN_DGGlobalSet,
    NODEBOOSTER_NG_GN_DGGlobalGet,
)
