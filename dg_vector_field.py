# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Module 1: Vector Field, Integral Curve, Arrow/Triad Prototypes, and Flow Transport (Lie Drag)."""

from __future__ import annotations

import bpy

from .dg_common import (
    DGCustomGroupBase,
    GNBuilder,
    build_arrow_mesh,
    build_rk4_position_step,
    build_rk4_pushforward_step,
    build_triad_mesh,
    collect_formula_variables,
    diff_ast,
    emit_ast_scalar,
    get_dg_default_material,
    get_or_create_material,
    parse_formula_to_ast,
    substitute_ast,
)
from .latex_parser import LatexError


# ---------------------------------------------------------------------------
# Helpers for optional Geometry fallback
# ---------------------------------------------------------------------------


def _geometry_has_data(b: GNBuilder, geom_sock):
    """Return Boolean True if *geom_sock* contains at least 1 vertex/point/curve/instance."""
    dom_v = b.new("GeometryNodeAttributeDomainSize")
    dom_v.component = "MESH"
    b.link(geom_sock, dom_v.inputs["Geometry"])

    dom_p = b.new("GeometryNodeAttributeDomainSize")
    dom_p.component = "POINTCLOUD"
    b.link(geom_sock, dom_p.inputs["Geometry"])

    dom_c = b.new("GeometryNodeAttributeDomainSize")
    dom_c.component = "CURVE"
    b.link(geom_sock, dom_c.inputs["Geometry"])

    dom_i = b.new("GeometryNodeAttributeDomainSize")
    dom_i.component = "INSTANCES"
    b.link(geom_sock, dom_i.inputs["Geometry"])

    total = b.add(
        b.add(dom_v.outputs["Point Count"], dom_p.outputs["Point Count"]),
        b.add(dom_c.outputs["Point Count"], dom_i.outputs["Instance Count"]),
    )
    return b.compare("FLOAT", "GREATER_THAN", total, 0.5)


# ---------------------------------------------------------------------------
# Node 1: DG Formula Vector Field (Position -> Vector Closure)
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGFormulaVectorField(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGFormulaVectorField"
    bl_label = "DG Formula Vector Field"
    bl_description = (
        "使用普通数学表达式或 LaTeX 定义三维矢量场 V(x, y, z) 并封装为标准 Closure。\n"
        "• 内置坐标变量：x, y, z, r (√(x²+y²+z²)), rho (√(x²+y²)), theta (atan2(y,x))。\n"
        "• 支持额外自由参数（自动生成 Float 接口，也可由 parameter Bundle 覆盖）。"
    )
    bl_width_default = 280
    bl_width_min = 180

    expr_vx: bpy.props.StringProperty(
        name="Vx",
        description="X 分量表达式（支持普通表达式与 LaTeX）",
        default="2 - x",
        update=lambda self, ctx: self.rebuild(),
    )
    expr_vy: bpy.props.StringProperty(
        name="Vy",
        description="Y 分量表达式（支持普通表达式与 LaTeX）",
        default="0",
        update=lambda self, ctx: self.rebuild(),
    )
    expr_vz: bpy.props.StringProperty(
        name="Vz",
        description="Z 分量表达式（支持普通表达式与 LaTeX）",
        default="0",
        update=lambda self, ctx: self.rebuild(),
    )
    error_message: bpy.props.StringProperty(default="", options={"HIDDEN"})
    using_bundle: bpy.props.BoolProperty(default=False, options={"HIDDEN"})

    def init(self, context):
        self.width = 280
        self.rebuild()
        return None

    def draw_label(self):
        return self.label or "DG Formula Vector Field"

    def rebuild(self):
        ng = self._ensure_tree("DGFormulaVF")
        b = GNBuilder(ng)

        builtins = {"x", "y", "z", "r", "rho", "theta", "phi"}
        try:
            ast_x = parse_formula_to_ast(self.expr_vx)
            ast_y = parse_formula_to_ast(self.expr_vy)
            ast_z = parse_formula_to_ast(self.expr_vz)
            free_vars: list[str] = []
            for tree in (ast_x, ast_y, ast_z):
                for v in collect_formula_variables(tree, builtins):
                    if v not in free_vars:
                        free_vars.append(v)
            self.error_message = ""
        except (LatexError, SyntaxError, ValueError) as exc:
            self.error_message = str(exc)
            return None

        param_in = self.inputs.get("parameter") if getattr(self, "node_tree", None) is not None else None
        use_bundle = param_in is not None and bool(param_in.links)
        self.using_bundle = use_bundle

        b.begin_rebuild(self)
        b.add_output("Field", "NodeSocketClosure", "Vector field closure: Position -> Vector")
        b.add_input("parameter", "NodeSocketBundle", description="可选：接入 Parameter 节点的 Bundle 覆盖同名参数")
        for var in free_vars:
            b.add_input(var, "NodeSocketFloat", default=1.0)

        in_nod = b.new("NodeGroupInput", "Group Input", (-600, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (600, 0))

        # Closure Zone: Position -> (Vector, HasExact, Jx, Jy, Jz)
        ci = b.new("NodeClosureInput", "Closure Input", (-350, 0))
        co = b.new("NodeClosureOutput", "Closure Output", (350, 0))
        ci.pair_with_output(co)
        co.input_items.new("VECTOR", "Position")
        co.output_items.new("VECTOR", "Vector")
        co.output_items.new("BOOLEAN", "HasExact")
        co.output_items.new("VECTOR", "Jx")
        co.output_items.new("VECTOR", "Jy")
        co.output_items.new("VECTOR", "Jz")

        x, y, z = b.sep_xyz(ci.outputs["Position"])
        rho2 = b.add(b.mul(x, x), b.mul(y, y))
        r2 = b.add(rho2, b.mul(z, z))
        rho = b.math("MAXIMUM", b.math("SQRT", rho2), 1e-7)
        r = b.math("MAXIMUM", b.math("SQRT", r2), 1e-7)
        theta = b.math("ARCTAN2", y, x)

        env: dict[str, bpy.types.NodeSocket] = {
            "x": x,
            "y": y,
            "z": z,
            "r": r,
            "rho": rho,
            "theta": theta,
            "phi": theta,
        }

        unpack = None
        if free_vars and use_bundle:
            unpack = b.new("NodeSeparateBundle", "Unpack Params", (-400, -220))
            for var in free_vars:
                unpack.bundle_items.new("FLOAT", var)
            b.link(in_nod.outputs["parameter"], unpack.inputs["Bundle"])

        for var in free_vars:
            if unpack is not None and var in unpack.outputs:
                env[var] = unpack.outputs[var]
            else:
                env[var] = in_nod.outputs[var]

        memo: dict[str, bpy.types.NodeSocket] = {}
        try:
            vx = emit_ast_scalar(b, ast_x, env, memo)
            vy = emit_ast_scalar(b, ast_y, env, memo)
            vz = emit_ast_scalar(b, ast_z, env, memo)
        except Exception as exc:
            self.error_message = str(exc)
            b.end_rebuild(self)
            return None

        # Symbolic Jacobian columns dV/dx, dV/dy, dV/dz (expanding r, rho, theta, phi via chain rule)
        has_exact_flag = True
        jx_vec = jy_vec = jz_vec = (0.0, 0.0, 0.0)
        try:
            alias_map = {
                "r": parse_formula_to_ast("sqrt(x**2 + y**2 + z**2 + 1e-14)").body,
                "rho": parse_formula_to_ast("sqrt(x**2 + y**2 + 1e-14)").body,
                "theta": parse_formula_to_ast("atan2(y, x)").body,
                "phi": parse_formula_to_ast("atan2(y, x)").body,
            }
            exp_x = substitute_ast(ast_x, alias_map)
            exp_y = substitute_ast(ast_y, alias_map)
            exp_z = substitute_ast(ast_z, alias_map)
            jx_vec = b.comb_xyz(
                emit_ast_scalar(b, diff_ast(exp_x, "x"), env, memo),
                emit_ast_scalar(b, diff_ast(exp_y, "x"), env, memo),
                emit_ast_scalar(b, diff_ast(exp_z, "x"), env, memo),
            )
            jy_vec = b.comb_xyz(
                emit_ast_scalar(b, diff_ast(exp_x, "y"), env, memo),
                emit_ast_scalar(b, diff_ast(exp_y, "y"), env, memo),
                emit_ast_scalar(b, diff_ast(exp_z, "y"), env, memo),
            )
            jz_vec = b.comb_xyz(
                emit_ast_scalar(b, diff_ast(exp_x, "z"), env, memo),
                emit_ast_scalar(b, diff_ast(exp_y, "z"), env, memo),
                emit_ast_scalar(b, diff_ast(exp_z, "z"), env, memo),
            )
        except Exception:
            has_exact_flag = False

        vec_out = b.comb_xyz(vx, vy, vz)
        b.link(vec_out, co.inputs["Vector"])
        co.inputs["HasExact"].default_value = has_exact_flag
        b._connect_or_set(co.inputs["Jx"], jx_vec)
        b._connect_or_set(co.inputs["Jy"], jy_vec)
        b._connect_or_set(co.inputs["Jz"], jz_vec)
        b.link(co.outputs["Closure"], out_nod.inputs["Field"])
        b.end_rebuild(self)
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        for label, prop in (("Vx", "expr_vx"), ("Vy", "expr_vy"), ("Vz", "expr_vz")):
            row = col.row(align=True)
            lbl = row.row(align=True)
            lbl.ui_units_x = 2.2
            lbl.label(text=f"{label} =")
            fld = row.row(align=True)
            fld.alert = bool(self.error_message)
            fld.prop(self, prop, text="")
        if self.error_message:
            err = col.row()
            err.alert = True
            err.label(text=self.error_message[:64], icon="ERROR")
        return None


# ---------------------------------------------------------------------------
# Node 2A: DG Arrow Prototype
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGArrowPrototype(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGArrowPrototype"
    bl_label = "DG Arrow Prototype"
    bl_description = "标准单位箭头（箭尾在 (0,0,0)，指向 +Z，总长 1.0）"
    bl_width_default = 200

    def init(self, context):
        self.width = 200
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Arrow Prototype"

    def _build(self):
        ng = self._ensure_tree("DGArrow")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Geometry", "NodeSocketGeometry")
        b.add_input("Shaft Radius", "NodeSocketFloat", default=0.03, min_value=0.001)
        b.add_input("Head Radius", "NodeSocketFloat", default=0.08, min_value=0.002)
        b.add_input("Head Ratio", "NodeSocketFloat", default=0.25, min_value=0.05, max_value=0.9)
        b.add_input("Resolution", "NodeSocketInt", default=12, min_value=4, max_value=64)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-300, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (300, 0))

        arrow = build_arrow_mesh(
            b,
            in_nod.outputs["Shaft Radius"],
            in_nod.outputs["Head Radius"],
            in_nod.outputs["Head Ratio"],
            in_nod.outputs["Resolution"],
            material=in_nod.outputs["Material"],
        )
        b.link(arrow, out_nod.inputs["Geometry"])
        b.end_rebuild(self)
        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("active_vector")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Node 2B: DG Orthogonal Triad
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGOrthogonalTriad(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGOrthogonalTriad"
    bl_label = "DG Orthogonal Triad"
    bl_description = "正交三箭头局部标架（+X 红 / +Y 绿 / +Z 蓝，共原点 (0,0,0)）"
    bl_width_default = 210

    def init(self, context):
        self.width = 210
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Orthogonal Triad"

    def _build(self):
        ng = self._ensure_tree("DGTriad")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Geometry", "NodeSocketGeometry")
        b.add_input("3D Mode", "NodeSocketBool", default=True)
        b.add_input("Shaft Radius", "NodeSocketFloat", default=0.03, min_value=0.001)
        b.add_input("Head Radius", "NodeSocketFloat", default=0.08, min_value=0.002)
        b.add_input("Head Ratio", "NodeSocketFloat", default=0.25, min_value=0.05, max_value=0.9)
        b.add_input("Resolution", "NodeSocketInt", default=12, min_value=4, max_value=64)
        b.add_input("X Material", "NodeSocketMaterial")
        b.add_input("Y Material", "NodeSocketMaterial")
        b.add_input("Z Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-350, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (350, 0))

        triad = build_triad_mesh(
            b,
            in_nod.outputs["3D Mode"],
            in_nod.outputs["Shaft Radius"],
            in_nod.outputs["Head Radius"],
            in_nod.outputs["Head Ratio"],
            in_nod.outputs["Resolution"],
            mat_x=in_nod.outputs["X Material"],
            mat_y=in_nod.outputs["Y Material"],
            mat_z=in_nod.outputs["Z Material"],
        )
        b.link(triad, out_nod.inputs["Geometry"])
        b.end_rebuild(self)

        # Assign crisp default RGB axis materials
        try:
            if self.inputs["X Material"].default_value is None:
                self.inputs["X Material"].default_value = get_dg_default_material("axis_x")
            if self.inputs["Y Material"].default_value is None:
                self.inputs["Y Material"].default_value = get_dg_default_material("axis_y")
            if self.inputs["Z Material"].default_value is None:
                self.inputs["Z Material"].default_value = get_dg_default_material("axis_z")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Node 2C: DG Colored Cube (6-face colored subdivided cube for Lie drag)
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGColoredCube(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGColoredCube"
    bl_label = "DG Colored Cube"
    bl_description = "六面异色细分立方体原型（专供 Nonlinear Flow 李拖曳观察扭转、剪切与折叠）"
    bl_width_default = 210

    def init(self, context):
        self.width = 210
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Colored Cube"

    def _build(self):
        ng = self._ensure_tree("DGColoredCube")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Geometry", "NodeSocketGeometry")
        b.add_input("Size", "NodeSocketFloat", default=0.6, min_value=0.01)
        b.add_input("Subdivisions", "NodeSocketInt", default=12, min_value=2, max_value=64)
        b.add_input("Emission Strength", "NodeSocketFloat", default=0.8, min_value=0.0, max_value=10.0)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-500, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (500, 0))

        sz = in_nod.outputs["Size"]
        sub = b.math("MAXIMUM", in_nod.outputs["Subdivisions"], 2.0)

        cube = b.new("GeometryNodeMeshCube")
        b.link(b.comb_xyz(sz, sz, sz), cube.inputs["Size"])
        b.link(sub, cube.inputs["Vertices X"])
        b.link(sub, cube.inputs["Vertices Y"])
        b.link(sub, cube.inputs["Vertices Z"])

        nrm = b.new("GeometryNodeInputNormal").outputs["Normal"]
        nx, ny, nz = b.sep_xyz(nrm)

        # 6 high-contrast colors by initial face normal:
        # +X Red, -X Cyan, +Y Green, -Y Magenta, +Z Blue, -Z Yellow
        col = (1.0, 0.92, 0.12, 1.0)  # -Z Yellow fallback
        col = b.switch("RGBA", b.compare("FLOAT", "GREATER_THAN", nz, 0.5), col, (0.18, 0.48, 1.0, 1.0))
        col = b.switch("RGBA", b.compare("FLOAT", "LESS_THAN", ny, -0.5), col, (0.95, 0.18, 0.88, 1.0))
        col = b.switch("RGBA", b.compare("FLOAT", "GREATER_THAN", ny, 0.5), col, (0.14, 0.95, 0.28, 1.0))
        col = b.switch("RGBA", b.compare("FLOAT", "LESS_THAN", nx, -0.5), col, (0.08, 0.90, 0.95, 1.0))
        col = b.switch("RGBA", b.compare("FLOAT", "GREATER_THAN", nx, 0.5), col, (1.0, 0.14, 0.14, 1.0))

        st = b.new("GeometryNodeStoreNamedAttribute")
        st.data_type = "FLOAT_COLOR"
        st.domain = "FACE"
        b.link(cube.outputs["Mesh"], st.inputs["Geometry"])
        st.inputs["Name"].default_value = "dg_face_color"
        b.link(col, st.inputs["Value"])

        geom = b.set_material(st.outputs["Geometry"], in_nod.outputs["Material"])
        b.link(geom, out_nod.inputs["Geometry"])
        b.end_rebuild(self)

        try:
            mat = get_dg_default_material("colored_cube")
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = mat
            # Sync emission strength on default material
            if mat is not None and mat.use_nodes:
                bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is not None and "Emission Strength" in bsdf.inputs:
                    bsdf.inputs["Emission Strength"].default_value = float(self.inputs["Emission Strength"].default_value)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Node 3: DG Vector Field
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGVectorField(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGVectorField"
    bl_label = "DG Vector Field"
    bl_description = "传入矢量场 Closure，在采样点上生成对齐方向与模长的箭头阵列"
    bl_width_default = 230

    def init(self, context):
        self.width = 230
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Vector Field"

    def _build(self):
        ng = self._ensure_tree("DGVectorField")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Instances", "NodeSocketGeometry")
        b.add_output("Vectors", "NodeSocketVector")

        b.add_input("Field", "NodeSocketClosure", description="Vector field Closure: Position -> Vector")
        b.add_input("Sample Points", "NodeSocketGeometry", description="可选采样点/网格，未连时使用默认 2D Grid")
        b.add_input("Arrow Geometry", "NodeSocketGeometry", description="可选箭头几何体，未连时使用默认标准箭头")
        b.add_input("Grid Size", "NodeSocketFloat", default=4.0, min_value=0.01)
        b.add_input("Grid Density", "NodeSocketInt", default=9, min_value=2, max_value=128)
        b.add_input("Scale", "NodeSocketFloat", default=0.35, min_value=0.0)
        b.add_input("Clamp Max Length", "NodeSocketFloat", default=2.0, min_value=0.001)
        b.add_input("Min Threshold", "NodeSocketFloat", default=1e-4, min_value=0.0)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-500, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (500, 0))

        # Default 2D Grid if Sample Points is empty
        grid = b.new("GeometryNodeMeshGrid")
        b.link(in_nod.outputs["Grid Size"], grid.inputs["Size X"])
        b.link(in_nod.outputs["Grid Size"], grid.inputs["Size Y"])
        b.link(in_nod.outputs["Grid Density"], grid.inputs["Vertices X"])
        b.link(in_nod.outputs["Grid Density"], grid.inputs["Vertices Y"])

        has_pts = _geometry_has_data(b, in_nod.outputs["Sample Points"])
        pts = b.switch("GEOMETRY", has_pts, grid.outputs["Mesh"], in_nod.outputs["Sample Points"])

        # Default Arrow if Arrow Geometry is empty
        def_arrow = build_arrow_mesh(b, 0.03, 0.08, 0.25, 10, material=in_nod.outputs["Material"])
        has_arrow = _geometry_has_data(b, in_nod.outputs["Arrow Geometry"])
        arrow_inst = b.switch("GEOMETRY", has_arrow, def_arrow, in_nod.outputs["Arrow Geometry"])

        # Evaluate Field Closure at Position
        pos_nod = b.new("GeometryNodeInputPosition")
        vec = b.eval_closure_vec(in_nod.outputs["Field"], "Position", pos_nod.outputs["Position"], "Vector")
        vlen = b.vlen(vec)
        sel = b.compare("FLOAT", "GREATER_THAN", vlen, in_nod.outputs["Min Threshold"])
        clamped_len = b.math("MINIMUM", vlen, in_nod.outputs["Clamp Max Length"])
        final_scale = b.mul(clamped_len, in_nod.outputs["Scale"])
        rot = b.align_rotation_to_vector(vec, axis="Z")

        inst = b.new("GeometryNodeInstanceOnPoints")
        b.link(pts, inst.inputs["Points"])
        b.link(sel, inst.inputs["Selection"])
        b.link(arrow_inst, inst.inputs["Instance"])
        b.link(rot, inst.inputs["Rotation"])
        b.link(b.comb_xyz(final_scale, final_scale, final_scale), inst.inputs["Scale"])

        b.link(inst.outputs["Instances"], out_nod.inputs["Instances"])
        b.link(vec, out_nod.inputs["Vectors"])
        b.end_rebuild(self)
        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("vector_field")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Node 4: DG Integral Curve (RK4 in Repeat Zone, single or multi-seed)
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGIntegralCurve(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGIntegralCurve"
    bl_label = "DG Integral Curve"
    bl_description = "用标准 RK4 在 Repeat Zone 中数值求解矢量场积分曲线（支持单点或多点种子曲线族及负时间反向积分）"
    bl_width_default = 230

    def init(self, context):
        self.width = 230
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Integral Curve"

    def _build(self):
        ng = self._ensure_tree("DGIntegralCurve")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Mesh", "NodeSocketGeometry")
        b.add_output("Curve", "NodeSocketGeometry")

        b.add_input("Field", "NodeSocketClosure")
        b.add_input("Seed Points", "NodeSocketGeometry", description="可选：多点种子（未连时使用 Start Position）")
        b.add_input("Start Position", "NodeSocketVector", default=(0.1, 0.0, 0.0))
        b.add_input("Start Time", "NodeSocketFloat", default=0.0)
        b.add_input("End Time", "NodeSocketFloat", default=2.0)
        b.add_input("Steps", "NodeSocketInt", default=64, min_value=1, max_value=2000)
        b.add_input("Curve Radius", "NodeSocketFloat", default=0.02, min_value=0.0005)
        b.add_input("Curve Resolution", "NodeSocketInt", default=8, min_value=3, max_value=32)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-600, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (600, 0))

        # Single seed point fallback
        pt = b.new("GeometryNodePoints")
        pt.inputs["Count"].default_value = 1
        b.link(in_nod.outputs["Start Position"], pt.inputs["Position"])
        has_seeds = _geometry_has_data(b, in_nod.outputs["Seed Points"])
        seeds = b.switch("GEOMETRY", has_seeds, pt.outputs["Points"], in_nod.outputs["Seed Points"])

        steps = b.math("MAXIMUM", in_nod.outputs["Steps"], 1.0)
        pts_per_curve = b.add(steps, 1.0)
        h0 = b.div(in_nod.outputs["Start Time"], steps)
        h = b.div(b.sub(in_nod.outputs["End Time"], in_nod.outputs["Start Time"]), steps)

        # Stage 1: pre-advance seeds from t=0 to t=Start Time so phi_0(p) = p strictly holds
        pre_ri = b.new("GeometryNodeRepeatInput", "Pre RK4 In", (-350, 0))
        pre_ro = b.new("GeometryNodeRepeatOutput", "Pre RK4 Out", (-150, 0))
        b.pair_repeat(pre_ri, pre_ro)
        b.link(steps, pre_ri.inputs["Iterations"])
        b.link(seeds, pre_ri.inputs["Geometry"])
        pre_pos = b.new("GeometryNodeInputPosition").outputs["Position"]
        pre_next = build_rk4_position_step(b, in_nod.outputs["Field"], pre_pos, h0)
        pre_setp = b.new("GeometryNodeSetPosition")
        b.link(pre_ri.outputs["Geometry"], pre_setp.inputs["Geometry"])
        b.link(pre_next, pre_setp.inputs["Position"])
        b.link(pre_setp.outputs["Geometry"], pre_ro.inputs["Geometry"])
        seeds_at_t0 = pre_ro.outputs["Geometry"]

        # Stage 2: Create a degenerate MeshLine of (Steps + 1) vertices at each seed(t0),
        # then integrate across [t0, t1] in Steps RK4 steps.
        mline = b.new("GeometryNodeMeshLine")
        b.link(pts_per_curve, mline.inputs["Count"])
        mline.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
        mline.inputs["Offset"].default_value = (0.0, 0.0, 0.0)

        inst = b.new("GeometryNodeInstanceOnPoints")
        b.link(seeds_at_t0, inst.inputs["Points"])
        b.link(mline.outputs["Mesh"], inst.inputs["Instance"])

        real = b.new("GeometryNodeRealizeInstances")
        b.link(inst.outputs["Instances"], real.inputs["Geometry"])

        # Repeat Zone: on iteration i (0..Steps-1), step all vertices with (Index % (Steps+1)) > i
        ri = b.new("GeometryNodeRepeatInput", "RK4 Repeat In", (50, 0))
        ro = b.new("GeometryNodeRepeatOutput", "RK4 Repeat Out", (300, 0))
        b.pair_repeat(ri, ro)

        b.link(steps, ri.inputs["Iterations"])
        b.link(real.outputs["Geometry"], ri.inputs["Geometry"])

        idx = b.new("GeometryNodeInputIndex").outputs["Index"]
        local_idx = b.math("MODULO", idx, pts_per_curve)
        sel = b.compare("FLOAT", "GREATER_THAN", local_idx, ri.outputs["Iteration"])

        pos = b.new("GeometryNodeInputPosition").outputs["Position"]
        p_next = build_rk4_position_step(b, in_nod.outputs["Field"], pos, h)

        setp = b.new("GeometryNodeSetPosition")
        b.link(ri.outputs["Geometry"], setp.inputs["Geometry"])
        b.link(sel, setp.inputs["Selection"])
        b.link(p_next, setp.inputs["Position"])
        b.link(setp.outputs["Geometry"], ro.inputs["Geometry"])

        m2c = b.new("GeometryNodeMeshToCurve")
        b.link(ro.outputs["Geometry"], m2c.inputs["Mesh"])

        mesh_pipe = b.curve_to_mesh(
            m2c.outputs["Curve"],
            in_nod.outputs["Curve Radius"],
            in_nod.outputs["Curve Resolution"],
            fill_caps=True,
        )
        mesh_pipe = b.set_material(mesh_pipe, in_nod.outputs["Material"])

        b.link(mesh_pipe, out_nod.inputs["Mesh"])
        b.link(m2c.outputs["Curve"], out_nod.inputs["Curve"])
        b.end_rebuild(self)
        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("integral_curve")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Node 5: DG Vector Flow Transport (Lie Drag / Pushforward)
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGVectorFlowTransport(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGVectorFlowTransport"
    bl_label = "DG Vector Flow Transport"
    bl_description = (
        "矢量与几何体的流搬运 / 李拖曳。\n"
        "• Single Vector：单矢量推前；\n"
        "• Linear Frame：完整 4×4 雅可比推前矩阵作用到局部标架/几何体；\n"
        "• Nonlinear Flow：对有限几何体逐顶点执行 RK4 非线性流拖曳。"
    )
    bl_width_default = 250

    transport_mode: bpy.props.EnumProperty(
        name="Transport Mode",
        description="流搬运模式",
        items=[
            ("SINGLE_VECTOR", "Single Vector", "单矢量推前"),
            ("LINEAR_FRAME", "Linear Frame", "切空间线性推前（4×4 雅可比矩阵）"),
            ("NONLINEAR_FLOW", "Nonlinear Flow", "有限几何体逐点非线性流拖曳"),
        ],
        default="SINGLE_VECTOR",
        update=lambda self, ctx: self._build(),
    )
    frame_3d: bpy.props.BoolProperty(
        name="3D Frame",
        description="在 Linear Frame 模式下显示三维三基矢（关闭时为清爽的 2D 红/绿双基矢）",
        default=False,
        update=lambda self, ctx: self._build(),
    )

    def init(self, context):
        self.width = 250
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Vector Flow Transport"

    def _build(self):
        ng = self._ensure_tree("DGFlowTransport")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Geometry", "NodeSocketGeometry")
        b.add_output("Position", "NodeSocketVector")
        b.add_output("Transported Vector", "NodeSocketVector")
        b.add_output("Length", "NodeSocketFloat")
        b.add_output("Direction Rotation", "NodeSocketRotation")
        b.add_output("Jacobian Matrix", "NodeSocketMatrix")
        b.add_output("Camera Frame Rotation", "NodeSocketRotation")

        b.add_input("Field", "NodeSocketClosure")
        b.add_input("Geometry", "NodeSocketGeometry", description="可选自定义几何体（未连时使用默认箭头/标架）")
        b.add_input("Start Position", "NodeSocketVector", default=(0.0, 1.0, 0.0))
        b.add_input("Initial Vector", "NodeSocketVector", default=(1.0, 1.0, 0.0))
        if self.transport_mode == "NONLINEAR_FLOW":
            b.add_input("Center at Start Position", "NodeSocketBool", default=True)
        b.add_input("Time", "NodeSocketFloat", default=1.0)
        b.add_input("Steps", "NodeSocketInt", default=64, min_value=1, max_value=2000)
        b.add_input("Epsilon", "NodeSocketFloat", default=1e-3, min_value=1e-5, max_value=1e-1)
        b.add_input("Scale", "NodeSocketFloat", default=1.0, min_value=0.0)
        b.add_input("Show Initial Ghost", "NodeSocketBool", default=False)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-650, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (750, 0))

        steps = b.math("MAXIMUM", in_nod.outputs["Steps"], 1.0)
        h = b.div(in_nod.outputs["Time"], steps)
        eps = in_nod.outputs["Epsilon"]
        field = in_nod.outputs["Field"]

        # Repeat Zone: synchronized RK4 for P(t), u(t), E1(t), E2(t), E3(t)
        ri = b.new("GeometryNodeRepeatInput", "Flow Repeat In", (-300, 0))
        ro = b.new("GeometryNodeRepeatOutput", "Flow Repeat Out", (150, 0))
        b.pair_repeat(ri, ro)
        ro.repeat_items.new("VECTOR", "P")
        ro.repeat_items.new("VECTOR", "U")
        ro.repeat_items.new("VECTOR", "E1")
        ro.repeat_items.new("VECTOR", "E2")
        ro.repeat_items.new("VECTOR", "E3")

        b.link(steps, ri.inputs["Iterations"])
        b.link(in_nod.outputs["Start Position"], ri.inputs["P"])
        b.link(in_nod.outputs["Initial Vector"], ri.inputs["U"])
        ri.inputs["E1"].default_value = (1.0, 0.0, 0.0)
        ri.inputs["E2"].default_value = (0.0, 1.0, 0.0)
        ri.inputs["E3"].default_value = (0.0, 0.0, 1.0)

        p_next, vecs_next = build_rk4_pushforward_step(
            b,
            field,
            ri.outputs["P"],
            [ri.outputs["U"], ri.outputs["E1"], ri.outputs["E2"], ri.outputs["E3"]],
            h,
            eps,
        )
        b.link(p_next, ro.inputs["P"])
        b.link(vecs_next[0], ro.inputs["U"])
        b.link(vecs_next[1], ro.inputs["E1"])
        b.link(vecs_next[2], ro.inputs["E2"])
        b.link(vecs_next[3], ro.inputs["E3"])

        p_final = ro.outputs["P"]
        e1_final = ro.outputs["E1"]
        e2_final = ro.outputs["E2"]
        e3_final = ro.outputs["E3"]
        u_final = ro.outputs["U"] if self.transport_mode == "SINGLE_VECTOR" else e1_final

        u_len = b.vlen(u_final)
        dir_rot = b.align_rotation_to_vector(u_final, axis="Z")
        jac_mat = b.combine_matrix_cols(e1_final, e2_final, e3_final, p_final)
        cam_rot = b.axes_to_rotation(e1_final, e2_final, primary_axis="X", secondary_axis="Y")

        has_geom = _geometry_has_data(b, in_nod.outputs["Geometry"])
        scale_in = in_nod.outputs["Scale"]

        def _basis_arrow_at(pos_vec, dir_vec, mat_kind):
            arr = build_arrow_mesh(b, 0.03, 0.08, 0.25, 12, material=get_dg_default_material(mat_kind))
            pt = b.new("GeometryNodePoints")
            pt.inputs["Count"].default_value = 1
            b.link(pos_vec, pt.inputs["Position"])
            rot = b.align_rotation_to_vector(dir_vec, axis="Z")
            # Keep shaft circular (scale X/Y by Scale, Z by ||dir_vec|| * Scale) so shear never flattens the shaft!
            dlen = b.vlen(dir_vec)
            inst = b.new("GeometryNodeInstanceOnPoints")
            b.link(pt.outputs["Points"], inst.inputs["Points"])
            b.link(arr, inst.inputs["Instance"])
            b.link(rot, inst.inputs["Rotation"])
            b.link(b.comb_xyz(scale_in, scale_in, b.mul(dlen, scale_in)), inst.inputs["Scale"])
            return inst.outputs["Instances"]

        if self.transport_mode == "SINGLE_VECTOR":
            def_geom = build_arrow_mesh(b, 0.03, 0.08, 0.25, 12, material=in_nod.outputs["Material"])
            proto = b.switch("GEOMETRY", has_geom, def_geom, in_nod.outputs["Geometry"])

            pt_t = b.new("GeometryNodePoints")
            pt_t.inputs["Count"].default_value = 1
            b.link(p_final, pt_t.inputs["Position"])
            s_t = b.mul(u_len, scale_in)
            inst_t = b.new("GeometryNodeInstanceOnPoints")
            b.link(pt_t.outputs["Points"], inst_t.inputs["Points"])
            b.link(proto, inst_t.inputs["Instance"])
            b.link(dir_rot, inst_t.inputs["Rotation"])
            b.link(b.comb_xyz(s_t, s_t, s_t), inst_t.inputs["Scale"])
            moved_geom = inst_t.outputs["Instances"]

            pt_0 = b.new("GeometryNodePoints")
            pt_0.inputs["Count"].default_value = 1
            b.link(in_nod.outputs["Start Position"], pt_0.inputs["Position"])
            u0_len = b.vlen(in_nod.outputs["Initial Vector"])
            s_0 = b.mul(u0_len, scale_in)
            rot_0 = b.align_rotation_to_vector(in_nod.outputs["Initial Vector"], axis="Z")
            inst_0 = b.new("GeometryNodeInstanceOnPoints")
            b.link(pt_0.outputs["Points"], inst_0.inputs["Points"])
            b.link(proto, inst_0.inputs["Instance"])
            b.link(rot_0, inst_0.inputs["Rotation"])
            b.link(b.comb_xyz(s_0, s_0, s_0), inst_0.inputs["Scale"])
            ghost_geom = inst_0.outputs["Instances"]

        elif self.transport_mode == "LINEAR_FRAME":
            # Built-in basis: independently align round arrows to E1(t), E2(t) (and E3(t) if 3D Frame)
            ax1_t = _basis_arrow_at(p_final, e1_final, "axis_x")
            ax2_t = _basis_arrow_at(p_final, e2_final, "axis_y")
            if self.frame_3d:
                ax3_t = _basis_arrow_at(p_final, e3_final, "axis_z")
                builtin_moved = b.join(ax1_t, ax2_t, ax3_t)
            else:
                builtin_moved = b.join(ax1_t, ax2_t)

            # Custom Geometry: apply full 4x4 Jacobian matrix for real linear shear deformation
            scaled_mat = b.combine_matrix_cols(
                b.vscale(e1_final, scale_in),
                b.vscale(e2_final, scale_in),
                b.vscale(e3_final, scale_in),
                p_final,
            )
            custom_moved = b.transform_geom(in_nod.outputs["Geometry"], matrix=scaled_mat)
            moved_geom = b.switch("GEOMETRY", has_geom, builtin_moved, custom_moved)

            # Ghost at t=0
            ax1_0 = _basis_arrow_at(in_nod.outputs["Start Position"], b.vec_const(1.0, 0.0, 0.0), "axis_x")
            ax2_0 = _basis_arrow_at(in_nod.outputs["Start Position"], b.vec_const(0.0, 1.0, 0.0), "axis_y")
            if self.frame_3d:
                ax3_0 = _basis_arrow_at(in_nod.outputs["Start Position"], b.vec_const(0.0, 0.0, 1.0), "axis_z")
                builtin_ghost = b.join(ax1_0, ax2_0, ax3_0)
            else:
                builtin_ghost = b.join(ax1_0, ax2_0)
            custom_ghost = b.transform_geom(
                in_nod.outputs["Geometry"],
                translation=in_nod.outputs["Start Position"],
                scale=b.comb_xyz(scale_in, scale_in, scale_in),
            )
            ghost_geom = b.switch("GEOMETRY", has_geom, builtin_ghost, custom_ghost)

        else:  # NONLINEAR_FLOW
            mx = get_dg_default_material("axis_x")
            my = get_dg_default_material("axis_y")
            mz = get_dg_default_material("axis_z")
            def_geom = build_triad_mesh(b, self.frame_3d, 0.03, 0.08, 0.25, 10, mat_x=mx, mat_y=my, mat_z=mz)
            proto = b.switch("GEOMETRY", has_geom, def_geom, in_nod.outputs["Geometry"])

            centered = b.transform_geom(
                proto,
                translation=in_nod.outputs["Start Position"],
                scale=b.comb_xyz(scale_in, scale_in, scale_in),
            )
            placed0 = b.switch("GEOMETRY", in_nod.outputs["Center at Start Position"], proto, centered)
            real0 = b.new("GeometryNodeRealizeInstances")
            b.link(placed0, real0.inputs["Geometry"])

            nri = b.new("GeometryNodeRepeatInput", "Nonlin Repeat In", (200, -320))
            nro = b.new("GeometryNodeRepeatOutput", "Nonlin Repeat Out", (500, -320))
            b.pair_repeat(nri, nro)
            b.link(steps, nri.inputs["Iterations"])
            b.link(real0.outputs["Geometry"], nri.inputs["Geometry"])
            vpos = b.new("GeometryNodeInputPosition").outputs["Position"]
            vnext = build_rk4_position_step(b, field, vpos, h)
            vset = b.new("GeometryNodeSetPosition")
            b.link(nri.outputs["Geometry"], vset.inputs["Geometry"])
            b.link(vnext, vset.inputs["Position"])
            b.link(vset.outputs["Geometry"], nro.inputs["Geometry"])
            moved_geom = nro.outputs["Geometry"]
            ghost_geom = placed0

        ghost_mat = get_or_create_material("DG_Ghost_Transparent", (0.75, 0.75, 0.85, 1.0), alpha=0.35)
        ghost_geom = b.set_material(ghost_geom, ghost_mat)
        with_ghost = b.join(moved_geom, ghost_geom)
        final_geom = b.switch("GEOMETRY", in_nod.outputs["Show Initial Ghost"], moved_geom, with_ghost)

        # Store camera-rig attributes + _dg_cam_valid flag so Join Geometry order never breaks camera lookup
        v_tan = b.vnorm(b.eval_closure_vec(field, "Position", p_final, "Vector"))
        for attr_name, data_type, val_sock in (
            ("_dg_cam_valid", "BOOLEAN", True),
            ("_dg_cam_pos", "FLOAT_VECTOR", p_final),
            ("_dg_cam_tan", "FLOAT_VECTOR", v_tan),
            ("_dg_cam_e1", "FLOAT_VECTOR", b.vnorm(e1_final)),
            ("_dg_cam_e2", "FLOAT_VECTOR", b.vnorm(e2_final)),
        ):
            st = b.new("GeometryNodeStoreNamedAttribute")
            st.data_type = data_type
            st.domain = "POINT"
            b.link(final_geom, st.inputs["Geometry"])
            st.inputs["Name"].default_value = attr_name
            b._connect_or_set(st.inputs["Value"], val_sock)
            final_geom = st.outputs["Geometry"]

        b.link(final_geom, out_nod.inputs["Geometry"])
        b.link(p_final, out_nod.inputs["Position"])
        b.link(u_final, out_nod.inputs["Transported Vector"])
        b.link(u_len, out_nod.inputs["Length"])
        b.link(dir_rot, out_nod.inputs["Direction Rotation"])
        b.link(jac_mat, out_nod.inputs["Jacobian Matrix"])
        b.link(cam_rot, out_nod.inputs["Camera Frame Rotation"])
        b.end_rebuild(self)

        # Hide Initial Vector in Linear Frame & Nonlinear Flow modes to eliminate ambiguity (Item 1)
        try:
            init_vec_sock = self.inputs.get("Initial Vector")
            if init_vec_sock is not None:
                init_vec_sock.hide = self.transport_mode != "SINGLE_VECTOR"
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("active_vector")
        except Exception:
            pass
        return None

    def draw_buttons(self, context, layout):
        layout.prop(self, "transport_mode", text="")
        if self.transport_mode in {"LINEAR_FRAME", "NONLINEAR_FLOW"}:
            layout.prop(self, "frame_3d", text="3D Frame")
        return None


MODULE1_CLASSES = (
    NODEBOOSTER_NG_GN_DGFormulaVectorField,
    NODEBOOSTER_NG_GN_DGArrowPrototype,
    NODEBOOSTER_NG_GN_DGOrthogonalTriad,
    NODEBOOSTER_NG_GN_DGColoredCube,
    NODEBOOSTER_NG_GN_DGVectorField,
    NODEBOOSTER_NG_GN_DGIntegralCurve,
    NODEBOOSTER_NG_GN_DGVectorFlowTransport,
)
