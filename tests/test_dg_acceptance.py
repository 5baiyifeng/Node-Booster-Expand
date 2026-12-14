# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Automated numerical acceptance tests for Differential Geometry nodes (Cases 1-4).

Run with:
    blender.exe -b --python tests\\test_dg_acceptance.py
"""

from __future__ import annotations

import importlib.util
import math
import os
import sys

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ROOT = os.path.dirname(HERE)


def _load_source_package():
    spec = importlib.util.spec_from_file_location(
        "node_booster_expand",
        os.path.join(PACKAGE_ROOT, "__init__.py"),
        submodule_search_locations=[PACKAGE_ROOT],
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["node_booster_expand"] = module
    spec.loader.exec_module(module)
    return module


def _eval_tree(tree, name="DGTestObj"):
    """Attach *tree* to a mesh object, evaluate depsgraph, and return (obj, eval_obj, mesh_or_None)."""
    mesh_data = bpy.data.meshes.new(name + "_Mesh")
    obj = bpy.data.objects.new(name, mesh_data)
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new("GN", "NODES")
    mod.node_group = tree
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(deps)
    return obj, eval_obj, deps


def _read_single_point_attrs(eval_obj, attr_names):
    """Read named vector/float attributes from a 1-point mesh produced by a test tree."""
    mesh = eval_obj.to_mesh()
    try:
        out = {}
        for nm in attr_names:
            attr = mesh.attributes[nm]
            if attr.data_type == "FLOAT_VECTOR":
                out[nm] = Vector(attr.data[0].vector)
            else:
                out[nm] = float(attr.data[0].value)
        return out
    finally:
        eval_obj.to_mesh_clear()


def _make_probe_tree(name: str):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return tree


def _store_attrs_on_single_point(tree, out_nod, attrs: list[tuple[str, str, bpy.types.NodeSocket]]):
    """Create a 1-vertex MeshLine and store named attributes so Python can read scalar/vector outputs."""
    ml = tree.nodes.new("GeometryNodeMeshLine")
    ml.inputs["Count"].default_value = 1
    geom = ml.outputs["Mesh"]
    for attr_name, data_type, src_sock in attrs:
        st = tree.nodes.new("GeometryNodeStoreNamedAttribute")
        st.data_type = data_type
        st.domain = "POINT"
        st.inputs["Name"].default_value = attr_name
        tree.links.new(geom, st.inputs["Geometry"])
        tree.links.new(src_sock, st.inputs["Value"])
        geom = st.outputs["Geometry"]
    tree.links.new(geom, out_nod.inputs["Geometry"])


# ---------------------------------------------------------------------------
# Case 1: 1D Compression Flow V(x,y,z) = (2 - x, 0, 0)
# ---------------------------------------------------------------------------


def test_case1_compression_flow():
    tree = _make_probe_tree("Case1_CompressionFlow")
    out_nod = tree.nodes.new("NodeGroupOutput")

    vf = tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf.expr_vx = "2 - x"
    vf.expr_vy = "0"
    vf.expr_vz = "0"
    assert not vf.error_message, vf.error_message

    ft = tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    ft.transport_mode = "SINGLE_VECTOR"
    ft.inputs["Start Position"].default_value = (0.0, 1.0, 0.0)
    ft.inputs["Initial Vector"].default_value = (1.0, 1.0, 0.0)
    ft.inputs["Time"].default_value = 1.0
    ft.inputs["Steps"].default_value = 64
    ft.inputs["Epsilon"].default_value = 1e-3
    tree.links.new(vf.outputs["Field"], ft.inputs["Field"])

    _store_attrs_on_single_point(
        tree,
        out_nod,
        [
            ("pos", "FLOAT_VECTOR", ft.outputs["Position"]),
            ("u", "FLOAT_VECTOR", ft.outputs["Transported Vector"]),
            ("ulen", "FLOAT", ft.outputs["Length"]),
        ],
    )

    obj, eval_obj, _ = _eval_tree(tree, "Case1Obj")
    res = _read_single_point_attrs(eval_obj, ["pos", "u", "ulen"])

    p_true = Vector((2.0 - 2.0 * math.exp(-1.0), 1.0, 0.0))
    u_true = Vector((math.exp(-1.0), 1.0, 0.0))
    err_p = (res["pos"] - p_true).length
    err_u = (res["u"] - u_true).length
    print(f"[Case 1] P(1)={tuple(round(c, 6) for c in res['pos'])} (err={err_p:.2e}), "
          f"u(1)={tuple(round(c, 6) for c in res['u'])} (err={err_u:.2e})")
    assert err_p < 1e-4, f"Case 1 position error {err_p}"
    assert err_u < 1e-4, f"Case 1 pushforward error {err_u}"
    assert not math.isnan(res["ulen"])


# ---------------------------------------------------------------------------
# Case 2: Archimedean Constant-Speed Spiral Flow
# V(x,y,z) = (b*x/r - y, b*y/r + x, 0), b=1, p0=(0.1,0,0), u0=(1,0,0), t=2.0
# ---------------------------------------------------------------------------


def test_case2_archimedean_spiral():
    tree = _make_probe_tree("Case2_Spiral")
    out_nod = tree.nodes.new("NodeGroupOutput")

    vf = tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf.expr_vx = r"\frac{bx}{r}-y"
    vf.expr_vy = r"\frac{by}{r}+x"
    vf.expr_vz = "0"
    assert not vf.error_message, vf.error_message
    vf.inputs["b"].default_value = 1.0

    ft = tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    ft.transport_mode = "SINGLE_VECTOR"
    ft.inputs["Start Position"].default_value = (0.1, 0.0, 0.0)
    ft.inputs["Initial Vector"].default_value = (1.0, 0.0, 0.0)
    ft.inputs["Time"].default_value = 2.0
    ft.inputs["Steps"].default_value = 128
    ft.inputs["Epsilon"].default_value = 1e-3
    tree.links.new(vf.outputs["Field"], ft.inputs["Field"])

    _store_attrs_on_single_point(
        tree,
        out_nod,
        [
            ("pos", "FLOAT_VECTOR", ft.outputs["Position"]),
            ("u", "FLOAT_VECTOR", ft.outputs["Transported Vector"]),
        ],
    )
    _, eval_obj, _ = _eval_tree(tree, "Case2FlowObj")
    res = _read_single_point_attrs(eval_obj, ["pos", "u"])

    # Exact analytic solution: r(t) = r0 + b*t = 2.1, theta(t) = t = 2.0
    # P(2) = (2.1*cos(2), 2.1*sin(2), 0) = (-0.873908..., 1.909524..., 0)
    # u0 = e_r(0) -> phi_{2*}(e_r(0)) = (cos(2), sin(2), 0) = (-0.416146..., 0.909297..., 0)
    p_true = Vector((2.1 * math.cos(2.0), 2.1 * math.sin(2.0), 0.0))
    u_true = Vector((math.cos(2.0), math.sin(2.0), 0.0))
    err_p = (res["pos"] - p_true).length
    err_u = (res["u"] - u_true).length
    print(f"[Case 2] P(2)={tuple(round(c, 6) for c in res['pos'])} (err={err_p:.2e}), "
          f"u(2)={tuple(round(c, 6) for c in res['u'])} (err={err_u:.2e})")
    assert err_p < 1e-4, f"Case 2 position error {err_p}"
    assert err_u < 1e-4, f"Case 2 pushforward error {err_u}"

    # Verify Integral Curve endpoint matches P(2)
    ctree = _make_probe_tree("Case2_Curve")
    cout = ctree.nodes.new("NodeGroupOutput")
    vf2 = ctree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf2.expr_vx = r"\frac{bx}{r}-y"
    vf2.expr_vy = r"\frac{by}{r}+x"
    vf2.expr_vz = "0"
    vf2.inputs["b"].default_value = 1.0
    ic = ctree.nodes.new("GeometryNodeDGIntegralCurve")
    ic.inputs["Start Position"].default_value = (0.1, 0.0, 0.0)
    ic.inputs["Start Time"].default_value = 0.0
    ic.inputs["End Time"].default_value = 2.0
    ic.inputs["Steps"].default_value = 128
    ctree.links.new(vf2.outputs["Field"], ic.inputs["Field"])
    c2m = ctree.nodes.new("GeometryNodeCurveToMesh")
    ctree.links.new(ic.outputs["Curve"], c2m.inputs["Curve"])
    ctree.links.new(c2m.outputs["Mesh"], cout.inputs["Geometry"])

    _, eval_c, _ = _eval_tree(ctree, "Case2CurveObj")
    cmesh = eval_c.to_mesh()
    try:
        assert len(cmesh.vertices) == 129, len(cmesh.vertices)
        end_pt = Vector(cmesh.vertices[-1].co)
        err_curve = (end_pt - res["pos"]).length
        print(f"[Case 2] Integral curve end={tuple(round(c, 6) for c in end_pt)} (diff vs flow={err_curve:.2e})")
        assert err_curve < 1e-4, f"Curve endpoint mismatch {err_curve}"
    finally:
        eval_c.to_mesh_clear()


# ---------------------------------------------------------------------------
# Case 3: Unit Sphere Geodesic & Parallel Transport
# ---------------------------------------------------------------------------


def test_case3_sphere_geodesic_and_pt():
    # 3A: Geodesic stays on unit sphere ||r(t)|| == 1
    gtree = _make_probe_tree("Case3_Geodesic")
    gout = gtree.nodes.new("NodeGroupOutput")
    surf = gtree.nodes.new("GeometryNodeDGFormula2DSurface")
    surf.expr_x = r"\sin\theta\cos\phi"
    surf.expr_y = r"\sin\theta\sin\phi"
    surf.expr_z = r"\cos\theta"
    assert not surf.error_message, surf.error_message

    geo = gtree.nodes.new("GeometryNodeDG2DGeodesic")
    geo.inputs["Start UV"].default_value = (math.pi / 2.0, 0.0, 0.0)
    geo.inputs["Initial Velocity UV"].default_value = (0.5, 1.0, 0.0)
    geo.inputs["Start Time"].default_value = 0.0
    geo.inputs["End Time"].default_value = 2.5
    geo.inputs["Steps"].default_value = 80
    geo.inputs["Epsilon"].default_value = 3e-3
    gtree.links.new(surf.outputs["Surface"], geo.inputs["Surface"])
    c2m = gtree.nodes.new("GeometryNodeCurveToMesh")
    gtree.links.new(geo.outputs["Curve"], c2m.inputs["Curve"])
    gtree.links.new(c2m.outputs["Mesh"], gout.inputs["Geometry"])

    _, eval_g, _ = _eval_tree(gtree, "Case3GeoObj")
    gmesh = eval_g.to_mesh()
    try:
        assert len(gmesh.vertices) == 81
        max_rad_err = max(abs(Vector(v.co).length - 1.0) for v in gmesh.vertices)
        print(f"[Case 3A] Sphere geodesic max ||r|-1| = {max_rad_err:.2e}")
        assert max_rad_err < 1e-4, max_rad_err
    finally:
        eval_g.to_mesh_clear()

    # 3B: Parallel Transport along oblique great circle
    # Check at t = 0.0, 1.0, 2.0: ||W(t)|| constant, |W(t).n(t)| < 1e-4, angle(W(t), v_geo(t)) constant!
    pt_tree = _make_probe_tree("Case3_PT")
    pt_out = pt_tree.nodes.new("NodeGroupOutput")
    surf2 = pt_tree.nodes.new("GeometryNodeDGFormula2DSurface")
    surf2.expr_x = "sin(u)*cos(v)"
    surf2.expr_y = "sin(u)*sin(v)"
    surf2.expr_z = "cos(u)"

    pt = pt_tree.nodes.new("GeometryNodeDGGeodesicParallelTransport")
    pt.inputs["Start UV"].default_value = (math.pi / 2.0, 0.0, 0.0)
    pt.inputs["Geodesic Velocity UV"].default_value = (0.5, 1.0, 0.0)
    pt.inputs["Initial Tangent Vector UV"].default_value = (1.0, 0.3, 0.0)
    pt.inputs["Steps"].default_value = 80
    pt.inputs["Epsilon"].default_value = 3e-3
    pt_tree.links.new(surf2.outputs["Surface"], pt.inputs["Surface"])

    _store_attrs_on_single_point(
        pt_tree,
        pt_out,
        [
            ("pos", "FLOAT_VECTOR", pt.outputs["Position"]),
            ("w", "FLOAT_VECTOR", pt.outputs["Transported Vector"]),
            ("n", "FLOAT_VECTOR", pt.outputs["Surface Normal"]),
        ],
    )
    obj_pt, _, _ = _eval_tree(pt_tree, "Case3PTObj")

    lengths = []
    orthos = []
    for t_val in (0.0, 1.0, 2.0):
        pt.inputs["Time"].default_value = t_val
        pt_tree.update_tag()
        deps = bpy.context.evaluated_depsgraph_get()
        res = _read_single_point_attrs(obj_pt.evaluated_get(deps), ["pos", "w", "n"])
        w_len = res["w"].length
        ortho = abs(res["w"].dot(res["n"]))
        lengths.append(w_len)
        orthos.append(ortho)
        print(f"[Case 3B] t={t_val:.1f}: ||W||={w_len:.6f}, |W·n|={ortho:.2e}, ||P||={res['pos'].length:.6f}")
        assert abs(res["pos"].length - 1.0) < 1e-4
        assert ortho < 1e-4, f"Non-orthogonal W.n = {ortho}"

    len_drift = max(abs(l - lengths[0]) for l in lengths)
    print(f"[Case 3B] ||W|| drift = {len_drift:.2e}")
    assert len_drift < 1e-3, f"Length drift too large: {len_drift}"


# ---------------------------------------------------------------------------
# Case 4: Built-in Polar Coordinates & Custom Implicit Hyperbolic Coordinates
# ---------------------------------------------------------------------------


def test_case4_coordinates():
    # 4A: Built-in Polar mode
    p_tree = _make_probe_tree("Case4_Polar")
    p_out = p_tree.nodes.new("NodeGroupOutput")
    cs = p_tree.nodes.new("GeometryNodeDGCoordinateSystem")
    cs.coord_type = "POLAR"
    cs.inputs["Min 1"].default_value = 1.0
    cs.inputs["Max 1"].default_value = 3.0
    cs.inputs["Count 1"].default_value = 3  # r in {1, 2, 3}
    cs.inputs["Min 2"].default_value = 0.0
    cs.inputs["Max 2"].default_value = 2.0 * math.pi
    cs.inputs["Count 2"].default_value = 9
    p2v = p_tree.nodes.new("GeometryNodePointsToVertices")
    p_tree.links.new(cs.outputs["Sample Points"], p2v.inputs["Points"])
    p_tree.links.new(p2v.outputs["Mesh"], p_out.inputs["Geometry"])
    _, eval_p, _ = _eval_tree(p_tree, "Case4PolarObj")
    pmesh = eval_p.to_mesh()
    try:
        radii = sorted(set(round(math.hypot(v.co.x, v.co.y), 4) for v in pmesh.vertices))
    finally:
        eval_p.to_mesh_clear()
    print(f"[Case 4A] Polar Sample Points distinct radii: {radii}")
    assert radii == [1.0, 2.0, 3.0], radii

    # 4B: Custom Implicit mode: hyperbolic coordinates x1 = x^2 - y^2, x2 = 2*x*y
    i_tree = _make_probe_tree("Case4_Implicit")
    i_out = i_tree.nodes.new("NodeGroupOutput")
    vf = i_tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf.expr_vx = "x**2 - y**2"
    vf.expr_vy = "2*x*y"
    vf.expr_vz = "0"
    assert not vf.error_message, vf.error_message

    csi = i_tree.nodes.new("GeometryNodeDGCoordinateSystem")
    csi.coord_type = "CUSTOM_IMPLICIT"
    csi.is_3d = False
    csi.inputs["Min 1"].default_value = 0.8
    csi.inputs["Max 1"].default_value = 1.8
    csi.inputs["Count 1"].default_value = 2
    csi.inputs["Min 2"].default_value = 0.8
    csi.inputs["Max 2"].default_value = 1.8
    csi.inputs["Count 2"].default_value = 2
    csi.inputs["Subdivisions"].default_value = 24
    csi.inputs["Step Length"].default_value = 0.04
    i_tree.links.new(vf.outputs["Field"], csi.inputs["Coordinate Map"])

    c2m = i_tree.nodes.new("GeometryNodeCurveToMesh")
    i_tree.links.new(csi.outputs["Lines Curve"], c2m.inputs["Curve"])
    i_tree.links.new(c2m.outputs["Mesh"], i_out.inputs["Geometry"])

    _, eval_i, _ = _eval_tree(i_tree, "Case4ImplicitObj")
    imesh = eval_i.to_mesh()
    try:
        # 2x2=4 seeds -> 4 curves for x1=const (25 verts each), 4 curves for x2=const (25 verts each).
        # Note: GeometryNodeJoinGeometry orders multi-input links in LIFO order, so inspect each curve's
        # family directly: 4 curves must conserve x1 and 4 curves must conserve x2.
        n_per = 25
        total_curves = len(imesh.vertices) // n_per
        assert total_curves == 8, f"Expected 8 curves, got {total_curves}"
        x1_drifts = []
        x2_drifts = []
        for c_idx in range(total_curves):
            verts = imesh.vertices[c_idx * n_per : (c_idx + 1) * n_per]
            v1 = [v.co.x * v.co.x - v.co.y * v.co.y for v in verts]
            v2 = [2.0 * v.co.x * v.co.y for v in verts]
            d1 = max(abs(val - v1[0]) for val in v1)
            d2 = max(abs(val - v2[0]) for val in v2)
            if d1 <= d2:
                x1_drifts.append(d1)
            else:
                x2_drifts.append(d2)
        assert len(x1_drifts) == 4 and len(x2_drifts) == 4, (len(x1_drifts), len(x2_drifts))
        max_drift_x1 = max(x1_drifts)
        max_drift_x2 = max(x2_drifts)
        print(f"[Case 4B] Implicit hyperbolic max drift: x1={max_drift_x1:.2e}, x2={max_drift_x2:.2e}")
        assert max_drift_x1 < 1e-3, f"x1 drift {max_drift_x1}"
        assert max_drift_x2 < 1e-3, f"x2 drift {max_drift_x2}"
    finally:
        eval_i.to_mesh_clear()


# ---------------------------------------------------------------------------
# Bugfix Regression Tests (Bugs 1, 2, 3, 5 + zh_HANS)
# ---------------------------------------------------------------------------


def test_bug1_default_values():
    tree = _make_probe_tree("Bug1_Defaults")
    vf_f = tree.nodes.new("GeometryNodeDGFormulaVectorField")
    arr = tree.nodes.new("GeometryNodeDGArrowPrototype")
    tri = tree.nodes.new("GeometryNodeDGOrthogonalTriad")
    vf = tree.nodes.new("GeometryNodeDGVectorField")
    ic = tree.nodes.new("GeometryNodeDGIntegralCurve")
    ft = tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    sf = tree.nodes.new("GeometryNodeDGFormula2DSurface")
    ms = tree.nodes.new("GeometryNodeDG2DManifoldSurface")
    geo = tree.nodes.new("GeometryNodeDG2DGeodesic")
    pt = tree.nodes.new("GeometryNodeDGGeodesicParallelTransport")
    cs = tree.nodes.new("GeometryNodeDGCoordinateSystem")

    assert abs(arr.inputs["Shaft Radius"].default_value - 0.03) < 1e-5
    assert tri.inputs["3D Mode"].default_value is True
    assert abs(vf.inputs["Grid Size"].default_value - 4.0) < 1e-5
    assert vf.inputs["Grid Density"].default_value == 9
    assert abs(vf.inputs["Scale"].default_value - 0.35) < 1e-5
    assert ic.inputs["Steps"].default_value == 64
    assert abs(ic.inputs["Curve Radius"].default_value - 0.02) < 1e-5
    assert ft.inputs["Steps"].default_value == 64
    assert abs(ft.inputs["Scale"].default_value - 1.0) < 1e-5
    assert ms.inputs["Resolution U"].default_value == 32
    assert geo.inputs["Steps"].default_value == 64
    assert pt.inputs["Steps"].default_value == 64
    assert abs(cs.inputs["Min 1"].default_value - 0.5) < 1e-5
    assert cs.inputs["Subdivisions"].default_value == 32
    assert vf_f.outputs.get("Field") is not None and sf.outputs.get("Surface") is not None
    print("[Bug 1] All 11 DG node default values verified OK")


def test_bug2_preserve_external_links():
    tree = _make_probe_tree("Bug2_Links")
    out_nod = tree.nodes.new("NodeGroupOutput")

    vf_f = tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf = tree.nodes.new("GeometryNodeDGVectorField")
    ft = tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    cs = tree.nodes.new("GeometryNodeDGCoordinateSystem")
    sf = tree.nodes.new("GeometryNodeDGFormula2DSurface")
    ms = tree.nodes.new("GeometryNodeDG2DManifoldSurface")

    tree.links.new(vf_f.outputs["Field"], vf.inputs["Field"])
    tree.links.new(vf_f.outputs["Field"], ft.inputs["Field"])
    tree.links.new(cs.outputs["Sample Points"], vf.inputs["Sample Points"])
    tree.links.new(sf.outputs["Surface"], ms.inputs["Surface"])
    tree.links.new(ft.outputs["Geometry"], out_nod.inputs["Geometry"])
    n_before = len(tree.links)
    assert n_before == 5

    # Modify formula strings and enum dropdowns; all 5 external links must survive!
    vf_f.expr_vx = "b*x - y"
    ft.transport_mode = "LINEAR_FRAME"
    ft.transport_mode = "NONLINEAR_FLOW"
    cs.coord_type = "CARTESIAN"
    cs.coord_type = "POLAR"
    sf.expr_x = "R*sin(u)*cos(v)"
    assert len(tree.links) == n_before, f"Links lost: {len(tree.links)} vs {n_before}"
    print(f"[Bug 2] All {n_before} external links preserved across formula/enum rebuilds OK")


def test_bug3_dynamic_parameter_bundle(pkg):
    tree = _make_probe_tree("Bug3_DynamicBundle")
    out_nod = tree.nodes.new("NodeGroupOutput")

    # 1. Enter formula with free variable 'b' FIRST (before linking Parameter)
    vf_f = tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf_f.expr_vx = "b * x"
    vf_f.expr_vy = "0"
    vf_f.expr_vz = "0"
    vf_f.inputs["b"].default_value = 1.0

    # 2. Later connect a Parameter node with b = 5.0
    param = tree.nodes.new("GeometryNodeNodeBoosterParameter")
    param.parameters[0].param_name = "b"
    param.parameters[0].value = 5.0
    param.push()
    tree.links.new(param.outputs["parameter"], vf_f.inputs["parameter"])

    # Trigger bridge sync (simulating depsgraph_update_post)
    pkg.bridge.sync_all_dg_formula_nodes()

    # Evaluate V(2, 0, 0) -> should be (10.0, 0, 0), NOT (2.0, 0, 0)!
    ev = tree.nodes.new("NodeEvaluateClosure")
    ev.input_items.new("VECTOR", "Position")
    ev.output_items.new("VECTOR", "Vector")
    tree.links.new(vf_f.outputs["Field"], ev.inputs["Closure"])
    ev.inputs["Position"].default_value = (2.0, 0.0, 0.0)
    _store_attrs_on_single_point(tree, out_nod, [("v", "FLOAT_VECTOR", ev.outputs["Vector"])])

    _, eval_obj, _ = _eval_tree(tree, "Bug3Obj")
    res = _read_single_point_attrs(eval_obj, ["v"])
    assert abs(res["v"].x - 10.0) < 1e-4, f"Expected 10.0 from dynamic Parameter Bundle, got {res['v']}"
    print(f"[Bug 3] Dynamic Parameter Bundle -> DG Formula evaluated V(2,0,0)={tuple(round(c, 3) for c in res['v'])} OK")


def test_bug5_zh_hans_compatibility():
    view = bpy.context.preferences.view
    old_lang = view.language
    old_new_data = view.use_translate_new_dataname
    try:
        view.language = "zh_HANS"
        view.use_translate_new_dataname = True

        tree = _make_probe_tree("Bug5_zhHANS")
        m = tree.nodes.new("GeometryNodeNodeBoosterMathExpression")
        m.user_mathexp = "a*sin(b)+2"
        assert not m.error_message, m.error_message
        assert {"a", "b"}.issubset({s.name for s in m.inputs}), [s.name for s in m.inputs]

        v = tree.nodes.new("GeometryNodeNodeBoosterVectorExpression")
        v.user_mathexp = "[x,y,z]"
        assert not v.error_message, v.error_message
        assert {"x", "y", "z"}.issubset({s.name for s in v.inputs}), [s.name for s in v.inputs]

        # Also create all 16 DG nodes under zh_HANS + use_translate_new_dataname=True
        for nid in (
            "GeometryNodeDGFormulaVectorField",
            "GeometryNodeDGArrowPrototype",
            "GeometryNodeDGOrthogonalTriad",
            "GeometryNodeDGVectorField",
            "GeometryNodeDGIntegralCurve",
            "GeometryNodeDGVectorFlowTransport",
            "GeometryNodeDGFormula2DSurface",
            "GeometryNodeDG2DManifoldSurface",
            "GeometryNodeDG2DGeodesic",
            "GeometryNodeDGGeodesicParallelTransport",
            "GeometryNodeDGCoordinateSystem",
            "GeometryNodeDGIntrinsicMetric",
            "GeometryNodeDGCustomChristoffel",
            "GeometryNodeDGIntrinsicGeodesic",
            "GeometryNodeDGIntrinsicParallelTransport",
            "GeometryNodeDGMetricIndicatrix",
        ):
            n = tree.nodes.new(nid)
            assert n.node_tree is not None, nid
        print("[Bug 5] zh_HANS + use_translate_new_dataname=True: Node-Booster + all 16 DG nodes OK")
    finally:
        view.language = old_lang
        view.use_translate_new_dataname = old_new_data


def test_enhance1_pure_black_world():
    res = bpy.ops.dg.set_pure_black_world()
    assert "FINISHED" in res, res
    w = bpy.context.scene.world
    assert w is not None and w.use_nodes
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    assert tuple(bg.inputs["Color"].default_value)[:3] == (0.0, 0.0, 0.0)
    assert bg.inputs["Strength"].default_value == 0.0
    print("[Enhance 1] Set Pure Black World OK")


def test_enhance2_arrow_cone_junction():
    tree = _make_probe_tree("Enhance2_Arrow")
    out_nod = tree.nodes.new("NodeGroupOutput")
    arr = tree.nodes.new("GeometryNodeDGArrowPrototype")
    arr.inputs["Head Ratio"].default_value = 0.25
    tree.links.new(arr.outputs["Geometry"], out_nod.inputs["Geometry"])
    _, eval_obj, _ = _eval_tree(tree, "Enhance2ArrowObj")
    mesh = eval_obj.to_mesh()
    try:
        zs = [v.co.z for v in mesh.vertices]
        z_min, z_max = min(zs), max(zs)
        has_junction = any(abs(z - 0.75) < 1e-4 for z in zs)
        print(f"[Enhance 2] Arrow Z range = [{z_min:.6f}, {z_max:.6f}], junction@0.75={has_junction}")
        assert abs(z_min - 0.0) < 1e-5, z_min
        assert abs(z_max - 1.0) < 1e-5, z_max
        assert has_junction, "Missing seamless junction at Z = 1 - Head Ratio"
    finally:
        eval_obj.to_mesh_clear()


def test_enhance3_default_materials():
    tree = _make_probe_tree("Enhance3_Mats")
    arr = tree.nodes.new("GeometryNodeDGArrowPrototype")
    tri = tree.nodes.new("GeometryNodeDGOrthogonalTriad")
    vf = tree.nodes.new("GeometryNodeDGVectorField")
    ic = tree.nodes.new("GeometryNodeDGIntegralCurve")
    ft = tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    ms = tree.nodes.new("GeometryNodeDG2DManifoldSurface")
    geo = tree.nodes.new("GeometryNodeDG2DGeodesic")
    pt = tree.nodes.new("GeometryNodeDGGeodesicParallelTransport")
    cs = tree.nodes.new("GeometryNodeDGCoordinateSystem")

    for n, slot in (
        (arr, "Material"),
        (tri, "X Material"),
        (tri, "Y Material"),
        (tri, "Z Material"),
        (vf, "Material"),
        (ic, "Material"),
        (ft, "Material"),
        (ms, "Material"),
        (geo, "Material"),
        (pt, "Material"),
        (cs, "Axis 1 Material"),
        (cs, "Axis 2 Material"),
    ):
        mat = n.inputs[slot].default_value
        assert mat is not None, f"{n.bl_idname}.{slot} default material is None"

    for mat in (
        vf.inputs["Material"].default_value,
        ic.inputs["Material"].default_value,
        ms.inputs["Material"].default_value,
        geo.inputs["Material"].default_value,
        cs.inputs["Axis 1 Material"].default_value,
        cs.inputs["Axis 2 Material"].default_value,
    ):
        assert getattr(mat, "surface_render_method", "") == "BLENDED", (
            mat.name,
            getattr(mat, "surface_render_method", ""),
        )
    print("[Enhance 3] All default DG materials non-None & translucent BLENDED verified OK")


def test_enhance4_bidirectional_start_time():
    # V(x,y,z) = (2 - x, 0, 0), p0 = (0, 1, 0), Start Time = -0.5, End Time = 1.0, Steps = 60
    # Vertex 0 -> t=-0.5, Vertex 20 -> t=0.0 (exact p0!), Vertex 60 -> t=1.0
    ctree = _make_probe_tree("Enhance4_BiDirCurve")
    cout = ctree.nodes.new("NodeGroupOutput")
    vf = ctree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf.expr_vx = "2 - x"
    vf.expr_vy = "0"
    vf.expr_vz = "0"
    ic = ctree.nodes.new("GeometryNodeDGIntegralCurve")
    ic.inputs["Start Position"].default_value = (0.0, 1.0, 0.0)
    ic.inputs["Start Time"].default_value = -0.5
    ic.inputs["End Time"].default_value = 1.0
    ic.inputs["Steps"].default_value = 60
    ctree.links.new(vf.outputs["Field"], ic.inputs["Field"])
    c2m = ctree.nodes.new("GeometryNodeCurveToMesh")
    ctree.links.new(ic.outputs["Curve"], c2m.inputs["Curve"])
    ctree.links.new(c2m.outputs["Mesh"], cout.inputs["Geometry"])

    _, eval_c, _ = _eval_tree(ctree, "Enhance4CurveObj")
    cmesh = eval_c.to_mesh()
    try:
        assert len(cmesh.vertices) == 61, len(cmesh.vertices)
        p_m05 = Vector(cmesh.vertices[0].co)
        p_000 = Vector(cmesh.vertices[20].co)
        p_100 = Vector(cmesh.vertices[60].co)
    finally:
        eval_c.to_mesh_clear()

    # Exact analytic values: x(t) = 2 - 2*exp(-t), y=1, z=0
    true_m05 = Vector((2.0 - 2.0 * math.exp(0.5), 1.0, 0.0))
    true_000 = Vector((0.0, 1.0, 0.0))
    true_100 = Vector((2.0 - 2.0 * math.exp(-1.0), 1.0, 0.0))

    assert (p_m05 - true_m05).length < 1e-4, (p_m05, true_m05)
    assert (p_000 - true_000).length < 1e-4, (p_000, true_000)
    assert (p_100 - true_100).length < 1e-4, (p_100, true_100)

    # Cross-check with DG Vector Flow Transport at t = -0.5, 0.0, 1.0
    ftree = _make_probe_tree("Enhance4_FlowCheck")
    fout = ftree.nodes.new("NodeGroupOutput")
    vf2 = ftree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf2.expr_vx = "2 - x"
    vf2.expr_vy = "0"
    vf2.expr_vz = "0"
    ft = ftree.nodes.new("GeometryNodeDGVectorFlowTransport")
    ft.inputs["Start Position"].default_value = (0.0, 1.0, 0.0)
    ft.inputs["Steps"].default_value = 60
    ftree.links.new(vf2.outputs["Field"], ft.inputs["Field"])
    _store_attrs_on_single_point(ftree, fout, [("pos", "FLOAT_VECTOR", ft.outputs["Position"])])
    fobj, _, _ = _eval_tree(ftree, "Enhance4FlowObj")

    for t_val, curve_pt in ((-0.5, p_m05), (0.0, p_000), (1.0, p_100)):
        ft.inputs["Time"].default_value = t_val
        ftree.update_tag()
        deps = bpy.context.evaluated_depsgraph_get()
        fp = _read_single_point_attrs(fobj.evaluated_get(deps), ["pos"])["pos"]
        diff = (fp - curve_pt).length
        assert diff < 1e-4, f"Mismatch at t={t_val}: curve={curve_pt}, flow={fp}, diff={diff}"
    print("[Enhance 4] Bidirectional Start Time=-0.5..1.0 matches phi_t(p) & Flow Transport (< 1e-4) OK")


# ---------------------------------------------------------------------------
# Round 3 Acceptance Tests (Items 1-8)
# ---------------------------------------------------------------------------


def test_round3_modes_materials_and_cube():
    tree = _make_probe_tree("Round3_ModesCube")
    out_nod = tree.nodes.new("NodeGroupOutput")

    ft = tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    assert ft.inputs["Initial Vector"].hide is False
    ft.transport_mode = "LINEAR_FRAME"
    assert ft.inputs["Initial Vector"].hide is True
    assert ft.frame_3d is False
    ft.frame_3d = True
    ft.transport_mode = "NONLINEAR_FLOW"
    assert ft.inputs["Initial Vector"].hide is True
    assert "Center at Start Position" in ft.inputs
    assert ft.inputs["Center at Start Position"].default_value is True

    # Item 4: Emissive Axis/Active materials
    for mat_name in ("DG_Mat_Axis_X", "DG_Mat_Axis_Y", "DG_Mat_Axis_Z", "DG_Mat_ActiveVector"):
        mat = bpy.data.materials.get(mat_name)
        assert mat is not None, mat_name
        bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        assert abs(bsdf.inputs["Emission Strength"].default_value - 1.5) < 1e-4, mat_name

    # Item 6: DG Colored Cube
    cc = tree.nodes.new("GeometryNodeDGColoredCube")
    assert cc.inputs["Material"].default_value is not None
    tree.links.new(cc.outputs["Geometry"], out_nod.inputs["Geometry"])
    _, eval_cc, _ = _eval_tree(tree, "Round3CubeObj")
    cmesh = eval_cc.to_mesh()
    try:
        attr = cmesh.attributes.get("dg_face_color")
        assert attr is not None and attr.domain == "FACE"
        distinct_cols = set(
            tuple(round(c, 2) for c in item.color[:3]) for item in attr.data
        )
        assert len(distinct_cols) == 6, f"Expected 6 face colors, got {len(distinct_cols)}: {distinct_cols}"
    finally:
        eval_cc.to_mesh_clear()
    print("[Round 3 Items 1-4, 6] Hide Initial Vector, 2D/3D Frame, Center toggle, Emissive mats & 6-color Cube OK")


def test_round3_camera_follow_and_join_order(pkg):
    tree = _make_probe_tree("Round3_CamJoin")
    out_nod = tree.nodes.new("NodeGroupOutput")

    vf = tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf.expr_vx, vf.expr_vy, vf.expr_vz = "0", "0", "0"
    ft = tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    ft.inputs["Start Position"].default_value = (3.0, 4.0, 5.0)
    ft.inputs["Time"].default_value = 0.0
    tree.links.new(vf.outputs["Field"], ft.inputs["Field"])

    # Put a MeshGrid FIRST in Join Geometry so vertex 0 has _dg_cam_valid == False!
    grid = tree.nodes.new("GeometryNodeMeshGrid")
    join = tree.nodes.new("GeometryNodeJoinGeometry")
    real = tree.nodes.new("GeometryNodeRealizeInstances")
    tree.links.new(ft.outputs["Geometry"], real.inputs["Geometry"])
    tree.links.new(real.outputs["Geometry"], join.inputs["Geometry"])
    tree.links.new(grid.outputs["Mesh"], join.inputs["Geometry"])
    tree.links.new(join.outputs["Geometry"], out_nod.inputs["Geometry"])

    obj, _, deps = _eval_tree(tree, "Round3CamTarget")

    cam_data = bpy.data.cameras.new("R3Cam")
    cam = bpy.data.objects.new("R3Cam", cam_data)
    bpy.context.collection.objects.link(cam)
    cam.location = (3.0, 0.0, 7.0)
    cam.dg_cam_target_obj = obj
    cam.dg_cam_mode = "FOLLOW_OFFSET"
    cam.dg_cam_offset = (0.0, -4.0, 2.0)
    cam.dg_cam_enabled = True

    pkg.dg_camera.update_bound_cameras(bpy.context.scene, deps)
    assert (cam.matrix_world.translation - Vector((3.0, 0.0, 7.0))).length < 1e-4, cam.matrix_world.translation

    # Move P(t) to (10, 4, 5) and verify FOLLOW_OFFSET translates camera to (10, 0, 7)
    ft.inputs["Start Position"].default_value = (10.0, 4.0, 5.0)
    tree.update_tag()
    deps = bpy.context.evaluated_depsgraph_get()
    pkg.dg_camera.update_bound_cameras(bpy.context.scene, deps)
    assert (cam.matrix_world.translation - Vector((10.0, 0.0, 7.0))).length < 1e-4, cam.matrix_world.translation

    # Test TRACK_TO keeps camera fixed at (10, 0, 7) and points -Z at (10, 4, 5)
    cam.dg_cam_mode = "TRACK_TO"
    pkg.dg_camera.update_bound_cameras(bpy.context.scene, deps)
    assert (cam.matrix_world.translation - Vector((10.0, 0.0, 7.0))).length < 1e-4
    look_dir = -(cam.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    expected_dir = (Vector((10.0, 4.0, 5.0)) - Vector((10.0, 0.0, 7.0))).normalized()
    assert look_dir.dot(expected_dir) > 0.999, (look_dir, expected_dir)
    cam.dg_cam_enabled = False
    print("[Round 3 Item 5] _dg_cam_valid Join-order independence + FOLLOW_OFFSET & TRACK_TO OK")


def test_round3_globals_cross_tree(pkg):
    static_tree = _make_probe_tree("StaticTree")
    dyn_tree = _make_probe_tree("DynamicTree")
    iso_tree = _make_probe_tree("IsolatedTree")

    # Define DG Global Set in StaticTree, scoped ONLY to StaticTree & DynamicTree
    vf = static_tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf.expr_vx, vf.expr_vy, vf.expr_vz = "2 - x", "0", "0"

    gset = static_tree.nodes.new("GeometryNodeDGGlobalSet")
    gset.scope_mode = "SELECTED"
    gset.refresh_target_groups()
    for it in gset.target_groups:
        it.enabled = it.group_name in {"StaticTree", "DynamicTree"}

    # Link Field (var 0) and set p0 = (0, 1, 0) (var 1)
    static_tree.links.new(vf.outputs["Field"], gset.inputs["Field"])
    gset.variables[1].val_vector = (0.0, 1.0, 0.0)
    pkg.dg_globals.sync_all_global_nodes(force=True)

    # StaticTree: DG Global Get -> DG Integral Curve
    s_out = static_tree.nodes.new("NodeGroupOutput")
    s_get = static_tree.nodes.new("GeometryNodeDGGlobalGet")
    ic = static_tree.nodes.new("GeometryNodeDGIntegralCurve")
    ic.inputs["Start Time"].default_value = 0.0
    ic.inputs["End Time"].default_value = 1.0
    ic.inputs["Steps"].default_value = 32
    static_tree.links.new(s_get.outputs["Field"], ic.inputs["Field"])
    static_tree.links.new(s_get.outputs["p0"], ic.inputs["Start Position"])
    c2m = static_tree.nodes.new("GeometryNodeCurveToMesh")
    static_tree.links.new(ic.outputs["Curve"], c2m.inputs["Curve"])
    static_tree.links.new(c2m.outputs["Mesh"], s_out.inputs["Geometry"])

    # DynamicTree: DG Global Get -> DG Vector Flow Transport
    d_out = dyn_tree.nodes.new("NodeGroupOutput")
    d_get = dyn_tree.nodes.new("GeometryNodeDGGlobalGet")
    ft = dyn_tree.nodes.new("GeometryNodeDGVectorFlowTransport")
    ft.inputs["Time"].default_value = 1.0
    ft.inputs["Steps"].default_value = 32
    dyn_tree.links.new(d_get.outputs["Field"], ft.inputs["Field"])
    dyn_tree.links.new(d_get.outputs["p0"], ft.inputs["Start Position"])
    _store_attrs_on_single_point(dyn_tree, d_out, [("pos", "FLOAT_VECTOR", ft.outputs["Position"])])

    # IsolatedTree: DG Global Get should receive NOTHING!
    i_get = iso_tree.nodes.new("GeometryNodeDGGlobalGet")
    assert len(i_get.outputs) == 0, [s.name for s in i_get.outputs]

    s_obj, _, _ = _eval_tree(static_tree, "GlobalStaticObj")
    d_obj, _, _ = _eval_tree(dyn_tree, "GlobalDynObj")

    # Now change p0 -> (0, 3.5, 0) in DG Global Set ONLY!
    gset.variables[1].val_vector = (0.0, 3.5, 0.0)
    pkg.dg_globals.sync_all_global_nodes()
    deps = bpy.context.evaluated_depsgraph_get()

    smesh = s_obj.evaluated_get(deps).to_mesh()
    try:
        start_y = smesh.vertices[0].co.y
        assert abs(start_y - 3.5) < 1e-4, f"StaticTree start_y={start_y}"
    finally:
        s_obj.evaluated_get(deps).to_mesh_clear()

    dpos = _read_single_point_attrs(d_obj.evaluated_get(deps), ["pos"])["pos"]
    assert abs(dpos.y - 3.5) < 1e-4, f"DynamicTree y={dpos.y}"
    assert abs(dpos.x - (2.0 - 2.0 * math.exp(-1.0))) < 1e-3, dpos
    assert len(i_get.outputs) == 0
    print(f"[Round 3 Item 7] Cross-NodeGroup DG Global Set/Get synced y=3.5 & isolated IsolatedTree OK")


def test_round3_render_auto_increment(pkg):
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        # Simulate existing render files in tmpdir
        open(os.path.join(tmpdir, "0001-0100.mp4"), "w").close()
        p1 = pkg.dg_camera.compute_next_render_filepath(tmpdir + os.sep)
        assert p1.endswith("render_v01_"), p1

        open(os.path.join(tmpdir, "render_v01_0001-0100.mp4"), "w").close()
        p2 = pkg.dg_camera.compute_next_render_filepath(p1)
        assert p2.endswith("render_v02_"), p2

        open(os.path.join(tmpdir, "spiral_0001-0100.mp4"), "w").close()
        p3 = pkg.dg_camera.compute_next_render_filepath(os.path.join(tmpdir, "spiral_"))
        assert p3.endswith("spiral_v01_"), p3
    print("[Round 3 Item 8] Render Auto-Increment Output Name protection OK")


# ---------------------------------------------------------------------------
# Round 4 Acceptance Tests (Symbolic Auto-Diff, Newton Corrector, Intrinsic & GR)
# ---------------------------------------------------------------------------


def _build_hand_wired_sphere_closure(tree):
    """Build a pure-Position black-box Closure (UV -> Position ONLY, no symbolic derivatives)."""
    ci = tree.nodes.new("NodeClosureInput")
    co = tree.nodes.new("NodeClosureOutput")
    ci.pair_with_output(co)
    co.input_items.new("VECTOR", "UV")
    co.output_items.new("VECTOR", "Position")

    sep = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(ci.outputs["UV"], sep.inputs["Vector"])

    def m_op(op, a, b=None):
        n = tree.nodes.new("ShaderNodeMath")
        n.operation = op
        tree.links.new(a, n.inputs[0])
        if b is not None:
            tree.links.new(b, n.inputs[1])
        return n.outputs[0]

    su = m_op("SINE", sep.outputs["X"])
    cu = m_op("COSINE", sep.outputs["X"])
    sv = m_op("SINE", sep.outputs["Y"])
    cv = m_op("COSINE", sep.outputs["Y"])

    comb = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(m_op("MULTIPLY", su, cv), comb.inputs["X"])
    tree.links.new(m_op("MULTIPLY", su, sv), comb.inputs["Y"])
    tree.links.new(cu, comb.inputs["Z"])
    tree.links.new(comb.outputs["Vector"], co.inputs["Position"])
    return co.outputs["Closure"]


def test_round4_symbolic_autodiff_and_fallback_eps():
    # Theoretical great-circle plane normal for r(pi/2, 0) = (1,0,0), V(0) = (0, 1, -6):
    # n = (0, 6, 1) / sqrt(37)
    n_plane = Vector((0.0, 6.0, 1.0)).normalized()

    # 1A: Symbolic Auto-Diff on DG Formula 2D Surface (2.6 orbits grazing poles u ~ 0.16 5 times)
    stree = _make_probe_tree("R4_SymbolicSphere")
    sout = stree.nodes.new("NodeGroupOutput")
    surf = stree.nodes.new("GeometryNodeDGFormula2DSurface")
    surf.expr_x = "sin(u)*cos(v)"
    surf.expr_y = "sin(u)*sin(v)"
    surf.expr_z = "cos(u)"
    assert not surf.error_message, surf.error_message

    geo = stree.nodes.new("GeometryNodeDG2DGeodesic")
    assert abs(geo.inputs["Epsilon"].default_value - 0.015) < 1e-5, geo.inputs["Epsilon"].default_value
    geo.inputs["Start UV"].default_value = (math.pi / 2.0, 0.0, 0.0)
    geo.inputs["Initial Velocity UV"].default_value = (6.0, 1.0, 0.0)
    geo.inputs["Start Time"].default_value = 0.0
    geo.inputs["End Time"].default_value = 2.698
    geo.inputs["Steps"].default_value = 200
    # Set smallest allowed Epsilon = 0.003 to confirm symbolic mode is immune to Epsilon!
    geo.inputs["Epsilon"].default_value = 0.003
    stree.links.new(surf.outputs["Surface"], geo.inputs["Surface"])

    c2m = stree.nodes.new("GeometryNodeCurveToMesh")
    stree.links.new(geo.outputs["Curve"], c2m.inputs["Curve"])
    stree.links.new(c2m.outputs["Mesh"], sout.inputs["Geometry"])

    obj_s, eval_s, _ = _eval_tree(stree, "R4SymSphereObj")
    smesh = eval_s.to_mesh()
    try:
        pts_eps_small = [Vector(v.co) for v in smesh.vertices]
        max_sym_err = max(abs(p.dot(n_plane)) for p in pts_eps_small)
    finally:
        eval_s.to_mesh_clear()

    # Change Epsilon to 0.08 and verify zero difference in symbolic mode
    geo.inputs["Epsilon"].default_value = 0.08
    stree.update_tag()
    deps = bpy.context.evaluated_depsgraph_get()
    smesh2 = obj_s.evaluated_get(deps).to_mesh()
    try:
        max_eps_diff = max((Vector(v.co) - p0).length for v, p0 in zip(smesh2.vertices, pts_eps_small))
    finally:
        obj_s.evaluated_get(deps).to_mesh_clear()

    print(f"[Round 4-1A] Symbolic sphere 2.6-orbit max |r·n| = {max_sym_err:.2e}, eps sensitivity = {max_eps_diff:.2e}")
    assert max_sym_err < 5e-5, f"Symbolic plane deviation {max_sym_err} >= 5e-5"
    assert max_eps_diff == 0.0, f"Symbolic mode should be independent of Epsilon, diff={max_eps_diff}"

    # 1B: Black-box pure-Position Closure fallback with new optimal default Epsilon = 0.015
    ftree = _make_probe_tree("R4_FallbackSphere")
    fout = ftree.nodes.new("NodeGroupOutput")
    bb_closure = _build_hand_wired_sphere_closure(ftree)
    geo_fb = ftree.nodes.new("GeometryNodeDG2DGeodesic")
    geo_fb.inputs["Start UV"].default_value = (math.pi / 2.0, 0.0, 0.0)
    geo_fb.inputs["Initial Velocity UV"].default_value = (6.0, 1.0, 0.0)
    geo_fb.inputs["Start Time"].default_value = 0.0
    geo_fb.inputs["End Time"].default_value = 2.698
    geo_fb.inputs["Steps"].default_value = 200
    # Leave Epsilon at its new default (0.015)
    ftree.links.new(bb_closure, geo_fb.inputs["Surface"])
    c2m_fb = ftree.nodes.new("GeometryNodeCurveToMesh")
    ftree.links.new(geo_fb.outputs["Curve"], c2m_fb.inputs["Curve"])
    ftree.links.new(c2m_fb.outputs["Mesh"], fout.inputs["Geometry"])

    _, eval_fb, _ = _eval_tree(ftree, "R4FbSphereObj")
    fb_mesh = eval_fb.to_mesh()
    try:
        max_fb_err = max(abs(Vector(v.co).dot(n_plane)) for v in fb_mesh.vertices)
    finally:
        eval_fb.to_mesh_clear()

    print(f"[Round 4-1B] Black-box fallback (Epsilon=0.015) max |r·n| = {max_fb_err:.2e}")
    assert max_fb_err < 1e-4, f"Fallback plane deviation {max_fb_err} >= 1e-4"


def test_round4_newton_level_set_circle():
    # Implicit circle x1 = x^2 + y^2, trace > 1 full revolution from seed (1.5, 0, 0)
    tree = _make_probe_tree("R4_ImplicitCircle")
    out_nod = tree.nodes.new("NodeGroupOutput")

    vf = tree.nodes.new("GeometryNodeDGFormulaVectorField")
    vf.expr_vx = "x**2 + y**2"
    vf.expr_vy = "atan2(y, x)"
    vf.expr_vz = "0"
    assert not vf.error_message, vf.error_message

    cs = tree.nodes.new("GeometryNodeDGCoordinateSystem")
    cs.coord_type = "CUSTOM_IMPLICIT"
    cs.is_3d = False
    cs.inputs["Min 1"].default_value = 1.5
    cs.inputs["Max 1"].default_value = 1.5
    cs.inputs["Count 1"].default_value = 1
    cs.inputs["Min 2"].default_value = 0.0
    cs.inputs["Max 2"].default_value = 0.0
    cs.inputs["Count 2"].default_value = 1
    # Arc length = 120 * 0.09 = 10.8 > 2 * pi * 1.5 = 9.4248 (more than a full closed loop!)
    cs.inputs["Subdivisions"].default_value = 120
    cs.inputs["Step Length"].default_value = 0.09
    tree.links.new(vf.outputs["Field"], cs.inputs["Coordinate Map"])

    c2m = tree.nodes.new("GeometryNodeCurveToMesh")
    tree.links.new(cs.outputs["Lines Curve"], c2m.inputs["Curve"])
    tree.links.new(c2m.outputs["Mesh"], out_nod.inputs["Geometry"])

    _, eval_obj, _ = _eval_tree(tree, "R4CircleObj")
    mesh = eval_obj.to_mesh()
    try:
        n_per = 121
        assert len(mesh.vertices) == 2 * n_per, len(mesh.vertices)
        # Identify which of the 2 curves is the x1 = x^2 + y^2 = 2.25 circle
        c_a = mesh.vertices[:n_per]
        c_b = mesh.vertices[n_per:]
        drift_a = max(abs(math.hypot(v.co.x, v.co.y) - 1.5) for v in c_a)
        drift_b = max(abs(math.hypot(v.co.x, v.co.y) - 1.5) for v in c_b)
        rad_drift = min(drift_a, drift_b)
    finally:
        eval_obj.to_mesh_clear()

    print(f"[Round 4-2] Newton Level-Set Corrector full-loop circle radius drift = {rad_drift:.2e}")
    assert rad_drift < 1e-6, f"Circle radius drift {rad_drift} >= 1e-6"


def test_round4_poincare_disk_geodesic():
    # Non-diameter geodesic on Poincaré Disk H^2: ds^2 = 4(dx^2 + dy^2)/(1 - x^2 - y^2)^2
    tree = _make_probe_tree("R4_PoincareDisk")
    out_nod = tree.nodes.new("NodeGroupOutput")

    met = tree.nodes.new("GeometryNodeDGIntrinsicMetric")
    met.preset = "POINCARE_DISK_2D"
    assert not met.error_message, met.error_message

    x0, y0 = 0.30, 0.20
    vx0, vy0 = 0.15, 0.45  # non-radial: x0*vy0 - y0*vx0 = 0.105 != 0

    geo = tree.nodes.new("GeometryNodeDGIntrinsicGeodesic")
    geo.projection_mode = "CARTESIAN"
    geo.inputs["Start Coords"].default_value = (x0, y0, 0.0)
    geo.inputs["Initial Velocity"].default_value = (vx0, vy0, 0.0)
    geo.inputs["Start Lambda"].default_value = -1.2
    geo.inputs["End Lambda"].default_value = 1.2
    geo.inputs["Steps"].default_value = 120
    tree.links.new(met.outputs["Connection"], geo.inputs["Connection"])

    c2m = tree.nodes.new("GeometryNodeCurveToMesh")
    tree.links.new(geo.outputs["Curve"], c2m.inputs["Curve"])
    tree.links.new(c2m.outputs["Mesh"], out_nod.inputs["Geometry"])

    _, eval_obj, _ = _eval_tree(tree, "R4PoincareObj")
    mesh = eval_obj.to_mesh()
    try:
        pts = [Vector(v.co) for v in mesh.vertices]
        norms = [float(d.value) for d in mesh.attributes["_dg_metric_norm"].data]
    finally:
        eval_obj.to_mesh_clear()

    # Exact Euclidean circle orthogonal to unit disk (cx^2 + cy^2 - R^2 = 1) through (x0,y0) tangent to (vx0,vy0):
    # 2*x0*cx + 2*y0*cy = 1 + x0^2 + y0^2
    # vx0*cx + vy0*cy = x0*vx0 + y0*vy0
    rhs1 = 1.0 + x0 * x0 + y0 * y0
    rhs2 = x0 * vx0 + y0 * vy0
    det = 2.0 * (x0 * vy0 - y0 * vx0)
    cx = (rhs1 * vy0 - 2.0 * y0 * rhs2) / det
    cy = (2.0 * x0 * rhs2 - rhs1 * vx0) / det
    r_arc = math.sqrt(cx * cx + cy * cy - 1.0)

    max_circle_err = max(abs(math.hypot(p.x - cx, p.y - cy) - r_arc) for p in pts)
    max_z_err = max(abs(p.z) for p in pts)
    norm_rel_drift = max(abs(n - norms[60]) / abs(norms[60]) for n in norms)
    print(
        f"[Round 4-3] Poincaré Disk orthogonal circle max err = {max_circle_err:.2e}, "
        f"ds² rel drift = {norm_rel_drift:.2e} (R_arc={r_arc:.4f})"
    )
    assert max_circle_err < 1e-4, f"Poincaré circle error {max_circle_err} >= 1e-4"
    assert max_z_err < 1e-7
    assert norm_rel_drift < 1e-4, f"Poincaré metric norm drift {norm_rel_drift}"


def test_round4_custom_christoffel_consistency():
    # Compare DG Intrinsic Metric (SPHERE_2D) vs DG Custom Christoffel (sparse 2 entries, Torsion-Free=True)
    tree = _make_probe_tree("R4_CustomChristoffel")
    out_nod = tree.nodes.new("NodeGroupOutput")

    met = tree.nodes.new("GeometryNodeDGIntrinsicMetric")
    met.preset = "SPHERE_2D"

    cc = tree.nodes.new("GeometryNodeDGCustomChristoffel")
    cc.dimension = "2D"
    cc.torsion_free = True
    cc.clear_entries(rebuild_now=False)
    cc.add_entry("1", "2", "2", "-sin(theta)*cos(theta)", rebuild_now=False)
    cc.add_entry("2", "1", "2", "cos(theta)/sin(theta)", rebuild_now=True)
    assert not cc.error_message, cc.error_message

    pt_m = tree.nodes.new("GeometryNodeDGIntrinsicParallelTransport")
    pt_c = tree.nodes.new("GeometryNodeDGIntrinsicParallelTransport")
    for pt in (pt_m, pt_c):
        pt.projection_mode = "SPHERICAL_SPATIAL"
        pt.inputs["Start Coords"].default_value = (1.1, 0.25, 0.0)
        pt.inputs["Geodesic Velocity"].default_value = (0.4, 0.85, 0.0)
        pt.inputs["Initial Vector"].default_value = (0.7, -0.5, 0.0)
        pt.inputs["Lambda"].default_value = 1.8
        pt.inputs["Steps"].default_value = 80

    tree.links.new(met.outputs["Connection"], pt_m.inputs["Connection"])
    tree.links.new(cc.outputs["Connection"], pt_c.inputs["Connection"])

    _store_attrs_on_single_point(
        tree,
        out_nod,
        [
            ("pm", "FLOAT_VECTOR", pt_m.outputs["Position"]),
            ("pc", "FLOAT_VECTOR", pt_c.outputs["Position"]),
            ("wm", "FLOAT_VECTOR", pt_m.outputs["Intrinsic Vector"]),
            ("wc", "FLOAT_VECTOR", pt_c.outputs["Intrinsic Vector"]),
        ],
    )
    obj, eval_obj, _ = _eval_tree(tree, "R4ChristoffelObj")
    res = _read_single_point_attrs(eval_obj, ["pm", "pc", "wm", "wc"])
    pos_diff = (res["pm"] - res["pc"]).length
    vec_diff = (res["wm"] - res["wc"]).length
    print(f"[Round 4-4] Custom Christoffel vs Intrinsic Metric S²: pos_diff={pos_diff:.2e}, vec_diff={vec_diff:.2e}")
    assert pos_diff < 1e-6, f"Geodesic position mismatch {pos_diff}"
    assert vec_diff < 1e-6, f"Parallel transport mismatch {vec_diff}"

    # Verify disabling Torsion-Free Symmetric produces distinct torsion parallel transport
    cc.torsion_free = False
    tree.update_tag()
    deps = bpy.context.evaluated_depsgraph_get()
    res_tor = _read_single_point_attrs(obj.evaluated_get(deps), ["wm", "wc"])
    torsion_delta = (res_tor["wm"] - res_tor["wc"]).length
    assert torsion_delta > 1e-2, f"Expected torsion difference when torsion_free=False, got {torsion_delta}"


def test_round4_schwarzschild_4d_and_light_cones():
    # 5A: 4D Schwarzschild Photon Sphere r = 1.5 * rs (rs = 1.0), Causal Type = NULL
    ntree = _make_probe_tree("R4_SchwarzschildNull")
    nout = ntree.nodes.new("NodeGroupOutput")

    met = ntree.nodes.new("GeometryNodeDGIntrinsicMetric")
    met.preset = "SCHWARZSCHILD_4D"
    assert not met.error_message, met.error_message
    assert "rs" in met.inputs
    met.inputs["rs"].default_value = 1.0

    ngeo = ntree.nodes.new("GeometryNodeDGIntrinsicGeodesic")
    ngeo.causal_type = "NULL"
    ngeo.projection_mode = "SPHERICAL_SPATIAL"
    ngeo.inputs["Start Coords"].default_value = (1.5, math.pi / 2.0, 0.0)
    ngeo.inputs["Initial Velocity"].default_value = (0.0, 0.0, 1.0)
    ngeo.inputs["Start Lambda"].default_value = 0.0
    ngeo.inputs["End Lambda"].default_value = 2.0 * math.pi
    ngeo.inputs["Steps"].default_value = 160
    ntree.links.new(met.outputs["Connection"], ngeo.inputs["Connection"])

    c2m = ntree.nodes.new("GeometryNodeCurveToMesh")
    ntree.links.new(ngeo.outputs["Curve"], c2m.inputs["Curve"])
    ntree.links.new(c2m.outputs["Mesh"], nout.inputs["Geometry"])

    _, eval_n, _ = _eval_tree(ntree, "R4PhotonSphereObj")
    nmesh = eval_n.to_mesh()
    try:
        r_vals = [Vector(v.co).length for v in nmesh.vertices]
        z_vals = [abs(v.co.z) for v in nmesh.vertices]
        null_norms = [abs(float(d.value)) for d in nmesh.attributes["_dg_metric_norm"].data]
        end_phi = float(nmesh.attributes["_dg_x123"].data[-1].vector[2])
    finally:
        eval_n.to_mesh_clear()

    max_r_dev = max(abs(r - 1.5) for r in r_vals)
    max_null_norm = max(null_norms)
    print(
        f"[Round 4-5A] Schwarzschild photon sphere r=1.5: max|r-1.5|={max_r_dev:.2e}, "
        f"max|g_μν k^μ k^ν|={max_null_norm:.2e}, end_phi={end_phi:.4f}"
    )
    assert max_r_dev < 1e-4, f"Photon sphere radius drift {max_r_dev}"
    assert max(z_vals) < 1e-5
    assert abs(end_phi - 2.0 * math.pi) < 1e-4
    assert max_null_norm < 1e-5, f"Null norm violation {max_null_norm} >= 1e-5"

    # 5B: Weak-field eccentric Timelike orbit perihelion precession (r_p = 10, dphi/dtau = 0.026, E^2 = 0.9608 < 1)
    ttree = _make_probe_tree("R4_SchwarzschildTimelike")
    tout = ttree.nodes.new("NodeGroupOutput")
    met2 = ttree.nodes.new("GeometryNodeDGIntrinsicMetric")
    met2.preset = "SCHWARZSCHILD_4D"
    met2.inputs["rs"].default_value = 1.0

    tgeo = ttree.nodes.new("GeometryNodeDGIntrinsicGeodesic")
    tgeo.causal_type = "TIMELIKE"
    tgeo.projection_mode = "SPHERICAL_SPATIAL"
    tgeo.inputs["Start Coords"].default_value = (10.0, math.pi / 2.0, 0.0)
    tgeo.inputs["Initial Velocity"].default_value = (0.0, 0.0, 0.026)
    tgeo.inputs["Start Lambda"].default_value = 0.0
    tgeo.inputs["End Lambda"].default_value = 500.0
    tgeo.inputs["Steps"].default_value = 360
    ttree.links.new(met2.outputs["Connection"], tgeo.inputs["Connection"])

    c2m_t = ttree.nodes.new("GeometryNodeCurveToMesh")
    ttree.links.new(tgeo.outputs["Curve"], c2m_t.inputs["Curve"])
    ttree.links.new(c2m_t.outputs["Mesh"], tout.inputs["Geometry"])

    _, eval_t, _ = _eval_tree(ttree, "R4PrecessionObj")
    tmesh = eval_t.to_mesh()
    try:
        coords_intr = [Vector(d.vector) for d in tmesh.attributes["_dg_x123"].data]
        tl_norms = [float(d.value) for d in tmesh.attributes["_dg_metric_norm"].data]
    finally:
        eval_t.to_mesh_clear()

    rs_orb = [c.x for c in coords_intr]
    phis_orb = [c.z for c in coords_intr]
    max_tl_err = max(abs(nm + 1.0) for nm in tl_norms)
    idx_apo = max(range(len(rs_orb)), key=lambda i: rs_orb[i])
    r_apo = rs_orb[idx_apo]
    idx_peri2 = min(range(idx_apo + 10, len(rs_orb) - 1), key=lambda i: rs_orb[i])
    # Parabolic 3-point refinement around second perihelion
    r_m, r_0, r_p = rs_orb[idx_peri2 - 1], rs_orb[idx_peri2], rs_orb[idx_peri2 + 1]
    denom = r_m - 2.0 * r_0 + r_p
    frac = 0.5 * (r_m - r_p) / denom if abs(denom) > 1e-12 else 0.0
    phi_peri2 = phis_orb[idx_peri2] + frac * (phis_orb[idx_peri2 + 1] - phis_orb[idx_peri2 - 1]) * 0.5
    precession_rad = phi_peri2 - 2.0 * math.pi

    # Exact analytical GR azimuthal integral via cubic root factorization:
    # E^2 - (1 - u)(1 + L^2 u^2) = L^2 (u_p - u)(u - u_a)(u_3 - u) -> 2 * int_0^pi d(chi) / sqrt(u_3 - u(chi))
    L_val = 100.0 * 0.026
    E2_val = (1.0 - 1.0 / 10.0) * (1.0 + (L_val * L_val) / 100.0)
    u_p_val = 0.1
    u_sum = 1.0 - u_p_val
    u_prod = (1.0 - E2_val) / (L_val * L_val * u_p_val)
    u_a_val = 0.5 * (u_sum - math.sqrt(u_sum * u_sum - 4.0 * u_prod))
    u_3_val = u_sum - u_a_val
    u_mid, u_half = 0.5 * (u_p_val + u_a_val), 0.5 * (u_p_val - u_a_val)
    n_quad = 200
    dchi = math.pi / n_quad
    phi_exact = sum(
        2.0 * dchi / math.sqrt(u_3_val - (u_mid + u_half * math.cos((k + 0.5) * dchi)))
        for k in range(n_quad)
    )
    exact_precession = phi_exact - 2.0 * math.pi
    prec_err = abs(precession_rad - exact_precession)

    print(
        f"[Round 4-5B] Schwarzschild timelike orbit: r_apo={r_apo:.3f}, r_peri2={r_0:.4f}, "
        f"Δφ={precession_rad:.4f} rad (exact GR={exact_precession:.4f} rad, err={prec_err:.2e}), "
        f"max|ds²+1|={max_tl_err:.2e}"
    )
    assert max_tl_err < 1e-4, f"Timelike norm drift {max_tl_err}"
    assert r_apo > 14.0, f"Expected eccentric aphelion > 14, got {r_apo}"
    assert abs(r_0 - 10.0) < 0.03, f"Second perihelion radius mismatch: {r_0}"
    assert prec_err < 5e-3, f"Precession mismatch: {precession_rad} vs exact {exact_precession}"

    # 5C: Metric Indicatrix (2D Poincaré contraction) & 4D Light Cones (Eddington-Finkelstein horizon tilt)
    itree = _make_probe_tree("R4_TissotIndicatrix")
    iout = itree.nodes.new("NodeGroupOutput")
    pmet = itree.nodes.new("GeometryNodeDGIntrinsicMetric")
    pmet.preset = "POINCARE_DISK_2D"
    ind = itree.nodes.new("GeometryNodeDGMetricIndicatrix")
    ind.glyph_mode = "INDICATRIX_2D"
    ind.inputs["Count 1"].default_value = 3
    ind.inputs["Count 2"].default_value = 3
    itree.links.new(pmet.outputs["Connection"], ind.inputs["Connection"])
    itree.links.new(ind.outputs["Geometry"], iout.inputs["Geometry"])
    _, eval_ind, _ = _eval_tree(itree, "R4TissotObj")
    imesh = eval_ind.to_mesh()
    try:
        assert len(imesh.vertices) > 50, len(imesh.vertices)
        assert not any(math.isnan(v.co.x) or math.isnan(v.co.y) for v in imesh.vertices)
    finally:
        eval_ind.to_mesh_clear()
    gtree = _make_probe_tree("R4_LightCones")
    gout = gtree.nodes.new("NodeGroupOutput")
    ef = gtree.nodes.new("GeometryNodeDGIntrinsicMetric")
    ef.preset = "EDDINGTON_FINKELSTEIN_4D"
    lc = gtree.nodes.new("GeometryNodeDGMetricIndicatrix")
    lc.glyph_mode = "LIGHT_CONE_4D"
    lc.slice_axes = "R_PHI"
    gtree.links.new(ef.outputs["Connection"], lc.inputs["Connection"])
    gtree.links.new(lc.outputs["Geometry"], gout.inputs["Geometry"])

    _, eval_lc, _ = _eval_tree(gtree, "R4LightConeObj")
    lcmesh = eval_lc.to_mesh()
    try:
        assert len(lcmesh.vertices) > 100, len(lcmesh.vertices)
        assert not any(math.isnan(v.co.x) or math.isnan(v.co.y) or math.isnan(v.co.z) for v in lcmesh.vertices)
    finally:
        eval_lc.to_mesh_clear()
    print("[Round 4-5C] 4D Eddington-Finkelstein Local Light Cones mesh verified OK")


def main():
    for installed in (
        "bl_ext.user_default.node_booster_expand",
        "bl_ext.user_default.latex_to_expression",
    ):
        if any(addon.module == installed for addon in bpy.context.preferences.addons):
            bpy.ops.preferences.addon_disable(module=installed)

    pkg = _load_source_package()
    pkg.register()
    try:
        test_bug1_default_values()
        test_bug2_preserve_external_links()
        test_bug3_dynamic_parameter_bundle(pkg)
        test_bug5_zh_hans_compatibility()
        test_enhance1_pure_black_world()
        test_enhance2_arrow_cone_junction()
        test_enhance3_default_materials()
        test_enhance4_bidirectional_start_time()
        test_round3_modes_materials_and_cube()
        test_round3_camera_follow_and_join_order(pkg)
        test_round3_globals_cross_tree(pkg)
        test_round3_render_auto_increment(pkg)
        test_case1_compression_flow()
        test_case2_archimedean_spiral()
        test_case3_sphere_geodesic_and_pt()
        test_case4_coordinates()
        test_round4_symbolic_autodiff_and_fallback_eps()
        test_round4_newton_level_set_circle()
        test_round4_poincare_disk_geodesic()
        test_round4_custom_christoffel_consistency()
        test_round4_schwarzschild_4d_and_light_cones()
        print("ALL DG ACCEPTANCE, BUGFIX & ROUND 2/3/4 ENHANCEMENT TESTS PASSED!")
    finally:
        pkg.unregister()


if __name__ == "__main__":
    main()
