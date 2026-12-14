# SPDX-FileCopyrightText: 2026 LaTeX to Expression contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The Geometry Nodes ``LaTeX to Expression`` node."""

from __future__ import annotations

import textwrap

import bpy

from .latex_parser import LatexError, parse_latex, parse_vector_formulas


LATEX_IDNAME = "GeometryNodeNodeBoosterLaTeXExpression"
PARAMETER_IDNAME = "GeometryNodeNodeBoosterParameter"
EXPRESSION_SOCKET = "expression"
PARAMETER_SOCKET = "parameter"
DEFAULT_PLACEHOLDER = r"A\sin(kt-\frac{2\pi x}{\lambda})"
NUMERIC_SOCKET_TYPES = {"VALUE", "INT", "BOOLEAN"}
COMBINE_BUNDLE_NODE = "Combine Bundle"
JOIN_BUNDLE_NODE = "Join Bundle"


def _socket_by_name(sockets, name: str):
    for socket in sockets:
        if socket.name == name:
            return socket
    return None


def _wrap_text(text: str, width: int = 42) -> list[str]:
    lines: list[str] = []
    for raw_line in (text or "").splitlines() or [""]:
        if not raw_line:
            lines.append("")
            continue
        lines.extend(
            textwrap.wrap(
                raw_line,
                width=width,
                break_long_words=True,
                break_on_hyphens=False,
                replace_whitespace=False,
            )
            or [""]
        )
    return lines


def _draw_wrapped(layout, text: str, alert: bool = False, active: bool = True, width: int = 42):
    col = layout.column(align=True)
    col.alert = alert
    col.active = active
    for line in _wrap_text(text, width=width):
        col.label(text=line)


class NODEBOOSTER_NG_GN_LaTeXExpression(bpy.types.GeometryNode):
    bl_idname = LATEX_IDNAME
    bl_label = "LaTeX to Expression"
    bl_description = (
        "把 LaTeX 数学公式转换为 Node-Booster 表达式。\n"
        "• Math Expression 标签页输入单条公式，Vector Expression 标签页输入 x/y/z 三条公式。\n"
        "• 支持 \\frac、\\sqrt、\\sin 等函数、希腊字母、隐式乘法与上下标。\n"
        "• 输出 expression 字符串，可直接连接到 Math Expression / Vector Expression 的 latex 输入。\n"
        "• 连接后目标节点会自动填入表达式并创建 A、k、t、x 等参数端口。"
    )
    bl_icon = "NODETREE"
    bl_width_default = 320
    tree_type = "GeometryNodeTree"
    nb_menu_path = ["NodeBooster", "Expressions", "LaTeX to Expression"]
    auto_upd_flags = {"NONE"}

    mode: bpy.props.EnumProperty(
        name="Mode",
        description="选择输出给哪种参考节点",
        items=[
            ("MATH", "Math Expression", "单个标量公式，连接到 Math Expression"),
            ("VECTOR", "Vector Expression", "x / y / z 三条公式，连接到 Vector Expression"),
        ],
        default="MATH",
        update=lambda self, context: self.rebuild(context),
    )

    latex_math: bpy.props.StringProperty(
        name="LaTeX",
        description="输入 LaTeX 数学表达式",
        default="",
        update=lambda self, context: self.rebuild(context),
    )
    latex_x: bpy.props.StringProperty(
        name="X",
        description="Vector 模式的 X 分量",
        default="",
        update=lambda self, context: self.rebuild(context),
    )
    latex_y: bpy.props.StringProperty(
        name="Y",
        description="Vector 模式的 Y 分量",
        default="",
        update=lambda self, context: self.rebuild(context),
    )
    latex_z: bpy.props.StringProperty(
        name="Z",
        description="Vector 模式的 Z 分量",
        default="",
        update=lambda self, context: self.rebuild(context),
    )

    # Cached, read-only presentation data.  They are saved with the node so a
    # file re-opens with a useful preview before the first depsgraph update.
    rendered_text: bpy.props.StringProperty(default="", options={"HIDDEN"})
    plain_text: bpy.props.StringProperty(
        name="Output Expression",
        description="实际发送给 Node-Booster 的表达式",
        default="",
    )
    param_names_text: bpy.props.StringProperty(default="", options={"HIDDEN"})
    params_text: bpy.props.StringProperty(default="", options={"HIDDEN"})
    status_text: bpy.props.StringProperty(default="", options={"HIDDEN"})
    error_message: bpy.props.StringProperty(default="", options={"HIDDEN"})
    warning_message: bpy.props.StringProperty(default="", options={"HIDDEN"})
    link_warning: bpy.props.StringProperty(default="", options={"HIDDEN"})

    _rebuilding = False

    @classmethod
    def poll(cls, context):
        return True

    def init(self, context):
        self.width = 320
        if _socket_by_name(self.outputs, EXPRESSION_SOCKET) is None:
            self.outputs.new("NodeSocketString", EXPRESSION_SOCKET)
        try:
            from . import bridge

            bridge.note_latex_node()
        except Exception:
            pass
        self.rebuild(context)
        return None

    def draw_label(self):
        if self.label == "":
            return "LaTeX to Expression"
        return self.label

    # ------------------------------------------------------------------
    # Evaluation
    # ------------------------------------------------------------------
    def rebuild_from_props(self, context=None):
        self.rebuild(context)

    def rebuild(self, context=None):
        if self._rebuilding:
            return None
        self._rebuilding = True
        try:
            self._rebuild_impl(context)
        finally:
            self._rebuilding = False
        return None

    def _rebuild_impl(self, context=None):
        self.error_message = ""
        self.warning_message = ""
        self.link_warning = ""

        if self.mode == "MATH":
            source = self.latex_math or ""
            if not source.strip():
                self._reset_preview()
                self._set_output("")
                return None
            try:
                result = parse_latex(source)
            except LatexError as exc:
                self._reset_preview()
                self.error_message = str(exc)
                self._set_output("")
                self._tag_redraw(context)
                return None
            except Exception as exc:
                self._reset_preview()
                self.error_message = f"内部错误：{type(exc).__name__}: {exc}"
                self._set_output("")
                self._tag_redraw(context)
                return None
        else:
            sources = (self.latex_x or "", self.latex_y or "", self.latex_z or "")
            if not any(source.strip() for source in sources):
                self._reset_preview()
                self._set_output("")
                return None
            try:
                result = parse_vector_formulas(*sources)
            except LatexError as exc:
                self._reset_preview()
                self.error_message = str(exc)
                self._set_output("")
                self._tag_redraw(context)
                return None
            except Exception as exc:
                self._reset_preview()
                self.error_message = f"内部错误：{type(exc).__name__}: {exc}"
                self._set_output("")
                self._tag_redraw(context)
                return None

        self.rendered_text = result.pretty
        self.plain_text = result.expression
        self.param_names_text = ",".join(result.variables)

        parts = []
        if result.variable_displays:
            labels = []
            for name, display in result.variable_displays:
                labels.append(display if display == name else f"{display} ({name})")
            parts.append("参数  " + "  ".join(labels))
        if result.constants:
            parts.append("常量  " + "  ".join(result.constants))
        if result.functions:
            parts.append("函数  " + "  ".join(result.functions))
        self.params_text = "    ".join(parts)

        counts = []
        if result.variables:
            counts.append(f"{len(result.variables)} 个参数")
        if result.functions:
            counts.append(f"{len(result.functions)} 个函数")
        if result.constants:
            counts.append(f"{len(result.constants)} 个常量")
        self.status_text = " · ".join(counts) if counts else "无可识别元素"
        self.warning_message = "\n".join(result.warnings)

        self._set_output(result.expression)
        self.sync_links()
        self._tag_redraw(context)
        return None

    def _reset_preview(self):
        self.rendered_text = ""
        self.plain_text = ""
        self.param_names_text = ""
        self.params_text = ""
        self.status_text = ""

    def _set_output(self, expression: str):
        resource = _socket_by_name(self.outputs, EXPRESSION_SOCKET)
        if resource is None:
            return
        try:
            if resource.default_value != expression:
                resource.default_value = expression
        except Exception:
            pass

    def _tag_redraw(self, context):
        try:
            if context is not None and context.area is not None:
                context.area.tag_redraw()
        except Exception:
            pass

    def sync_links(self):
        try:
            from . import bridge

            bridge.sync_latex_node(self)
        except Exception as exc:
            self.link_warning = f"同步到目标节点失败：{type(exc).__name__}: {exc}"
        return None

    # ------------------------------------------------------------------
    # Node UI
    # ------------------------------------------------------------------
    def draw_buttons(self, context, layout):
        layout.use_property_split = False
        col = layout.column(align=True)

        row = col.row(align=True)
        row.scale_y = 1.45
        row.prop(self, "mode", expand=True)

        col.separator(factor=0.55)

        has_error = bool(self.error_message)
        if self.mode == "MATH":
            field = col.row(align=True)
            field.alert = has_error
            field.prop(
                self,
                "latex_math",
                text="",
                placeholder=DEFAULT_PLACEHOLDER,
            )
        else:
            for axis, prop_name in (("x", "latex_x"), ("y", "latex_y"), ("z", "latex_z")):
                row = col.row(align=True)
                label = row.row(align=True)
                label.scale_x = 0.28
                label.label(text=f"{axis} =")
                field = row.row(align=True)
                field.alert = has_error
                field.prop(self, prop_name, text="", placeholder=DEFAULT_PLACEHOLDER)

        col.separator(factor=0.5)
        self._draw_preview(col)
        self._draw_messages(col)
        layout.separator(factor=0.75)
        return None

    def _draw_preview(self, layout):
        box = layout.box()
        box.scale_y = 0.92

        if self.rendered_text:
            for line in _wrap_text(self.rendered_text, width=44):
                box.label(text=line)
        else:
            box.label(text="—")

        if self.plain_text:
            box.separator(factor=0.45)
            row = box.row(align=True)
            row.enabled = False
            row.prop(self, "plain_text", text="", icon="FORWARD")

        if self.params_text:
            layout.separator(factor=0.35)
            col = layout.column(align=True)
            col.scale_y = 0.82
            for line in _wrap_text(self.params_text, width=44):
                col.label(text=line)

        if self.status_text:
            row = layout.row()
            row.scale_y = 0.78
            row.label(text=self.status_text, icon="INFO")
        return None

    def _draw_messages(self, layout):
        if self.error_message:
            layout.separator(factor=0.5)
            _draw_wrapped(layout, self.error_message, alert=True, active=True, width=42)
        if self.warning_message:
            layout.separator(factor=0.35)
            _draw_wrapped(layout, self.warning_message, alert=False, active=True, width=42)
        if self.link_warning:
            layout.separator(factor=0.35)
            _draw_wrapped(layout, self.link_warning, alert=False, active=True, width=42)
        return None

    def draw_panel(self, layout, context):
        header, panel = layout.panel("latex_params_panelid", default_closed=False)
        header.label(text="Parameters")
        if panel:
            row = panel.row(align=True)
            row.scale_y = 1.25
            row.prop(self, "mode", expand=True)

            panel.separator(factor=0.5)
            if self.mode == "MATH":
                row = panel.row(align=True)
                row.alert = bool(self.error_message)
                row.prop(self, "latex_math", text="LaTeX", placeholder=DEFAULT_PLACEHOLDER)
            else:
                for axis, prop_name in (("X", "latex_x"), ("Y", "latex_y"), ("Z", "latex_z")):
                    row = panel.row(align=True)
                    row.alert = bool(self.error_message)
                    row.prop(self, prop_name, text=axis, placeholder=DEFAULT_PLACEHOLDER)

            if self.error_message:
                _draw_wrapped(panel, self.error_message, alert=True, width=48)

        header, panel = layout.panel("latex_preview_panelid", default_closed=False)
        header.label(text="Preview")
        if panel:
            col = panel.column(align=True)
            if self.rendered_text:
                for line in _wrap_text(self.rendered_text, width=48):
                    col.label(text=line)
            else:
                col.label(text="—")

            if self.plain_text:
                row = col.row(align=True)
                row.enabled = False
                row.prop(self, "plain_text", text="Output")

            if self.params_text:
                col.separator(factor=0.35)
                _draw_wrapped(panel, self.params_text, width=48)
            if self.status_text:
                row = col.row()
                row.scale_y = 0.78
                row.label(text=self.status_text, icon="INFO")
            if self.warning_message:
                _draw_wrapped(panel, self.warning_message, width=48)
            if self.link_warning:
                _draw_wrapped(panel, self.link_warning, width=48)

        header, panel = layout.panel("latex_doc_panelid", default_closed=True)
        header.label(text="Documentation")
        if panel:
            _draw_wrapped(panel, self.bl_description, width=52)
        return None


# ---------------------------------------------------------------------------
# Parameter node
# ---------------------------------------------------------------------------


def _on_parameter_item_update(self, context):
    """Refresh the owning Parameter node as the user edits a cell."""

    try:
        from . import bridge

        bridge.note_parameter_node()
        bridge.sync_parameter_item(self)
    except Exception:
        pass
    return None


class NODEBOOSTER_PG_ParameterItem(bpy.types.PropertyGroup):
    param_name: bpy.props.StringProperty(
        name="Name",
        description="参数名，例如 x / y / z",
        default="",
        update=_on_parameter_item_update,
    )
    value: bpy.props.FloatProperty(
        name="Value",
        description="参数值（未连接输入接口时使用）",
        default=0.0,
        update=_on_parameter_item_update,
    )
    socket_id: bpy.props.StringProperty(
        description="internal: identifier of this row's float input socket",
        default="",
        options={"HIDDEN"},
    )


def _find_parameter_node(context, node_name: str):
    try:
        tree = context.space_data.edit_tree
    except Exception:
        tree = None
    if tree is not None:
        node = tree.nodes.get(node_name)
        if node is not None and node.bl_idname == PARAMETER_IDNAME:
            return node
    for node_group in bpy.data.node_groups:
        node = node_group.nodes.get(node_name)
        if node is not None and node.bl_idname == PARAMETER_IDNAME:
            return node
    return None


class NODEBOOSTER_OT_ParameterAdd(bpy.types.Operator):
    bl_idname = "latex_expression.parameter_add"
    bl_label = "Add Parameter Row"
    bl_description = "在 Parameter 表格末尾增加一行"
    bl_options = {"REGISTER", "UNDO"}

    node_name: bpy.props.StringProperty()

    def execute(self, context):
        node = _find_parameter_node(context, self.node_name)
        if node is None:
            return {"CANCELLED"}
        node.add_row()
        return {"FINISHED"}


class NODEBOOSTER_OT_ParameterRemove(bpy.types.Operator):
    bl_idname = "latex_expression.parameter_remove"
    bl_label = "Remove Parameter Row"
    bl_description = "删除 Parameter 表格最后一行"
    bl_options = {"REGISTER", "UNDO"}

    node_name: bpy.props.StringProperty()

    def execute(self, context):
        node = _find_parameter_node(context, self.node_name)
        if node is None:
            return {"CANCELLED"}
        node.remove_last_row()
        return {"FINISHED"}


def _resolve_upstream_from_socket(from_node, from_socket):
    """Follow NodeReroute chains upstream and return (node, output_socket)."""

    visited = set()
    node = from_node
    socket = from_socket
    while node is not None and getattr(node, "bl_idname", "") == "NodeReroute":
        ptr = node.as_pointer()
        if ptr in visited:
            return None, None
        visited.add(ptr)
        if not node.inputs or not node.inputs[0].links:
            return node, socket
        link = node.inputs[0].links[0]
        node = link.from_node
        socket = link.from_socket
    return node, socket


def _resolve_upstream_socket(input_socket):
    """Return the upstream (node, output_socket) connected to *input_socket*."""

    if input_socket is None or not input_socket.links:
        return None, None
    link = input_socket.links[0]
    return _resolve_upstream_from_socket(link.from_node, link.from_socket)


def is_numeric_link(link) -> bool:
    """Return True if *link* carries a numeric (Float/Int/Bool) value."""

    if link is None:
        return False
    node, socket = _resolve_upstream_from_socket(link.from_node, link.from_socket)
    if socket is None:
        return False
    return getattr(socket, "type", "") in NUMERIC_SOCKET_TYPES


def is_numeric_source_socket(input_socket) -> bool:
    """Return True if *input_socket* is linked to a numeric output."""

    if input_socket is None or not input_socket.links:
        return False
    return is_numeric_link(input_socket.links[0])


def read_static_numeric_value(input_socket) -> tuple[bool, float]:
    """Read a static numeric value from a connected input socket if possible.

    Returns ``(True, float_value)`` for static constant nodes such as
    ``ShaderNodeValue``, ``FunctionNodeInputInt``, and
    ``FunctionNodeInputBool`` (including through ``NodeReroute``).
    Returns ``(False, 0.0)`` for dynamic nodes whose evaluated value cannot
    be read from Python.
    """

    node, socket = _resolve_upstream_socket(input_socket)
    if node is None or socket is None:
        return False, 0.0
    bl_idname = getattr(node, "bl_idname", "")
    try:
        if bl_idname == "ShaderNodeValue":
            return True, float(socket.default_value)
        if bl_idname == "FunctionNodeInputInt":
            return True, float(node.integer)
        if bl_idname == "FunctionNodeInputBool":
            return True, float(int(node.boolean))
    except Exception:
        return False, 0.0
    return False, 0.0


class NODEBOOSTER_NG_GN_Parameter(bpy.types.GeometryNodeCustomGroup):
    bl_idname = PARAMETER_IDNAME
    bl_label = "Parameter"
    bl_description = (
        "参数打包节点（基于 Blender 5.3 Bundle）。\n"
        "• 按 + / - 增加或删除参数行，上方直接编辑各行参数名（接入后置灰不可编辑）。\n"
        "• 下方每行为原生 Float 输入接口，支持 Separate XYZ、Position 等场/数值直接连接，未连接时可直接填写数值。\n"
        "• 所有参数打包为唯一一条 parameter (Bundle) 输出，连接到 Math Expression / Vector Expression 的 parameter 输入即可自动按名称匹配传入。"
    )
    bl_icon = "NODETREE"
    bl_width_default = 260
    tree_type = "GeometryNodeTree"
    nb_menu_path = ["NodeBooster", "Expressions", "Parameter"]
    auto_upd_flags = {"NONE"}

    parameters: bpy.props.CollectionProperty(type=NODEBOOSTER_PG_ParameterItem)
    override_mode: bpy.props.EnumProperty(
        name="Override Mode",
        description="串联上游 Parameter 时，出现同名参数的覆盖规则",
        items=[
            ("LOCAL", "本地优先", "同名参数时，当前 Parameter 覆盖上游 Parameter"),
            ("UPSTREAM", "上游优先", "同名参数时，上游 Parameter 覆盖当前 Parameter"),
        ],
        default="LOCAL",
        update=lambda self, context: self.push(),
    )
    _pulling = False

    @classmethod
    def poll(cls, context):
        return True

    def _ensure_node_tree(self):
        ng = getattr(self, "node_tree", None)
        if ng is None:
            ng = bpy.data.node_groups.new(f".LaTeXParam_{self.name or 'Node'}", "GeometryNodeTree")
            ng.use_fake_user = False
            self.node_tree = ng

        in_nod = ng.nodes.get("Group Input") or next(
            (n for n in ng.nodes if getattr(n, "bl_idname", "") == "NodeGroupInput"), None
        )
        if in_nod is None:
            in_nod = ng.nodes.new("NodeGroupInput")
            in_nod.location = (-320, 0)
        in_nod.name = "Group Input"

        out_nod = ng.nodes.get("Group Output") or next(
            (n for n in ng.nodes if getattr(n, "bl_idname", "") == "NodeGroupOutput"), None
        )
        if out_nod is None:
            out_nod = ng.nodes.new("NodeGroupOutput")
            out_nod.location = (320, 0)
        out_nod.name = "Group Output"

        cb_nod = ng.nodes.get(COMBINE_BUNDLE_NODE)
        if cb_nod is None or getattr(cb_nod, "bl_idname", "") != "NodeCombineBundle":
            if cb_nod is not None:
                try:
                    ng.nodes.remove(cb_nod)
                except Exception:
                    pass
            cb_nod = ng.nodes.new("NodeCombineBundle")
            cb_nod.name = COMBINE_BUNDLE_NODE
            cb_nod.location = (-60, -80)

        jb_nod = ng.nodes.get(JOIN_BUNDLE_NODE)
        if jb_nod is None or getattr(jb_nod, "bl_idname", "") != "NodeJoinBundle":
            if jb_nod is not None:
                try:
                    ng.nodes.remove(jb_nod)
                except Exception:
                    pass
            jb_nod = ng.nodes.new("NodeJoinBundle")
            jb_nod.name = JOIN_BUNDLE_NODE
            jb_nod.location = (140, 0)

        # Ensure single Bundle output named "parameter"
        out_items = [
            it
            for it in ng.interface.items_tree
            if getattr(it, "in_out", "") == "OUTPUT" and hasattr(it, "socket_type")
        ]
        param_out = next((it for it in out_items if it.name == PARAMETER_SOCKET), None)
        if param_out is not None and getattr(param_out, "socket_type", "") != "NodeSocketBundle":
            try:
                ng.interface.remove(param_out)
            except Exception:
                pass
            param_out = None
        if param_out is None:
            ng.interface.new_socket(PARAMETER_SOCKET, in_out="OUTPUT", socket_type="NodeSocketBundle")

        # Ensure top-level Bundle input named "parameter" for chaining upstream Parameter nodes
        in_items = self._input_interface_items(ng)
        param_in = next((it for it in in_items if it.name == PARAMETER_SOCKET), None)
        if param_in is not None and getattr(param_in, "socket_type", "") != "NodeSocketBundle":
            try:
                ng.interface.remove(param_in)
            except Exception:
                pass
            param_in = None
        if param_in is None:
            param_in = ng.interface.new_socket(PARAMETER_SOCKET, in_out="INPUT", socket_type="NodeSocketBundle")
            try:
                param_in.description = "接入上游 Parameter 节点的输出以合并参数"
            except Exception:
                pass

        # Keep the Bundle input at index 0 (above all Float parameter rows)
        try:
            for _pass in range(2):
                items = self._input_interface_items(ng)
                idx = next((i for i, it in enumerate(items) if it.name == PARAMETER_SOCKET), None)
                if idx is not None and idx != 0:
                    ng.interface.move(items[idx], 0)
        except Exception:
            pass

        return ng

    def init(self, context):
        self.width = 260
        self._ensure_node_tree()
        try:
            from . import bridge

            bridge.note_parameter_node()
        except Exception:
            pass
        if len(self.parameters) == 0:
            self.parameters.add()
            self.parameters.add()
        self.push()
        return None

    def copy(self, node):
        try:
            if getattr(node, "node_tree", None) is not None:
                ng_copy = node.node_tree.copy()
                ng_copy.use_fake_user = False
                self.node_tree = ng_copy
        except Exception:
            pass
        self.sync_sockets()
        return None

    def free(self):
        try:
            ng = getattr(self, "node_tree", None)
            if ng is not None and ng.users <= 1:
                bpy.data.node_groups.remove(ng)
        except Exception:
            pass
        return None

    def draw_label(self):
        if self.label == "":
            return "Parameter"
        return self.label

    def _find_input_socket(self, identifier: str):
        if not identifier:
            return None
        for socket in self.inputs:
            if socket.identifier == identifier:
                return socket
        return None

    def _input_interface_items(self, ng):
        return [
            it
            for it in ng.interface.items_tree
            if getattr(it, "in_out", "") == "INPUT" and hasattr(it, "socket_type")
        ]

    def _sync_combine_bundle(self, ng, row_entries: list[tuple[str, str]]):
        """Pack all named rows into CombineBundle and join with upstream parameter Bundle."""

        in_nod = ng.nodes.get("Group Input")
        out_nod = ng.nodes.get("Group Output")
        cb_nod = ng.nodes.get(COMBINE_BUNDLE_NODE)
        jb_nod = ng.nodes.get(JOIN_BUNDLE_NODE)
        if in_nod is None or out_nod is None or cb_nod is None or jb_nod is None:
            return

        # Deduplicate parameter names; later row overrides earlier row.
        ordered_map: dict[str, str] = {}
        for param_name, sock_id in row_entries:
            if not param_name:
                continue
            if param_name in ordered_map:
                del ordered_map[param_name]
            ordered_map[param_name] = sock_id

        desired_names = list(ordered_map.keys())
        current_names = [it.name for it in cb_nod.bundle_items]
        if current_names != desired_names:
            cb_nod.bundle_items.clear()
            for name in desired_names:
                cb_nod.bundle_items.new("FLOAT", name)

        # Map Group Input output sockets by identifier
        in_by_id = {s.identifier: s for s in in_nod.outputs}
        for name, sock_id in ordered_map.items():
            src = in_by_id.get(sock_id)
            dst = cb_nod.inputs.get(name)
            if src is None or dst is None:
                continue
            already = any(l.from_socket == src for l in dst.links)
            if not already:
                for l in list(dst.links):
                    ng.links.remove(l)
                ng.links.new(src, dst)

        # Join upstream parameter Bundle and local CombineBundle in override order.
        # In Blender's NodeJoinBundle, the second-linked Bundle overrides the first.
        upstream_out = in_nod.outputs.get(PARAMETER_SOCKET)
        local_out = cb_nod.outputs.get("Bundle")
        jb_in = jb_nod.inputs.get("Bundle")
        jb_out = jb_nod.outputs.get("Bundle")
        param_out_in = out_nod.inputs.get(PARAMETER_SOCKET)

        if jb_in is not None and local_out is not None:
            if upstream_out is not None:
                desired_sources = (
                    [upstream_out, local_out]
                    if self.override_mode == "LOCAL"
                    else [local_out, upstream_out]
                )
            else:
                desired_sources = [local_out]

            # Note: in multi-input sockets, links are ordered with the most
            # recently added link at index 0; rebuild when the order differs.
            current_sources = [l.from_socket for l in jb_in.links]
            expected_link_order = list(reversed(desired_sources))
            if current_sources != expected_link_order:
                for l in list(jb_in.links):
                    ng.links.remove(l)
                for src in desired_sources:
                    ng.links.new(src, jb_in)

        if jb_out is not None and param_out_in is not None:
            if not any(l.from_socket == jb_out for l in param_out_in.links):
                for l in list(param_out_in.links):
                    ng.links.remove(l)
                ng.links.new(jb_out, param_out_in)

    def sync_sockets(self):
        """One native NodeSocketFloat input per table row, packed into Bundle output."""

        ng = self._ensure_node_tree()
        referenced = set()
        used_names = {PARAMETER_SOCKET}
        row_entries: list[tuple[str, str]] = []

        # Preserve the top-level "parameter" Bundle input socket.
        param_iface = next(
            (it for it in self._input_interface_items(ng) if it.name == PARAMETER_SOCKET),
            None,
        )
        if param_iface is not None:
            referenced.add(param_iface.identifier)

        for index, item in enumerate(self.parameters):
            raw_name = (item.param_name or "").strip()
            base = raw_name or f"param_{index + 1}"

            iface = next(
                (it for it in self._input_interface_items(ng) if getattr(it, "identifier", "") == item.socket_id),
                None,
            )
            if iface is None or getattr(iface, "socket_type", "") != "NodeSocketFloat":
                if iface is not None:
                    try:
                        ng.interface.remove(iface)
                    except Exception:
                        pass
                try:
                    iface = ng.interface.new_socket(base, in_out="INPUT", socket_type="NodeSocketFloat")
                except Exception:
                    continue
                item.socket_id = iface.identifier

            display_name = base
            suffix = 1
            while display_name in used_names:
                suffix += 1
                display_name = f"{base}.{suffix:03d}"
            if iface.name != display_name:
                try:
                    iface.name = display_name
                except Exception:
                    pass
            used_names.add(iface.name)
            referenced.add(iface.identifier)
            row_entries.append((raw_name, iface.identifier))

        for iface in list(self._input_interface_items(ng)):
            if getattr(iface, "identifier", "") not in referenced:
                try:
                    ng.interface.remove(iface)
                except Exception:
                    pass

        # Sync default values for unlinked inputs
        for item in self.parameters:
            socket = self._find_input_socket(item.socket_id)
            if socket is not None and not socket.links:
                try:
                    if abs(float(socket.default_value) - float(item.value)) > 1e-9:
                        socket.default_value = float(item.value)
                except Exception:
                    pass

        self._sync_combine_bundle(ng, row_entries)
        return None

    def pull_socket_values(self):
        """Sync unlinked inline Float edits and linked static sources into the table."""

        if self._pulling:
            return None
        self._pulling = True
        try:
            for item in self.parameters:
                socket = self._find_input_socket(item.socket_id)
                if socket is None:
                    continue
                if socket.links:
                    is_static, value = read_static_numeric_value(socket)
                    if not is_static:
                        continue
                else:
                    try:
                        value = float(socket.default_value)
                    except Exception:
                        continue
                try:
                    if abs(float(item.value) - value) > 1e-9:
                        item.value = value
                except Exception:
                    continue
        finally:
            self._pulling = False
        return None

    def on_parameter_item_changed(self, item):
        if self._pulling:
            return None
        self.sync_sockets()
        self.push()
        return None

    def add_row(self):
        self.parameters.add()
        self.sync_sockets()
        self.push()
        return None

    def remove_last_row(self):
        if len(self.parameters):
            self.parameters.remove(len(self.parameters) - 1)
            self.sync_sockets()
            self.push()
        return None

    def push(self):
        self.sync_sockets()
        try:
            from . import bridge

            bridge.sync_parameter_node(self)
        except Exception:
            pass
        return None

    def _draw_buttons_row(self, layout):
        row = layout.row(align=True)
        mode_row = row.row(align=True)
        mode_row.prop(self, "override_mode", expand=True)
        row.separator(factor=0.35)
        buttons = row.row(align=True)
        buttons.scale_x = 0.55
        op = buttons.operator("latex_expression.parameter_add", text="+")
        op.node_name = self.name
        op = buttons.operator("latex_expression.parameter_remove", text="-")
        op.node_name = self.name
        return None

    def _draw_table(self, layout, context, include_rows: bool = True):
        self._draw_buttons_row(layout)
        layout.separator(factor=0.35)

        header = layout.row(align=True)
        name_head = header.row(align=True)
        name_head.scale_x = 0.42
        name_head.label(text="name")
        header.separator(factor=0.12)
        header.label(text="value")

        if not len(self.parameters):
            row = layout.row()
            row.scale_y = 0.8
            row.label(text="—")

        if include_rows:
            for index, item in enumerate(self.parameters):
                socket = self._find_input_socket(item.socket_id)
                linked = socket is not None and bool(socket.links)
                row = layout.row(align=True)

                name_field = row.row(align=True)
                name_field.scale_x = 0.42
                name_field.enabled = not linked
                name_field.prop(item, "param_name", text="", placeholder=f"param_{index + 1}")

                row.separator(factor=0.12)

                value_field = row.row(align=True)
                value_field.enabled = not linked
                if linked:
                    is_static, _val = read_static_numeric_value(socket)
                    if is_static:
                        value_field.prop(item, "value", text="")
                    else:
                        value_field.label(text="Dynamic", icon="LINKED")
                else:
                    value_field.prop(item, "value", text="")
        return None

    def draw_buttons(self, context, layout):
        layout.use_property_split = False
        col = layout.column(align=True)
        self._draw_buttons_row(col)
        col.separator(factor=0.25)

        if not len(self.parameters):
            row = col.row()
            row.scale_y = 0.8
            row.label(text="—")
            return None

        header = col.row(align=True)
        header.scale_y = 0.85
        header.label(text="name")

        for index, item in enumerate(self.parameters):
            socket = self._find_input_socket(item.socket_id)
            linked = socket is not None and bool(socket.links)
            row = col.row(align=True)
            row.enabled = not linked
            idx_lbl = row.row(align=True)
            idx_lbl.scale_x = 0.25
            idx_lbl.label(text=f"{index + 1}.")
            row.prop(item, "param_name", text="", placeholder=f"param_{index + 1}")

        col.separator(factor=0.35)
        return None

    def draw_panel(self, layout, context):
        header, panel = layout.panel("parameter_table_panelid", default_closed=False)
        header.label(text="Parameters")
        if panel:
            self._draw_table(panel, context, include_rows=True)
        return None
