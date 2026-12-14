# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Module 2: 2D Parametric Manifold Surface, Geodesics, and Parallel Transport."""

from __future__ import annotations

import ast

import bpy

from .dg_common import (
    DGCustomGroupBase,
    GNBuilder,
    build_arrow_mesh,
    build_geodesic_accel,
    build_parallel_transport_deriv,
    build_surface_christoffel,
    collect_formula_variables,
    diff_ast,
    emit_ast_scalar,
    get_dg_default_material,
    get_or_create_material,
    parse_formula_to_ast,
    substitute_ast,
)
from .dg_vector_field import _geometry_has_data
from .latex_parser import LatexError


# ---------------------------------------------------------------------------
# Node 6: DG Formula 2D Surface (UV -> Position Closure)
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGFormula2DSurface(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGFormula2DSurface"
    bl_label = "DG Formula 2D Surface"
    bl_description = (
        "使用普通数学表达式或 LaTeX 定义二维参数曲面 r(u, v) = (x(u,v), y(u,v), z(u,v)) 并封装为标准 Closure。\n"
        "• 内置参数变量：u, v（同时支持别名 theta=u, phi=v）。\n"
        "• 支持额外自由参数（自动生成 Float 接口，也可由 parameter Bundle 覆盖）。"
    )
    bl_width_default = 280
    bl_width_min = 180

    expr_x: bpy.props.StringProperty(
        name="X",
        description="x(u, v) 表达式（支持普通表达式与 LaTeX）",
        default="sin(u)*cos(v)",
        update=lambda self, ctx: self.rebuild(),
    )
    expr_y: bpy.props.StringProperty(
        name="Y",
        description="y(u, v) 表达式（支持普通表达式与 LaTeX）",
        default="sin(u)*sin(v)",
        update=lambda self, ctx: self.rebuild(),
    )
    expr_z: bpy.props.StringProperty(
        name="Z",
        description="z(u, v) 表达式（支持普通表达式与 LaTeX）",
        default="cos(u)",
        update=lambda self, ctx: self.rebuild(),
    )
    error_message: bpy.props.StringProperty(default="", options={"HIDDEN"})
    using_bundle: bpy.props.BoolProperty(default=False, options={"HIDDEN"})

    def init(self, context):
        self.width = 280
        self.rebuild()
        return None

    def draw_label(self):
        return self.label or "DG Formula 2D Surface"

    def rebuild(self):
        ng = self._ensure_tree("DGFormulaSurf")
        b = GNBuilder(ng)

        builtins = {"u", "v", "theta", "phi"}
        try:
            ast_x = parse_formula_to_ast(self.expr_x)
            ast_y = parse_formula_to_ast(self.expr_y)
            ast_z = parse_formula_to_ast(self.expr_z)
            free_vars: list[str] = []
            for tree in (ast_x, ast_y, ast_z):
                for var in collect_formula_variables(tree, builtins):
                    if var not in free_vars:
                        free_vars.append(var)
            self.error_message = ""
        except (LatexError, SyntaxError, ValueError) as exc:
            self.error_message = str(exc)
            return None

        param_in = self.inputs.get("parameter") if getattr(self, "node_tree", None) is not None else None
        use_bundle = param_in is not None and bool(param_in.links)
        self.using_bundle = use_bundle

        b.begin_rebuild(self)
        b.add_output("Surface", "NodeSocketClosure", "2D Surface closure: UV (Vector) -> Position (Vector)")
        b.add_input("parameter", "NodeSocketBundle", description="可选：接入 Parameter 节点的 Bundle 覆盖同名参数")
        for var in free_vars:
            b.add_input(var, "NodeSocketFloat", default=1.0)

        in_nod = b.new("NodeGroupInput", "Group Input", (-600, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (600, 0))

        ci = b.new("NodeClosureInput", "Closure Input", (-350, 0))
        co = b.new("NodeClosureOutput", "Closure Output", (350, 0))
        ci.pair_with_output(co)
        co.input_items.new("VECTOR", "UV")
        co.output_items.new("VECTOR", "Position")
        co.output_items.new("BOOLEAN", "HasExact")
        co.output_items.new("VECTOR", "ru")
        co.output_items.new("VECTOR", "rv")
        co.output_items.new("VECTOR", "ruu")
        co.output_items.new("VECTOR", "ruv")
        co.output_items.new("VECTOR", "rvv")

        u, v, _ = b.sep_xyz(ci.outputs["UV"])
        env: dict[str, bpy.types.NodeSocket] = {
            "u": u,
            "v": v,
            "theta": u,
            "phi": v,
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
            px = emit_ast_scalar(b, ast_x, env, memo)
            py = emit_ast_scalar(b, ast_y, env, memo)
            pz = emit_ast_scalar(b, ast_z, env, memo)
        except Exception as exc:
            self.error_message = str(exc)
            b.end_rebuild(self)
            return None

        # Symbolic 1st & 2nd partial derivatives wrt u and v (zero float32 finite-difference error!)
        has_exact_flag = True
        ru_v = rv_v = ruu_v = ruv_v = rvv_v = (0.0, 0.0, 0.0)
        try:
            uv_alias = {
                "theta": ast.Name(id="u", ctx=ast.Load()),
                "phi": ast.Name(id="v", ctx=ast.Load()),
            }
            nx = substitute_ast(ast_x, uv_alias)
            ny = substitute_ast(ast_y, uv_alias)
            nz = substitute_ast(ast_z, uv_alias)

            xu, yu, zu = diff_ast(nx, "u"), diff_ast(ny, "u"), diff_ast(nz, "u")
            xv, yv, zv = diff_ast(nx, "v"), diff_ast(ny, "v"), diff_ast(nz, "v")
            xuu, yuu, zuu = diff_ast(xu, "u"), diff_ast(yu, "u"), diff_ast(zu, "u")
            xuv, yuv, zuv = diff_ast(xu, "v"), diff_ast(yu, "v"), diff_ast(zu, "v")
            xvv, yvv, zvv = diff_ast(xv, "v"), diff_ast(yv, "v"), diff_ast(zv, "v")

            ru_v = b.comb_xyz(emit_ast_scalar(b, xu, env, memo), emit_ast_scalar(b, yu, env, memo), emit_ast_scalar(b, zu, env, memo))
            rv_v = b.comb_xyz(emit_ast_scalar(b, xv, env, memo), emit_ast_scalar(b, yv, env, memo), emit_ast_scalar(b, zv, env, memo))
            ruu_v = b.comb_xyz(emit_ast_scalar(b, xuu, env, memo), emit_ast_scalar(b, yuu, env, memo), emit_ast_scalar(b, zuu, env, memo))
            ruv_v = b.comb_xyz(emit_ast_scalar(b, xuv, env, memo), emit_ast_scalar(b, yuv, env, memo), emit_ast_scalar(b, zuv, env, memo))
            rvv_v = b.comb_xyz(emit_ast_scalar(b, xvv, env, memo), emit_ast_scalar(b, yvv, env, memo), emit_ast_scalar(b, zvv, env, memo))
        except Exception:
            has_exact_flag = False

        b.link(b.comb_xyz(px, py, pz), co.inputs["Position"])
        co.inputs["HasExact"].default_value = has_exact_flag
        b._connect_or_set(co.inputs["ru"], ru_v)
        b._connect_or_set(co.inputs["rv"], rv_v)
        b._connect_or_set(co.inputs["ruu"], ruu_v)
        b._connect_or_set(co.inputs["ruv"], ruv_v)
        b._connect_or_set(co.inputs["rvv"], rvv_v)
        b.link(co.outputs["Closure"], out_nod.inputs["Surface"])
        b.end_rebuild(self)
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        for label, prop in (("x", "expr_x"), ("y", "expr_y"), ("z", "expr_z")):
            row = col.row(align=True)
            lbl = row.row(align=True)
            lbl.ui_units_x = 1.8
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
# Node 7: DG 2D Manifold Surface
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DG2DManifoldSurface(DGCustomGroupBase):
    bl_idname = "GeometryNodeDG2DManifoldSurface"
    bl_label = "DG 2D Manifold Surface"
    bl_description = "传入二维参数曲面 Closure，生成曲面网格与可选 UV 坐标网格线"
    bl_width_default = 230

    def init(self, context):
        self.width = 230
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG 2D Manifold Surface"

    def _build(self):
        ng = self._ensure_tree("DG2DSurface")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Mesh", "NodeSocketGeometry")
        b.add_output("UV Grid", "NodeSocketGeometry")

        b.add_input("Surface", "NodeSocketClosure")
        b.add_input("U Min", "NodeSocketFloat", default=0.05)
        b.add_input("U Max", "NodeSocketFloat", default=3.0915926)
        b.add_input("V Min", "NodeSocketFloat", default=0.0)
        b.add_input("V Max", "NodeSocketFloat", default=6.2831853)
        b.add_input("Resolution U", "NodeSocketInt", default=32, min_value=2, max_value=256)
        b.add_input("Resolution V", "NodeSocketInt", default=48, min_value=2, max_value=256)
        b.add_input("Show UV Grid Lines", "NodeSocketBool", default=False)
        b.add_input("Grid Line Radius", "NodeSocketFloat", default=0.006, min_value=0.0005)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-500, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (500, 0))

        grid = b.new("GeometryNodeMeshGrid")
        grid.inputs["Size X"].default_value = 1.0
        grid.inputs["Size Y"].default_value = 1.0
        b.link(in_nod.outputs["Resolution U"], grid.inputs["Vertices X"])
        b.link(in_nod.outputs["Resolution V"], grid.inputs["Vertices Y"])

        gx, gy, _ = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
        u_fac = b.add(gx, 0.5)
        v_fac = b.add(gy, 0.5)
        u_val = b.add(in_nod.outputs["U Min"], b.mul(u_fac, b.sub(in_nod.outputs["U Max"], in_nod.outputs["U Min"])))
        v_val = b.add(in_nod.outputs["V Min"], b.mul(v_fac, b.sub(in_nod.outputs["V Max"], in_nod.outputs["V Min"])))

        r_pos = b.eval_closure_vec(in_nod.outputs["Surface"], "UV", b.comb_xyz(u_val, v_val, 0.0), "Position")

        setp = b.new("GeometryNodeSetPosition")
        b.link(grid.outputs["Mesh"], setp.inputs["Geometry"])
        b.link(r_pos, setp.inputs["Position"])

        surf_mesh = b.set_material(setp.outputs["Geometry"], in_nod.outputs["Material"])

        # Optional UV grid lines from surface edges
        m2c = b.new("GeometryNodeMeshToCurve")
        b.link(setp.outputs["Geometry"], m2c.inputs["Mesh"])
        uv_grid_mesh = b.curve_to_mesh(m2c.outputs["Curve"], in_nod.outputs["Grid Line Radius"], 6, fill_caps=False)
        grid_mat = get_or_create_material("DG_UVGrid_Line", (0.85, 0.90, 1.0, 1.0), alpha=0.45)
        uv_grid_mesh = b.set_material(uv_grid_mesh, grid_mat)

        combined = b.switch("GEOMETRY", in_nod.outputs["Show UV Grid Lines"], surf_mesh, b.join(surf_mesh, uv_grid_mesh))
        b.link(combined, out_nod.inputs["Mesh"])
        b.link(uv_grid_mesh, out_nod.inputs["UV Grid"])
        b.end_rebuild(self)
        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("manifold_surface")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Node 8: DG 2D Geodesic (RK4 in parameter space via Christoffel symbols)
# ---------------------------------------------------------------------------


def _build_geodesic_rk4_step(b: GNBuilder, surface, u, v, du, dv, h, eps):
    """Single RK4 step for geodesic ODE in (u, v) parameter space."""

    half_h = b.mul(h, 0.5)
    sixth_h = b.div(h, 6.0)

    # Stage 1
    ch1 = build_surface_christoffel(b, surface, u, v, eps)
    k1_u, k1_v = du, dv
    k1_du, k1_dv = build_geodesic_accel(b, ch1, du, dv)

    # Stage 2
    u2 = b.add(u, b.mul(k1_u, half_h))
    v2 = b.add(v, b.mul(k1_v, half_h))
    du2 = b.add(du, b.mul(k1_du, half_h))
    dv2 = b.add(dv, b.mul(k1_dv, half_h))
    ch2 = build_surface_christoffel(b, surface, u2, v2, eps)
    k2_u, k2_v = du2, dv2
    k2_du, k2_dv = build_geodesic_accel(b, ch2, du2, dv2)

    # Stage 3
    u3 = b.add(u, b.mul(k2_u, half_h))
    v3 = b.add(v, b.mul(k2_v, half_h))
    du3 = b.add(du, b.mul(k2_du, half_h))
    dv3 = b.add(dv, b.mul(k2_dv, half_h))
    ch3 = build_surface_christoffel(b, surface, u3, v3, eps)
    k3_u, k3_v = du3, dv3
    k3_du, k3_dv = build_geodesic_accel(b, ch3, du3, dv3)

    # Stage 4
    u4 = b.add(u, b.mul(k3_u, h))
    v4 = b.add(v, b.mul(k3_v, h))
    du4 = b.add(du, b.mul(k3_du, h))
    dv4 = b.add(dv, b.mul(k3_dv, h))
    ch4 = build_surface_christoffel(b, surface, u4, v4, eps)
    k4_u, k4_v = du4, dv4
    k4_du, k4_dv = build_geodesic_accel(b, ch4, du4, dv4)

    def combine(val, k1, k2, k3, k4):
        s = b.add(b.add(k1, b.mul(k2, 2.0)), b.add(b.mul(k3, 2.0), k4))
        return b.add(val, b.mul(s, sixth_h))

    return (
        combine(u, k1_u, k2_u, k3_u, k4_u),
        combine(v, k1_v, k2_v, k3_v, k4_v),
        combine(du, k1_du, k2_du, k3_du, k4_du),
        combine(dv, k1_dv, k2_dv, k3_dv, k4_dv),
        ch1,
    )


_SECOND_ORDER_EPS_TOOLTIP = (
    "Blender 几何节点为 32 位单精度浮点，黑盒 Closure 二阶导数差分最优步长为 0.01~0.02，"
    "过小会导致浮点有效数字相消误差急剧增大（接入 DG Formula 2D Surface 时自动使用精确符号偏导，不受此参数影响）"
)


def _compute_adaptive_substeps(b: GNBuilder, du, dv, h, adaptive_bool, max_sub_sock):
    """Compute adaptive micro-substep count in [1, MaxSubsteps] based on parameter speed ||(du, dv)||."""
    speed = b.math("SQRT", b.add(b.mul(du, du), b.mul(dv, dv)))
    abs_h = b.math("ABSOLUTE", h)
    # Subdivide whenever parameter displacement speed * |h| exceeds 0.04 rad/unit (tight pole protection)
    needed = b.math("CEIL", b.div(b.mul(speed, abs_h), 0.04))
    clamped = b.math("MINIMUM", b.math("MAXIMUM", needed, 1.0), b.math("MAXIMUM", max_sub_sock, 1.0))
    return b.switch("INT", adaptive_bool, 1, clamped)


def _build_adaptive_geodesic_macro_step(b: GNBuilder, surface, u, v, du, dv, h, eps, adaptive_bool, max_sub_sock):
    """Execute 1..MaxSubsteps adaptive RK4 micro-steps across macro time step *h*."""
    ch_start = build_surface_christoffel(b, surface, u, v, eps)
    sub_n = _compute_adaptive_substeps(b, du, dv, h, adaptive_bool, max_sub_sock)
    h_sub = b.div(h, b.math("MAXIMUM", sub_n, 1.0))

    sri = b.new("GeometryNodeRepeatInput")
    sro = b.new("GeometryNodeRepeatOutput")
    b.pair_repeat(sri, sro)
    sro.repeat_items.new("FLOAT", "U")
    sro.repeat_items.new("FLOAT", "V")
    sro.repeat_items.new("FLOAT", "DU")
    sro.repeat_items.new("FLOAT", "DV")

    b.link(sub_n, sri.inputs["Iterations"])
    b.link(u, sri.inputs["U"])
    b.link(v, sri.inputs["V"])
    b.link(du, sri.inputs["DU"])
    b.link(dv, sri.inputs["DV"])

    un, vn, dun, dvn, _ = _build_geodesic_rk4_step(
        b, surface, sri.outputs["U"], sri.outputs["V"], sri.outputs["DU"], sri.outputs["DV"], h_sub, eps
    )
    b.link(un, sro.inputs["U"])
    b.link(vn, sro.inputs["V"])
    b.link(dun, sro.inputs["DU"])
    b.link(dvn, sro.inputs["DV"])
    return sro.outputs["U"], sro.outputs["V"], sro.outputs["DU"], sro.outputs["DV"], ch_start


class NODEBOOSTER_NG_GN_DG2DGeodesic(DGCustomGroupBase):
    bl_idname = "GeometryNodeDG2DGeodesic"
    bl_label = "DG 2D Geodesic"
    bl_description = "自动计算参数曲面克氏符（支持符号自动求导与极点自适应加密）并用 RK4 数值积分生成二维流形测地线"
    bl_width_default = 230

    def init(self, context):
        self.width = 230
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG 2D Geodesic"

    def _build(self):
        ng = self._ensure_tree("DG2DGeodesic")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Mesh", "NodeSocketGeometry")
        b.add_output("Curve", "NodeSocketGeometry")

        b.add_input("Surface", "NodeSocketClosure")
        b.add_input("Start UV", "NodeSocketVector", default=(1.5707963, 0.0, 0.0))
        b.add_input("Initial Velocity UV", "NodeSocketVector", default=(0.5, 1.0, 0.0))
        b.add_input("Start Time", "NodeSocketFloat", default=0.0)
        b.add_input("End Time", "NodeSocketFloat", default=3.1415926)
        b.add_input("Steps", "NodeSocketInt", default=64, min_value=1, max_value=2000)
        b.add_input("Adaptive Substepping", "NodeSocketBool", default=True, description="在极点或高参数速度区自动加密 RK4 微步")
        b.add_input("Max Substeps", "NodeSocketInt", default=16, min_value=1, max_value=64)
        b.add_input("Epsilon", "NodeSocketFloat", default=0.015, min_value=0.003, max_value=0.1, description=_SECOND_ORDER_EPS_TOOLTIP)
        b.add_input("Curve Radius", "NodeSocketFloat", default=0.015, min_value=0.0005)
        b.add_input("Curve Resolution", "NodeSocketInt", default=8, min_value=3, max_value=32)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-600, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (650, 0))

        u0, v0, _ = b.sep_xyz(in_nod.outputs["Start UV"])
        du0, dv0, _ = b.sep_xyz(in_nod.outputs["Initial Velocity UV"])
        steps = b.math("MAXIMUM", in_nod.outputs["Steps"], 1.0)
        h0 = b.div(in_nod.outputs["Start Time"], steps)
        h = b.div(b.sub(in_nod.outputs["End Time"], in_nod.outputs["Start Time"]), steps)
        adapt_b = in_nod.outputs["Adaptive Substepping"]
        max_sub = in_nod.outputs["Max Substeps"]

        # Stage 1: pre-advance (u, v, du, dv) from t=0 to t=Start Time so gamma(0) = Start UV
        pre_ri = b.new("GeometryNodeRepeatInput", "Pre Geo In", (-500, 0))
        pre_ro = b.new("GeometryNodeRepeatOutput", "Pre Geo Out", (-280, 0))
        b.pair_repeat(pre_ri, pre_ro)
        pre_ro.repeat_items.new("FLOAT", "U")
        pre_ro.repeat_items.new("FLOAT", "V")
        pre_ro.repeat_items.new("FLOAT", "DU")
        pre_ro.repeat_items.new("FLOAT", "DV")
        b.link(steps, pre_ri.inputs["Iterations"])
        b.link(u0, pre_ri.inputs["U"])
        b.link(v0, pre_ri.inputs["V"])
        b.link(du0, pre_ri.inputs["DU"])
        b.link(dv0, pre_ri.inputs["DV"])

        pu_n, pv_n, pdu_n, pdv_n, _ = _build_adaptive_geodesic_macro_step(
            b,
            in_nod.outputs["Surface"],
            pre_ri.outputs["U"],
            pre_ri.outputs["V"],
            pre_ri.outputs["DU"],
            pre_ri.outputs["DV"],
            h0,
            in_nod.outputs["Epsilon"],
            adapt_b,
            max_sub,
        )
        b.link(pu_n, pre_ro.inputs["U"])
        b.link(pv_n, pre_ro.inputs["V"])
        b.link(pdu_n, pre_ro.inputs["DU"])
        b.link(pdv_n, pre_ro.inputs["DV"])

        # Stage 2: draw geodesic across [Start Time, End Time]
        mline = b.new("GeometryNodeMeshLine")
        b.link(b.add(steps, 1.0), mline.inputs["Count"])
        mline.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
        mline.inputs["Offset"].default_value = (0.0, 0.0, 0.0)

        ri = b.new("GeometryNodeRepeatInput", "Geo Repeat In", (-100, 0))
        ro = b.new("GeometryNodeRepeatOutput", "Geo Repeat Out", (280, 0))
        b.pair_repeat(ri, ro)
        ro.repeat_items.new("FLOAT", "U")
        ro.repeat_items.new("FLOAT", "V")
        ro.repeat_items.new("FLOAT", "DU")
        ro.repeat_items.new("FLOAT", "DV")

        b.link(steps, ri.inputs["Iterations"])
        b.link(mline.outputs["Mesh"], ri.inputs["Geometry"])
        b.link(pre_ro.outputs["U"], ri.inputs["U"])
        b.link(pre_ro.outputs["V"], ri.inputs["V"])
        b.link(pre_ro.outputs["DU"], ri.inputs["DU"])
        b.link(pre_ro.outputs["DV"], ri.inputs["DV"])

        u_n, v_n, du_n, dv_n, ch_cur = _build_adaptive_geodesic_macro_step(
            b,
            in_nod.outputs["Surface"],
            ri.outputs["U"],
            ri.outputs["V"],
            ri.outputs["DU"],
            ri.outputs["DV"],
            h,
            in_nod.outputs["Epsilon"],
            adapt_b,
            max_sub,
        )

        # Place vertex[Iteration] at r(u, v)
        idx = b.new("GeometryNodeInputIndex").outputs["Index"]
        sel_cur = b.compare("INT", "EQUAL", idx, ri.outputs["Iteration"])
        setp = b.new("GeometryNodeSetPosition")
        b.link(ri.outputs["Geometry"], setp.inputs["Geometry"])
        b.link(sel_cur, setp.inputs["Selection"])
        b.link(ch_cur["r"], setp.inputs["Position"])

        b.link(setp.outputs["Geometry"], ro.inputs["Geometry"])
        b.link(u_n, ro.inputs["U"])
        b.link(v_n, ro.inputs["V"])
        b.link(du_n, ro.inputs["DU"])
        b.link(dv_n, ro.inputs["DV"])

        # Place final vertex[Steps] at r(u_final, v_final)
        r_end = b.eval_closure_vec(
            in_nod.outputs["Surface"],
            "UV",
            b.comb_xyz(ro.outputs["U"], ro.outputs["V"], 0.0),
            "Position",
        )
        sel_end = b.compare("INT", "EQUAL", idx, steps)
        setp_end = b.new("GeometryNodeSetPosition")
        b.link(ro.outputs["Geometry"], setp_end.inputs["Geometry"])
        b.link(sel_end, setp_end.inputs["Selection"])
        b.link(r_end, setp_end.inputs["Position"])

        m2c = b.new("GeometryNodeMeshToCurve")
        b.link(setp_end.outputs["Geometry"], m2c.inputs["Mesh"])

        pipe = b.curve_to_mesh(
            m2c.outputs["Curve"],
            in_nod.outputs["Curve Radius"],
            in_nod.outputs["Curve Resolution"],
            fill_caps=True,
        )
        pipe = b.set_material(pipe, in_nod.outputs["Material"])

        b.link(pipe, out_nod.inputs["Mesh"])
        b.link(m2c.outputs["Curve"], out_nod.inputs["Curve"])
        b.end_rebuild(self)
        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("integral_curve")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Node 9: DG Geodesic Parallel Transport
# ---------------------------------------------------------------------------


def _build_geodesic_pt_rk4_step(b: GNBuilder, surface, u, v, du, dv, wu, wv, h, eps):
    """Synchronized RK4 step for geodesic (u,v,du,dv) and parallel transport (wu,wv)."""

    half_h = b.mul(h, 0.5)
    sixth_h = b.div(h, 6.0)

    # Stage 1
    ch1 = build_surface_christoffel(b, surface, u, v, eps)
    k1_u, k1_v = du, dv
    k1_du, k1_dv = build_geodesic_accel(b, ch1, du, dv)
    k1_wu, k1_wv = build_parallel_transport_deriv(b, ch1, du, dv, wu, wv)

    # Stage 2
    u2 = b.add(u, b.mul(k1_u, half_h))
    v2 = b.add(v, b.mul(k1_v, half_h))
    du2 = b.add(du, b.mul(k1_du, half_h))
    dv2 = b.add(dv, b.mul(k1_dv, half_h))
    wu2 = b.add(wu, b.mul(k1_wu, half_h))
    wv2 = b.add(wv, b.mul(k1_wv, half_h))
    ch2 = build_surface_christoffel(b, surface, u2, v2, eps)
    k2_u, k2_v = du2, dv2
    k2_du, k2_dv = build_geodesic_accel(b, ch2, du2, dv2)
    k2_wu, k2_wv = build_parallel_transport_deriv(b, ch2, du2, dv2, wu2, wv2)

    # Stage 3
    u3 = b.add(u, b.mul(k2_u, half_h))
    v3 = b.add(v, b.mul(k2_v, half_h))
    du3 = b.add(du, b.mul(k2_du, half_h))
    dv3 = b.add(dv, b.mul(k2_dv, half_h))
    wu3 = b.add(wu, b.mul(k2_wu, half_h))
    wv3 = b.add(wv, b.mul(k2_wv, half_h))
    ch3 = build_surface_christoffel(b, surface, u3, v3, eps)
    k3_u, k3_v = du3, dv3
    k3_du, k3_dv = build_geodesic_accel(b, ch3, du3, dv3)
    k3_wu, k3_wv = build_parallel_transport_deriv(b, ch3, du3, dv3, wu3, wv3)

    # Stage 4
    u4 = b.add(u, b.mul(k3_u, h))
    v4 = b.add(v, b.mul(k3_v, h))
    du4 = b.add(du, b.mul(k3_du, h))
    dv4 = b.add(dv, b.mul(k3_dv, h))
    wu4 = b.add(wu, b.mul(k3_wu, h))
    wv4 = b.add(wv, b.mul(k3_wv, h))
    ch4 = build_surface_christoffel(b, surface, u4, v4, eps)
    k4_u, k4_v = du4, dv4
    k4_du, k4_dv = build_geodesic_accel(b, ch4, du4, dv4)
    k4_wu, k4_wv = build_parallel_transport_deriv(b, ch4, du4, dv4, wu4, wv4)

    def combine(val, k1, k2, k3, k4):
        s = b.add(b.add(k1, b.mul(k2, 2.0)), b.add(b.mul(k3, 2.0), k4))
        return b.add(val, b.mul(s, sixth_h))

    return (
        combine(u, k1_u, k2_u, k3_u, k4_u),
        combine(v, k1_v, k2_v, k3_v, k4_v),
        combine(du, k1_du, k2_du, k3_du, k4_du),
        combine(dv, k1_dv, k2_dv, k3_dv, k4_dv),
        combine(wu, k1_wu, k2_wu, k3_wu, k4_wu),
        combine(wv, k1_wv, k2_wv, k3_wv, k4_wv),
        ch1,
    )


def _build_adaptive_pt_macro_step(b: GNBuilder, surface, u, v, du, dv, wu, wv, h, eps, adaptive_bool, max_sub_sock):
    """Execute 1..MaxSubsteps adaptive RK4 micro-steps for geodesic + parallel transport."""
    ch_start = build_surface_christoffel(b, surface, u, v, eps)
    sub_n = _compute_adaptive_substeps(b, du, dv, h, adaptive_bool, max_sub_sock)
    h_sub = b.div(h, b.math("MAXIMUM", sub_n, 1.0))

    sri = b.new("GeometryNodeRepeatInput")
    sro = b.new("GeometryNodeRepeatOutput")
    b.pair_repeat(sri, sro)
    for item_name in ("U", "V", "DU", "DV", "WU", "WV"):
        sro.repeat_items.new("FLOAT", item_name)

    b.link(sub_n, sri.inputs["Iterations"])
    for item_name, init_val in (("U", u), ("V", v), ("DU", du), ("DV", dv), ("WU", wu), ("WV", wv)):
        b.link(init_val, sri.inputs[item_name])

    un, vn, dun, dvn, wun, wvn, _ = _build_geodesic_pt_rk4_step(
        b,
        surface,
        sri.outputs["U"],
        sri.outputs["V"],
        sri.outputs["DU"],
        sri.outputs["DV"],
        sri.outputs["WU"],
        sri.outputs["WV"],
        h_sub,
        eps,
    )
    for item_name, nxt_val in (("U", un), ("V", vn), ("DU", dun), ("DV", dvn), ("WU", wun), ("WV", wvn)):
        b.link(nxt_val, sro.inputs[item_name])
    return (
        sro.outputs["U"],
        sro.outputs["V"],
        sro.outputs["DU"],
        sro.outputs["DV"],
        sro.outputs["WU"],
        sro.outputs["WV"],
        ch_start,
    )


class NODEBOOSTER_NG_GN_DGGeodesicParallelTransport(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGGeodesicParallelTransport"
    bl_label = "DG Geodesic Parallel Transport"
    bl_description = "沿二维流形测地线同步 RK4 数值求解切矢量平行移动（支持符号求导、极点自适应加密、拖影与标架旋转输出）"
    bl_width_default = 250

    def init(self, context):
        self.width = 250
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Geodesic Parallel Transport"

    def _build(self):
        ng = self._ensure_tree("DGParallelTransport")
        b = GNBuilder(ng)
        b.begin_rebuild(self)
        b.add_output("Geometry", "NodeSocketGeometry")
        b.add_output("Position", "NodeSocketVector")
        b.add_output("Transported Vector", "NodeSocketVector")
        b.add_output("Surface Normal", "NodeSocketVector")
        b.add_output("Frame Rotation", "NodeSocketRotation")

        b.add_input("Surface", "NodeSocketClosure")
        b.add_input("Start UV", "NodeSocketVector", default=(1.5707963, 0.0, 0.0))
        b.add_input("Geodesic Velocity UV", "NodeSocketVector", default=(0.5, 1.0, 0.0))
        b.add_input("Initial Tangent Vector UV", "NodeSocketVector", default=(1.0, 0.0, 0.0))
        b.add_input("Time", "NodeSocketFloat", default=1.5)
        b.add_input("Steps", "NodeSocketInt", default=64, min_value=1, max_value=2000)
        b.add_input("Adaptive Substepping", "NodeSocketBool", default=True, description="在极点或高参数速度区自动加密 RK4 微步")
        b.add_input("Max Substeps", "NodeSocketInt", default=16, min_value=1, max_value=64)
        b.add_input("Epsilon", "NodeSocketFloat", default=0.015, min_value=0.003, max_value=0.1, description=_SECOND_ORDER_EPS_TOOLTIP)
        b.add_input("Geometry", "NodeSocketGeometry", description="可选自定义几何体（未连时使用默认箭头）")
        b.add_input("Arrow Scale", "NodeSocketFloat", default=0.5, min_value=0.0)
        b.add_input("Show Initial Ghost", "NodeSocketBool", default=False)
        b.add_input("Show Trail", "NodeSocketBool", default=False)
        b.add_input("Trail Interval", "NodeSocketInt", default=8, min_value=1, max_value=256)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-650, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (750, 0))

        u0, v0, _ = b.sep_xyz(in_nod.outputs["Start UV"])
        du0, dv0, _ = b.sep_xyz(in_nod.outputs["Geodesic Velocity UV"])
        wu0, wv0, _ = b.sep_xyz(in_nod.outputs["Initial Tangent Vector UV"])
        steps = b.math("MAXIMUM", in_nod.outputs["Steps"], 1.0)
        h = b.div(in_nod.outputs["Time"], steps)
        eps = in_nod.outputs["Epsilon"]
        surface = in_nod.outputs["Surface"]
        scale_in = in_nod.outputs["Arrow Scale"]

        def_arrow = build_arrow_mesh(b, 0.03, 0.08, 0.25, 10, material=in_nod.outputs["Material"])
        has_geom = _geometry_has_data(b, in_nod.outputs["Geometry"])
        proto = b.switch("GEOMETRY", has_geom, def_arrow, in_nod.outputs["Geometry"])

        def instance_vec_at(pos_vec, tang_vec, norm_vec, geom_proto):
            pt = b.new("GeometryNodePoints")
            pt.inputs["Count"].default_value = 1
            b.link(pos_vec, pt.inputs["Position"])
            rot = b.axes_to_rotation(tang_vec, norm_vec, primary_axis="Z", secondary_axis="Y")
            s = b.mul(b.vlen(tang_vec), scale_in)
            inst = b.new("GeometryNodeInstanceOnPoints")
            b.link(pt.outputs["Points"], inst.inputs["Points"])
            b.link(geom_proto, inst.inputs["Instance"])
            b.link(rot, inst.inputs["Rotation"])
            b.link(b.comb_xyz(s, s, s), inst.inputs["Scale"])
            return inst.outputs["Instances"], rot

        ri = b.new("GeometryNodeRepeatInput", "PT Repeat In", (-300, 0))
        ro = b.new("GeometryNodeRepeatOutput", "PT Repeat Out", (250, 0))
        b.pair_repeat(ri, ro)
        ro.repeat_items.new("FLOAT", "U")
        ro.repeat_items.new("FLOAT", "V")
        ro.repeat_items.new("FLOAT", "DU")
        ro.repeat_items.new("FLOAT", "DV")
        ro.repeat_items.new("FLOAT", "WU")
        ro.repeat_items.new("FLOAT", "WV")

        b.link(steps, ri.inputs["Iterations"])
        b.link(u0, ri.inputs["U"])
        b.link(v0, ri.inputs["V"])
        b.link(du0, ri.inputs["DU"])
        b.link(dv0, ri.inputs["DV"])
        b.link(wu0, ri.inputs["WU"])
        b.link(wv0, ri.inputs["WV"])

        u_n, v_n, du_n, dv_n, wu_n, wv_n, ch_cur = _build_adaptive_pt_macro_step(
            b,
            surface,
            ri.outputs["U"],
            ri.outputs["V"],
            ri.outputs["DU"],
            ri.outputs["DV"],
            ri.outputs["WU"],
            ri.outputs["WV"],
            h,
            eps,
            in_nod.outputs["Adaptive Substepping"],
            in_nod.outputs["Max Substeps"],
        )

        # Optional trail snapshot every Trail Interval iterations
        trail_int = b.math("MAXIMUM", in_nod.outputs["Trail Interval"], 1.0)
        rem = b.math("MODULO", ri.outputs["Iteration"], trail_int)
        on_step = b.compare("FLOAT", "LESS_THAN", rem, 0.5)
        w_cur = b.vadd(b.vscale(ch_cur["r_u"], ri.outputs["WU"]), b.vscale(ch_cur["r_v"], ri.outputs["WV"]))
        trail_inst, _ = instance_vec_at(ch_cur["r"], w_cur, ch_cur["normal"], proto)
        trail_mat = get_or_create_material("DG_PT_Trail", (0.75, 0.80, 0.95, 1.0), alpha=0.45)
        trail_inst = b.set_material(trail_inst, trail_mat)
        trail_next = b.switch(
            "GEOMETRY",
            b.math("MULTIPLY", in_nod.outputs["Show Trail"], on_step),
            ri.outputs["Geometry"],
            b.join(ri.outputs["Geometry"], trail_inst),
        )

        b.link(trail_next, ro.inputs["Geometry"])
        b.link(u_n, ro.inputs["U"])
        b.link(v_n, ro.inputs["V"])
        b.link(du_n, ro.inputs["DU"])
        b.link(dv_n, ro.inputs["DV"])
        b.link(wu_n, ro.inputs["WU"])
        b.link(wv_n, ro.inputs["WV"])

        # Final evaluation at (u_final, v_final)
        ch_end = build_surface_christoffel(b, surface, ro.outputs["U"], ro.outputs["V"], eps)
        p_final = ch_end["r"]
        n_final = ch_end["normal"]
        w_final = b.vadd(b.vscale(ch_end["r_u"], ro.outputs["WU"]), b.vscale(ch_end["r_v"], ro.outputs["WV"]))
        v_geo = b.vnorm(b.vadd(b.vscale(ch_end["r_u"], ro.outputs["DU"]), b.vscale(ch_end["r_v"], ro.outputs["DV"])))

        moved_geom, frame_rot = instance_vec_at(p_final, w_final, n_final, proto)

        # Optional initial ghost at t=0
        ch_0 = build_surface_christoffel(b, surface, u0, v0, eps)
        w_0 = b.vadd(b.vscale(ch_0["r_u"], wu0), b.vscale(ch_0["r_v"], wv0))
        ghost_geom, _ = instance_vec_at(ch_0["r"], w_0, ch_0["normal"], proto)
        ghost_mat = get_or_create_material("DG_Ghost_Transparent", (0.75, 0.75, 0.85, 1.0), alpha=0.35)
        ghost_geom = b.set_material(ghost_geom, ghost_mat)

        out_geom = b.join(moved_geom, ro.outputs["Geometry"])
        out_geom = b.switch("GEOMETRY", in_nod.outputs["Show Initial Ghost"], out_geom, b.join(out_geom, ghost_geom))

        # Store camera-rig attributes + _dg_cam_valid flag for first-person/third-person geodesic camera
        for attr_name, data_type, val_sock in (
            ("_dg_cam_valid", "BOOLEAN", True),
            ("_dg_cam_pos", "FLOAT_VECTOR", p_final),
            ("_dg_cam_tan", "FLOAT_VECTOR", v_geo),
            ("_dg_cam_e1", "FLOAT_VECTOR", b.vnorm(w_final)),
            ("_dg_cam_e2", "FLOAT_VECTOR", n_final),
        ):
            st = b.new("GeometryNodeStoreNamedAttribute")
            st.data_type = data_type
            st.domain = "POINT"
            b.link(out_geom, st.inputs["Geometry"])
            st.inputs["Name"].default_value = attr_name
            b._connect_or_set(st.inputs["Value"], val_sock)
            out_geom = st.outputs["Geometry"]

        b.link(out_geom, out_nod.inputs["Geometry"])
        b.link(p_final, out_nod.inputs["Position"])
        b.link(w_final, out_nod.inputs["Transported Vector"])
        b.link(n_final, out_nod.inputs["Surface Normal"])
        b.link(frame_rot, out_nod.inputs["Frame Rotation"])
        b.end_rebuild(self)
        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("active_vector")
        except Exception:
            pass


MODULE2_CLASSES = (
    NODEBOOSTER_NG_GN_DGFormula2DSurface,
    NODEBOOSTER_NG_GN_DG2DManifoldSurface,
    NODEBOOSTER_NG_GN_DG2DGeodesic,
    NODEBOOSTER_NG_GN_DGGeodesicParallelTransport,
)
