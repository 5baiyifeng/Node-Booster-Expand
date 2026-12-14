# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Module 3: Built-in & Custom Coordinate Systems, Coordinate Lines, Sample Points, and Basis Vectors."""

from __future__ import annotations

import math

import bpy

from .dg_common import (
    DGCustomGroupBase,
    GNBuilder,
    build_arrow_mesh,
    get_dg_default_material,
)


def _remap_unit(b: GNBuilder, t, vmin, vmax):
    """Map t in [0, 1] to [vmin, vmax]."""
    return b.add(vmin, b.mul(t, b.sub(vmax, vmin)))


def _make_line_family_2d(b: GNBuilder, vary_axis: int, subdivs, count_other):
    """Create a set of polylines in unit square [0, 1] x [0, 1].

    vary_axis == 0: count_other horizontal lines (varying X in [0,1], fixed Y_j in [0,1]).
    vary_axis == 1: count_other vertical lines (varying Y in [0,1], fixed X_i in [0,1]).
    """

    sub = b.math("MAXIMUM", subdivs, 2.0)
    cnt = b.math("MAXIMUM", count_other, 1.0)
    step_sub = b.div(1.0, b.sub(sub, 1.0))
    step_cnt = b.div(1.0, b.math("MAXIMUM", b.sub(cnt, 1.0), 1.0))

    line = b.new("GeometryNodeMeshLine")
    b.link(sub, line.inputs["Count"])
    line.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    if vary_axis == 0:
        b.link(b.comb_xyz(step_sub, 0.0, 0.0), line.inputs["Offset"])
    else:
        b.link(b.comb_xyz(0.0, step_sub, 0.0), line.inputs["Offset"])

    seeds = b.new("GeometryNodeMeshLine")
    b.link(cnt, seeds.inputs["Count"])
    seeds.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    if vary_axis == 0:
        b.link(b.comb_xyz(0.0, step_cnt, 0.0), seeds.inputs["Offset"])
    else:
        b.link(b.comb_xyz(step_cnt, 0.0, 0.0), seeds.inputs["Offset"])

    inst = b.new("GeometryNodeInstanceOnPoints")
    b.link(seeds.outputs["Mesh"], inst.inputs["Points"])
    b.link(line.outputs["Mesh"], inst.inputs["Instance"])
    real = b.new("GeometryNodeRealizeInstances")
    b.link(inst.outputs["Instances"], real.inputs["Geometry"])
    return real.outputs["Geometry"]


def _make_line_family_3d(b: GNBuilder, vary_axis: int, subdivs, count_a, count_b):
    """Create polylines in unit cube [0, 1]^3 varying along *vary_axis* (0=X, 1=Y, 2=Z)."""

    sub = b.math("MAXIMUM", subdivs, 2.0)
    ca = b.math("MAXIMUM", count_a, 1.0)
    cb = b.math("MAXIMUM", count_b, 1.0)
    step_sub = b.div(1.0, b.sub(sub, 1.0))
    step_a = b.div(1.0, b.math("MAXIMUM", b.sub(ca, 1.0), 1.0))
    step_b = b.div(1.0, b.math("MAXIMUM", b.sub(cb, 1.0), 1.0))

    line = b.new("GeometryNodeMeshLine")
    b.link(sub, line.inputs["Count"])
    line.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    if vary_axis == 0:
        b.link(b.comb_xyz(step_sub, 0.0, 0.0), line.inputs["Offset"])
        off_a = b.comb_xyz(0.0, step_a, 0.0)
        off_b = b.comb_xyz(0.0, 0.0, step_b)
    elif vary_axis == 1:
        b.link(b.comb_xyz(0.0, step_sub, 0.0), line.inputs["Offset"])
        off_a = b.comb_xyz(step_a, 0.0, 0.0)
        off_b = b.comb_xyz(0.0, 0.0, step_b)
    else:
        b.link(b.comb_xyz(0.0, 0.0, step_sub), line.inputs["Offset"])
        off_a = b.comb_xyz(step_a, 0.0, 0.0)
        off_b = b.comb_xyz(0.0, step_b, 0.0)

    # Build 2D seed grid via nested MeshLine instancing
    line_a = b.new("GeometryNodeMeshLine")
    b.link(ca, line_a.inputs["Count"])
    line_a.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    b.link(off_a, line_a.inputs["Offset"])

    line_b = b.new("GeometryNodeMeshLine")
    b.link(cb, line_b.inputs["Count"])
    line_b.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    b.link(off_b, line_b.inputs["Offset"])

    inst_ab = b.new("GeometryNodeInstanceOnPoints")
    b.link(line_b.outputs["Mesh"], inst_ab.inputs["Points"])
    b.link(line_a.outputs["Mesh"], inst_ab.inputs["Instance"])
    real_ab = b.new("GeometryNodeRealizeInstances")
    b.link(inst_ab.outputs["Instances"], real_ab.inputs["Geometry"])

    inst = b.new("GeometryNodeInstanceOnPoints")
    b.link(real_ab.outputs["Geometry"], inst.inputs["Points"])
    b.link(line.outputs["Mesh"], inst.inputs["Instance"])
    real = b.new("GeometryNodeRealizeInstances")
    b.link(inst.outputs["Instances"], real.inputs["Geometry"])
    return real.outputs["Geometry"]


def _make_sample_grid_unit(b: GNBuilder, c1, c2, c3, is_3d: bool):
    """Create unit [0, 1]^2 or [0, 1]^3 sample points."""

    n1 = b.math("MAXIMUM", c1, 1.0)
    n2 = b.math("MAXIMUM", c2, 1.0)
    s1 = b.div(1.0, b.math("MAXIMUM", b.sub(n1, 1.0), 1.0))
    s2 = b.div(1.0, b.math("MAXIMUM", b.sub(n2, 1.0), 1.0))

    l1 = b.new("GeometryNodeMeshLine")
    b.link(n1, l1.inputs["Count"])
    l1.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    b.link(b.comb_xyz(s1, 0.0, 0.0), l1.inputs["Offset"])

    l2 = b.new("GeometryNodeMeshLine")
    b.link(n2, l2.inputs["Count"])
    l2.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    b.link(b.comb_xyz(0.0, s2, 0.0), l2.inputs["Offset"])

    inst12 = b.new("GeometryNodeInstanceOnPoints")
    b.link(l2.outputs["Mesh"], inst12.inputs["Points"])
    b.link(l1.outputs["Mesh"], inst12.inputs["Instance"])
    real12 = b.new("GeometryNodeRealizeInstances")
    b.link(inst12.outputs["Instances"], real12.inputs["Geometry"])
    pts = real12.outputs["Geometry"]

    if is_3d:
        n3 = b.math("MAXIMUM", c3, 1.0)
        s3 = b.div(1.0, b.math("MAXIMUM", b.sub(n3, 1.0), 1.0))
        l3 = b.new("GeometryNodeMeshLine")
        b.link(n3, l3.inputs["Count"])
        l3.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
        b.link(b.comb_xyz(0.0, 0.0, s3), l3.inputs["Offset"])
        inst123 = b.new("GeometryNodeInstanceOnPoints")
        b.link(l3.outputs["Mesh"], inst123.inputs["Points"])
        b.link(pts, inst123.inputs["Instance"])
        real123 = b.new("GeometryNodeRealizeInstances")
        b.link(inst123.outputs["Instances"], real123.inputs["Geometry"])
        pts = real123.outputs["Geometry"]

    m2p = b.new("GeometryNodeMeshToPoints")
    b.link(pts, m2p.inputs["Mesh"])
    return m2p.outputs["Points"]


def _eval_parametric_map(b: GNBuilder, coord_type: str, c1, c2, c3, closure_sock):
    """Map coordinate triple (c1, c2, c3) -> world (x, y, z)."""

    if coord_type == "CARTESIAN":
        return b.comb_xyz(c1, c2, c3)

    if coord_type == "POLAR":
        # c1 = r, c2 = theta
        x = b.mul(c1, b.math("COSINE", c2))
        y = b.mul(c1, b.math("SINE", c2))
        return b.comb_xyz(x, y, 0.0)

    if coord_type == "CYLINDRICAL":
        # c1 = rho, c2 = phi, c3 = z
        x = b.mul(c1, b.math("COSINE", c2))
        y = b.mul(c1, b.math("SINE", c2))
        return b.comb_xyz(x, y, c3)

    if coord_type == "SPHERICAL":
        # c1 = r, c2 = theta (polar), c3 = phi (azimuth)
        sin_t = b.math("SINE", c2)
        cos_t = b.math("COSINE", c2)
        cos_p = b.math("COSINE", c3)
        sin_p = b.math("SINE", c3)
        x = b.mul(c1, b.mul(sin_t, cos_p))
        y = b.mul(c1, b.mul(sin_t, sin_p))
        z = b.mul(c1, cos_t)
        return b.comb_xyz(x, y, z)

    # CUSTOM_PARAMETRIC: Closure(Position=(c1, c2, c3)) -> Vector=(x, y, z)
    return b.eval_closure_vec(closure_sock, "Position", b.comb_xyz(c1, c2, c3), "Vector")


def _implicit_grad(b: GNBuilder, closure_sock, p, comp_idx: int, eps=1e-3):
    """Gradient of scalar component comp_idx (0, 1, 2) of Closure(p).

    Uses exact symbolic Jacobian columns (Jx, Jy, Jz) when the upstream
    Closure provides ``HasExact == True``, falling back to central differences.
    """

    res = b.eval_closure(
        closure_sock,
        [("VECTOR", "Position", p)],
        [
            ("VECTOR", "Vector"),
            ("BOOLEAN", "HasExact"),
            ("VECTOR", "Jx"),
            ("VECTOR", "Jy"),
            ("VECTOR", "Jz"),
        ],
    )
    jx_c = b.sep_xyz(res["Jx"])[comp_idx]
    jy_c = b.sep_xyz(res["Jy"])[comp_idx]
    jz_c = b.sep_xyz(res["Jz"])[comp_idx]
    exact_g = b.comb_xyz(jx_c, jy_c, jz_c)

    inv_2e = 0.5 / eps
    dx = b.vec_const(eps, 0.0, 0.0)
    dy = b.vec_const(0.0, eps, 0.0)
    dz = b.vec_const(0.0, 0.0, eps)

    def get_c(pt):
        v = b.eval_closure_vec(closure_sock, "Position", pt, "Vector")
        cx, cy, cz = b.sep_xyz(v)
        return (cx, cy, cz)[comp_idx]

    gx = b.mul(b.sub(get_c(b.vadd(p, dx)), get_c(b.vsub(p, dx))), inv_2e)
    gy = b.mul(b.sub(get_c(b.vadd(p, dy)), get_c(b.vsub(p, dy))), inv_2e)
    gz = b.mul(b.sub(get_c(b.vadd(p, dz)), get_c(b.vsub(p, dz))), inv_2e)
    fd_g = b.comb_xyz(gx, gy, gz)
    return b.switch("VECTOR", res["HasExact"], fd_g, exact_g)


def _implicit_tangent_2d(b: GNBuilder, closure_sock, p, comp_idx: int):
    """Unit tangent (-df/dy, df/dx, 0) along 2D level curve f(x,y) = const."""

    g = _implicit_grad(b, closure_sock, p, comp_idx)
    gx, gy, _ = b.sep_xyz(g)
    raw = b.comb_xyz(b.mul(gy, -1.0), gx, 0.0)
    glen = b.vlen(raw)
    is_zero = b.compare("FLOAT", "LESS_THAN", glen, 1e-6)
    return b.switch("VECTOR", is_zero, b.vnorm(raw), (0.0, 0.0, 0.0))


def _implicit_tangent_3d(b: GNBuilder, closure_sock, p, family_idx: int):
    """Unit tangent along 3D intersection curve of the other two level surfaces."""

    idx_a, idx_b = ((1, 2), (2, 0), (0, 1))[family_idx]
    ga = _implicit_grad(b, closure_sock, p, idx_a)
    gb = _implicit_grad(b, closure_sock, p, idx_b)
    raw = b.vcross(ga, gb)
    glen = b.vlen(raw)
    is_zero = b.compare("FLOAT", "LESS_THAN", glen, 1e-6)
    return b.switch("VECTOR", is_zero, b.vnorm(raw), (0.0, 0.0, 0.0))


def _newton_project_2d(b: GNBuilder, closure_sock, pt, c0_vec, comp_idx: int):
    """Single branchless Newton orthogonal projection onto 2D level curve f(x,y) = c0."""

    f_vec = b.eval_closure_vec(closure_sock, "Position", pt, "Vector")
    f_val = b.sep_xyz(f_vec)[comp_idx]
    c0_val = b.sep_xyz(c0_vec)[comp_idx]
    err = b.sub(f_val, c0_val)

    grad = _implicit_grad(b, closure_sock, pt, comp_idx)
    gx, gy, _ = b.sep_xyz(grad)
    grad_2d = b.comb_xyz(gx, gy, 0.0)
    g2 = b.math("MAXIMUM", b.vdot(grad_2d, grad_2d), 1e-8)
    step = b.vscale(grad_2d, b.div(err, g2))
    return b.vsub(pt, step)


def _newton_project_3d(b: GNBuilder, closure_sock, pt, c0_vec, family_idx: int):
    """Minimum-norm 2x2 Gram-matrix Newton projection onto intersection f_a = c_a0, f_b = c_b0."""

    idx_a, idx_b = ((1, 2), (2, 0), (0, 1))[family_idx]
    f_comps = b.sep_xyz(b.eval_closure_vec(closure_sock, "Position", pt, "Vector"))
    c0_comps = b.sep_xyz(c0_vec)
    err_a = b.sub(f_comps[idx_a], c0_comps[idx_a])
    err_b = b.sub(f_comps[idx_b], c0_comps[idx_b])

    ga = _implicit_grad(b, closure_sock, pt, idx_a)
    gb = _implicit_grad(b, closure_sock, pt, idx_b)
    g11 = b.vdot(ga, ga)
    g12 = b.vdot(ga, gb)
    g22 = b.vdot(gb, gb)
    det = b.math("MAXIMUM", b.sub(b.mul(g11, g22), b.mul(g12, g12)), 1e-10)
    inv_det = b.div(1.0, det)

    lam_a = b.mul(b.sub(b.mul(g22, err_a), b.mul(g12, err_b)), inv_det)
    lam_b = b.mul(b.sub(b.mul(g11, err_b), b.mul(g12, err_a)), inv_det)
    corr = b.vadd(b.vscale(ga, lam_a), b.vscale(gb, lam_b))
    return b.vsub(pt, corr)


def _trace_implicit_family(b: GNBuilder, closure_sock, seeds_geom, family_idx: int, is_3d: bool, steps_sock, step_len_sock):
    """Trace level curves from *seeds_geom* using RK4 + 2-step Newton Level-Set Corrector."""

    steps = b.math("MAXIMUM", steps_sock, 2.0)
    pts_per_curve = b.add(steps, 1.0)
    h = step_len_sock
    half_h = b.mul(h, 0.5)
    sixth_h = b.div(h, 6.0)

    mline = b.new("GeometryNodeMeshLine")
    b.link(pts_per_curve, mline.inputs["Count"])
    mline.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
    mline.inputs["Offset"].default_value = (0.0, 0.0, 0.0)

    inst = b.new("GeometryNodeInstanceOnPoints")
    b.link(seeds_geom, inst.inputs["Points"])
    b.link(mline.outputs["Mesh"], inst.inputs["Instance"])
    real = b.new("GeometryNodeRealizeInstances")
    b.link(inst.outputs["Instances"], real.inputs["Geometry"])

    # Record initial level-set value c0 = Closure(p0) on every vertex before stepping
    p_seed = b.new("GeometryNodeInputPosition").outputs["Position"]
    c0_init = b.eval_closure_vec(closure_sock, "Position", p_seed, "Vector")
    st_c0 = b.new("GeometryNodeStoreNamedAttribute")
    st_c0.data_type = "FLOAT_VECTOR"
    st_c0.domain = "POINT"
    b.link(real.outputs["Geometry"], st_c0.inputs["Geometry"])
    st_c0.inputs["Name"].default_value = "_dg_c0"
    b.link(c0_init, st_c0.inputs["Value"])

    ri = b.new("GeometryNodeRepeatInput")
    ro = b.new("GeometryNodeRepeatOutput")
    b.pair_repeat(ri, ro)
    b.link(steps, ri.inputs["Iterations"])
    b.link(st_c0.outputs["Geometry"], ri.inputs["Geometry"])

    idx = b.new("GeometryNodeInputIndex").outputs["Index"]
    local_idx = b.math("MODULO", idx, pts_per_curve)
    sel = b.compare("FLOAT", "GREATER_THAN", local_idx, ri.outputs["Iteration"])
    pos = b.new("GeometryNodeInputPosition").outputs["Position"]

    rd_c0 = b.new("GeometryNodeInputNamedAttribute")
    rd_c0.data_type = "FLOAT_VECTOR"
    rd_c0.inputs["Name"].default_value = "_dg_c0"
    c0_attr = rd_c0.outputs["Attribute"]

    def tang(pt):
        if is_3d:
            return _implicit_tangent_3d(b, closure_sock, pt, family_idx)
        return _implicit_tangent_2d(b, closure_sock, pt, family_idx)

    k1 = tang(pos)
    k2 = tang(b.vadd(pos, b.vscale(k1, half_h)))
    k3 = tang(b.vadd(pos, b.vscale(k2, half_h)))
    k4 = tang(b.vadd(pos, b.vscale(k3, h)))
    p_pred = b.vadd(
        pos,
        b.vscale(b.vadd(b.vadd(k1, b.vscale(k2, 2.0)), b.vadd(b.vscale(k3, 2.0), k4)), sixth_h),
    )

    # 2 iterations of Newton Level-Set Orthogonal Projection eliminate open-loop drift
    p_corr = p_pred
    for _ in range(2):
        if is_3d:
            p_corr = _newton_project_3d(b, closure_sock, p_corr, c0_attr, family_idx)
        else:
            p_corr = _newton_project_2d(b, closure_sock, p_corr, c0_attr, family_idx)

    setp = b.new("GeometryNodeSetPosition")
    b.link(ri.outputs["Geometry"], setp.inputs["Geometry"])
    b.link(sel, setp.inputs["Selection"])
    b.link(p_corr, setp.inputs["Position"])
    b.link(setp.outputs["Geometry"], ro.inputs["Geometry"])

    m2c = b.new("GeometryNodeMeshToCurve")
    b.link(ro.outputs["Geometry"], m2c.inputs["Mesh"])
    return m2c.outputs["Curve"]


# ---------------------------------------------------------------------------
# Node 10: DG Coordinate System & Lines
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGCoordinateSystem(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGCoordinateSystem"
    bl_label = "DG Coordinate System & Lines"
    bl_description = (
        "内置笛卡尔、极坐标、柱坐标、球坐标及自定义参数/隐式曲线坐标系。\n"
        "输出可调粗细/透明度的坐标线网格、原始曲线、坐标交点采样点集（可直接连入 DG Vector Field）与局部基矢。"
    )
    bl_width_default = 250

    coord_type: bpy.props.EnumProperty(
        name="Coordinate Type",
        description="坐标系类型",
        items=[
            ("CARTESIAN", "Cartesian", "笛卡尔坐标系 (x, y) / (x, y, z)"),
            ("POLAR", "Polar (2D)", "极坐标系 (r, θ)"),
            ("CYLINDRICAL", "Cylindrical (3D)", "柱坐标系 (ρ, φ, z)"),
            ("SPHERICAL", "Spherical (3D)", "球坐标系 (r, θ, φ)"),
            ("CUSTOM_PARAMETRIC", "Custom Parametric", "自定义参数坐标 r(x¹, x², x³)"),
            ("CUSTOM_IMPLICIT", "Custom Implicit", "自定义正变换坐标 x^μ(x, y, z) 等值坐标线"),
        ],
        default="POLAR",
        update=lambda self, ctx: self._build(),
    )
    is_3d: bpy.props.BoolProperty(
        name="3D Mode",
        description="在笛卡尔或自定义坐标系下启用三维模式",
        default=False,
        update=lambda self, ctx: self._build(),
    )

    def init(self, context):
        self.width = 250
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Coordinate System & Lines"

    def _effective_3d(self) -> bool:
        if self.coord_type == "POLAR":
            return False
        if self.coord_type in {"CYLINDRICAL", "SPHERICAL"}:
            return True
        return bool(self.is_3d)

    def _default_ranges(self):
        if self.coord_type == "POLAR":
            return (0.5, 3.0, 6, 0.0, 2.0 * math.pi, 13, 0.0, 0.0, 1)
        if self.coord_type == "CYLINDRICAL":
            return (0.5, 2.5, 4, 0.0, 2.0 * math.pi, 9, -2.0, 2.0, 5)
        if self.coord_type == "SPHERICAL":
            return (1.0, 2.5, 3, 0.25, math.pi - 0.25, 6, 0.0, 2.0 * math.pi, 9)
        return (-2.0, 2.0, 5, -2.0, 2.0, 5, -2.0, 2.0, 5)

    def _build(self):
        ng = self._ensure_tree("DGCoordSys")
        b = GNBuilder(ng)
        is_3d = self._effective_3d()
        d1_min, d1_max, d1_cnt, d2_min, d2_max, d2_cnt, d3_min, d3_max, d3_cnt = self._default_ranges()

        b.begin_rebuild(self)
        b.add_output("Lines Mesh", "NodeSocketGeometry")
        b.add_output("Lines Curve", "NodeSocketGeometry")
        b.add_output("Sample Points", "NodeSocketGeometry")
        b.add_output("Basis Vectors", "NodeSocketGeometry")

        if self.coord_type in {"CUSTOM_PARAMETRIC", "CUSTOM_IMPLICIT"}:
            b.add_input("Coordinate Map", "NodeSocketClosure", description="Closure: Position -> Vector")

        b.add_input("Min 1", "NodeSocketFloat", default=d1_min)
        b.add_input("Max 1", "NodeSocketFloat", default=d1_max)
        b.add_input("Count 1", "NodeSocketInt", default=d1_cnt, min_value=1, max_value=128)
        b.add_input("Min 2", "NodeSocketFloat", default=d2_min)
        b.add_input("Max 2", "NodeSocketFloat", default=d2_max)
        b.add_input("Count 2", "NodeSocketInt", default=d2_cnt, min_value=1, max_value=128)
        if is_3d:
            b.add_input("Min 3", "NodeSocketFloat", default=d3_min)
            b.add_input("Max 3", "NodeSocketFloat", default=d3_max)
            b.add_input("Count 3", "NodeSocketInt", default=d3_cnt, min_value=1, max_value=128)

        b.add_input("Subdivisions", "NodeSocketInt", default=32, min_value=2, max_value=256)
        if self.coord_type == "CUSTOM_IMPLICIT":
            b.add_input("Step Length", "NodeSocketFloat", default=0.08, min_value=0.001, max_value=2.0)

        b.add_input("Line Radius", "NodeSocketFloat", default=0.008, min_value=0.0005)
        b.add_input("Show Main Axes", "NodeSocketBool", default=False)
        b.add_input("Show Basis Vectors", "NodeSocketBool", default=False)
        b.add_input("Basis Scale", "NodeSocketFloat", default=0.25, min_value=0.01)
        b.add_input("Axis 1 Material", "NodeSocketMaterial")
        b.add_input("Axis 2 Material", "NodeSocketMaterial")
        if is_3d:
            b.add_input("Axis 3 Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-650, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (750, 0))

        closure_sock = in_nod.outputs["Coordinate Map"] if "Coordinate Map" in in_nod.outputs else None
        c1_min, c1_max, c1_cnt = in_nod.outputs["Min 1"], in_nod.outputs["Max 1"], in_nod.outputs["Count 1"]
        c2_min, c2_max, c2_cnt = in_nod.outputs["Min 2"], in_nod.outputs["Max 2"], in_nod.outputs["Count 2"]
        c3_min = in_nod.outputs["Min 3"] if is_3d else 0.0
        c3_max = in_nod.outputs["Max 3"] if is_3d else 0.0
        c3_cnt = in_nod.outputs["Count 3"] if is_3d else 1
        subdivs = in_nod.outputs["Subdivisions"]
        radius = in_nod.outputs["Line Radius"]

        # Build Sample Points
        unit_pts = _make_sample_grid_unit(b, c1_cnt, c2_cnt, c3_cnt, is_3d)
        ux, uy, uz = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
        p1 = _remap_unit(b, ux, c1_min, c1_max)
        p2 = _remap_unit(b, uy, c2_min, c2_max)
        p3 = _remap_unit(b, uz, c3_min, c3_max) if is_3d else b.val(0.0)

        if self.coord_type == "CUSTOM_IMPLICIT":
            world_pts_pos = b.comb_xyz(p1, p2, p3)
        else:
            world_pts_pos = _eval_parametric_map(b, self.coord_type, p1, p2, p3, closure_sock)

        set_pts = b.new("GeometryNodeSetPosition")
        b.link(unit_pts, set_pts.inputs["Geometry"])
        b.link(world_pts_pos, set_pts.inputs["Position"])
        sample_pts = set_pts.outputs["Geometry"]

        # Build Coordinate Lines (Curves + Meshes)
        curves = []
        meshes = []
        mats = [in_nod.outputs["Axis 1 Material"], in_nod.outputs["Axis 2 Material"]]
        if is_3d:
            mats.append(in_nod.outputs["Axis 3 Material"])

        if self.coord_type == "CUSTOM_IMPLICIT":
            step_len = in_nod.outputs["Step Length"]
            num_fam = 3 if is_3d else 2
            for f_idx in range(num_fam):
                crv = _trace_implicit_family(b, closure_sock, sample_pts, f_idx, is_3d, subdivs, step_len)
                curves.append(crv)
                m = b.curve_to_mesh(crv, radius, 6, fill_caps=False)
                m = b.set_material(m, mats[f_idx])
                meshes.append(m)
        else:
            def map_mesh_unit_to_world(unit_mesh):
                mx, my, mz = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
                mc1 = _remap_unit(b, mx, c1_min, c1_max)
                mc2 = _remap_unit(b, my, c2_min, c2_max)
                mc3 = _remap_unit(b, mz, c3_min, c3_max) if is_3d else b.val(0.0)
                wpos = _eval_parametric_map(b, self.coord_type, mc1, mc2, mc3, closure_sock)
                sp = b.new("GeometryNodeSetPosition")
                b.link(unit_mesh, sp.inputs["Geometry"])
                b.link(wpos, sp.inputs["Position"])
                m2c = b.new("GeometryNodeMeshToCurve")
                b.link(sp.outputs["Geometry"], m2c.inputs["Mesh"])
                return m2c.outputs["Curve"]

            if not is_3d:
                fam0 = map_mesh_unit_to_world(_make_line_family_2d(b, 0, subdivs, c2_cnt))
                fam1 = map_mesh_unit_to_world(_make_line_family_2d(b, 1, subdivs, c1_cnt))
                raw_curves = [fam0, fam1]
            else:
                fam0 = map_mesh_unit_to_world(_make_line_family_3d(b, 0, subdivs, c2_cnt, c3_cnt))
                fam1 = map_mesh_unit_to_world(_make_line_family_3d(b, 1, subdivs, c1_cnt, c3_cnt))
                fam2 = map_mesh_unit_to_world(_make_line_family_3d(b, 2, subdivs, c1_cnt, c2_cnt))
                raw_curves = [fam0, fam1, fam2]

            for f_idx, crv in enumerate(raw_curves):
                curves.append(crv)
                m = b.curve_to_mesh(crv, radius, 6, fill_caps=False)
                m = b.set_material(m, mats[f_idx])
                meshes.append(m)

        all_curves = b.join(*curves)
        all_meshes = b.join(*meshes)

        # Optional highlighted main Cartesian axes
        ax_x = b.new("GeometryNodeCurvePrimitiveLine")
        ax_x.inputs["Start"].default_value = (-3.0, 0.0, 0.0)
        ax_x.inputs["End"].default_value = (3.0, 0.0, 0.0)
        ax_y = b.new("GeometryNodeCurvePrimitiveLine")
        ax_y.inputs["Start"].default_value = (0.0, -3.0, 0.0)
        ax_y.inputs["End"].default_value = (0.0, 3.0, 0.0)
        ax_list = [
            b.set_material(
                b.curve_to_mesh(ax_x.outputs["Curve"], b.mul(radius, 1.8), 6, True),
                get_dg_default_material("axis_x"),
            ),
            b.set_material(
                b.curve_to_mesh(ax_y.outputs["Curve"], b.mul(radius, 1.8), 6, True),
                get_dg_default_material("axis_y"),
            ),
        ]
        if is_3d:
            ax_z = b.new("GeometryNodeCurvePrimitiveLine")
            ax_z.inputs["Start"].default_value = (0.0, 0.0, -3.0)
            ax_z.inputs["End"].default_value = (0.0, 0.0, 3.0)
            ax_list.append(
                b.set_material(
                    b.curve_to_mesh(ax_z.outputs["Curve"], b.mul(radius, 1.8), 6, True),
                    get_dg_default_material("axis_z"),
                )
            )
        main_axes_mesh = b.join(*ax_list)
        all_meshes = b.switch("GEOMETRY", in_nod.outputs["Show Main Axes"], all_meshes, b.join(all_meshes, main_axes_mesh))

        # Local basis vectors at Sample Points (natural dr/dc_i or dual gradients in implicit mode)
        eps_b = 1e-4
        inv_2eb = 0.5 / eps_b
        if self.coord_type == "CUSTOM_IMPLICIT":
            wpos_cur = b.new("GeometryNodeInputPosition").outputs["Position"]
            b1 = _implicit_grad(b, closure_sock, wpos_cur, 0)
            b2 = _implicit_grad(b, closure_sock, wpos_cur, 1)
            b3 = _implicit_grad(b, closure_sock, wpos_cur, 2) if is_3d else b.vec_const(0.0, 0.0, 1.0)
        else:
            b1 = b.vscale(
                b.vsub(
                    _eval_parametric_map(b, self.coord_type, b.add(p1, eps_b), p2, p3, closure_sock),
                    _eval_parametric_map(b, self.coord_type, b.sub(p1, eps_b), p2, p3, closure_sock),
                ),
                inv_2eb,
            )
            b2 = b.vscale(
                b.vsub(
                    _eval_parametric_map(b, self.coord_type, p1, b.add(p2, eps_b), p3, closure_sock),
                    _eval_parametric_map(b, self.coord_type, p1, b.sub(p2, eps_b), p3, closure_sock),
                ),
                inv_2eb,
            )
            if is_3d:
                b3 = b.vscale(
                    b.vsub(
                        _eval_parametric_map(b, self.coord_type, p1, p2, b.add(p3, eps_b), closure_sock),
                        _eval_parametric_map(b, self.coord_type, p1, p2, b.sub(p3, eps_b), closure_sock),
                    ),
                    inv_2eb,
                )
            else:
                b3 = b.vec_const(0.0, 0.0, 1.0)

        # Store basis_1 / basis_2 (/ basis_3) on Sample Points
        for attr_name, bvec in (("basis_1", b1), ("basis_2", b2), ("basis_3", b3)):
            st = b.new("GeometryNodeStoreNamedAttribute")
            st.data_type = "FLOAT_VECTOR"
            st.domain = "POINT"
            b.link(sample_pts, st.inputs["Geometry"])
            st.inputs["Name"].default_value = attr_name
            b.link(bvec, st.inputs["Value"])
            sample_pts = st.outputs["Geometry"]

        # Optional visual arrows for basis vectors
        b_scale = in_nod.outputs["Basis Scale"]
        basis_arrows = []
        basis_mat_kinds = ("axis_x", "axis_y", "axis_z")
        for idx_b, bvec in enumerate((b1, b2) if not is_3d else (b1, b2, b3)):
            mat_b = get_dg_default_material(basis_mat_kinds[idx_b])
            arr = build_arrow_mesh(b, 0.03, 0.08, 0.25, 8, material=mat_b)
            inst_b = b.new("GeometryNodeInstanceOnPoints")
            b.link(sample_pts, inst_b.inputs["Points"])
            b.link(arr, inst_b.inputs["Instance"])
            b.link(b.align_rotation_to_vector(bvec, axis="Z"), inst_b.inputs["Rotation"])
            sc = b.mul(b.vlen(bvec), b_scale)
            b.link(b.comb_xyz(sc, sc, sc), inst_b.inputs["Scale"])
            basis_arrows.append(inst_b.outputs["Instances"])

        basis_geom = b.switch("GEOMETRY", in_nod.outputs["Show Basis Vectors"], None, b.join(*basis_arrows))

        b.link(all_meshes, out_nod.inputs["Lines Mesh"])
        b.link(all_curves, out_nod.inputs["Lines Curve"])
        b.link(sample_pts, out_nod.inputs["Sample Points"])
        b.link(basis_geom, out_nod.inputs["Basis Vectors"])
        b.end_rebuild(self)

        # Default subtle EEVEE BLENDED materials for coordinate lines
        try:
            if self.inputs["Axis 1 Material"].default_value is None:
                self.inputs["Axis 1 Material"].default_value = get_dg_default_material("coord_1")
            if self.inputs["Axis 2 Material"].default_value is None:
                self.inputs["Axis 2 Material"].default_value = get_dg_default_material("coord_2")
            if is_3d and "Axis 3 Material" in self.inputs and self.inputs["Axis 3 Material"].default_value is None:
                self.inputs["Axis 3 Material"].default_value = get_dg_default_material("coord_3")
        except Exception:
            pass
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        col.prop(self, "coord_type", text="")
        if self.coord_type in {"CARTESIAN", "CUSTOM_PARAMETRIC", "CUSTOM_IMPLICIT"}:
            col.prop(self, "is_3d", text="3D Mode")
        return None


MODULE3_CLASSES = (NODEBOOSTER_NG_GN_DGCoordinateSystem,)
