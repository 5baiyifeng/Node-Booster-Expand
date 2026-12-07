# SPDX-FileCopyrightText: 2026 LaTeX to Expression contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Headless Blender smoke test.

Run with Node-Booster enabled:

    blender.exe -b --python tests\\blender_smoke.py
"""

from __future__ import annotations

import importlib.util
import os
import sys

import bpy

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


node_booster_expand = _load_source_package()


def main() -> None:
    # When a packaged copy is already enabled, its runtime patch would conflict
    # with the source copy loaded below.  Tests exercise the source copy.
    for installed in (
        "bl_ext.user_default.node_booster_expand",
        "bl_ext.user_default.latex_to_expression",
    ):
        if any(addon.module == installed for addon in bpy.context.preferences.addons):
            bpy.ops.preferences.addon_disable(module=installed)

    node_booster_expand.register()

    tree = bpy.data.node_groups.new("LaTeX Smoke Tree", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    latex = tree.nodes.new("GeometryNodeNodeBoosterLaTeXExpression")
    latex.latex_math = r"A\sin(kt-\frac{2\pi x}{\lambda})"
    assert latex.plain_text == "A*sin(k*t-2*π*x/lam)", latex.plain_text
    assert latex.param_names_text == "A,k,lam,t,x", latex.param_names_text

    math_node = tree.nodes.new("GeometryNodeNodeBoosterMathExpression")
    assert "latex" in [socket.name for socket in math_node.inputs]
    tree.links.new(latex.outputs["expression"], next(s for s in math_node.inputs if s.name == "latex"))
    latex.sync_links()
    assert math_node.user_mathexp == "A*sin(k*t-2*π*x/lam)", math_node.user_mathexp
    assert not math_node.error_message, math_node.error_message
    assert "lam" in [socket.name for socket in math_node.inputs]

    vector_latex = tree.nodes.new("GeometryNodeNodeBoosterLaTeXExpression")
    vector_latex.mode = "VECTOR"
    vector_latex.latex_x = r"A\sin(kt)"
    vector_latex.latex_y = "0"
    vector_latex.latex_z = r"\frac{x}{L}"
    assert vector_latex.plain_text == "[A*sin(k*t),0,x/L]", vector_latex.plain_text

    vector_node = tree.nodes.new("GeometryNodeNodeBoosterVectorExpression")
    tree.links.new(
        vector_latex.outputs["expression"],
        next(s for s in vector_node.inputs if s.name == "latex"),
    )
    vector_latex.sync_links()
    assert not vector_node.error_message, vector_node.error_message

    # Parameter Bundle: 6 coords (or multiple floats) bundled into ONE single Bundle wire.
    parameter = tree.nodes.new("GeometryNodeNodeBoosterParameter")
    assert len(parameter.parameters) == 2
    assert parameter.outputs["parameter"].bl_idname == "NodeSocketBundle"
    parameter.parameters[0].param_name = "t"
    parameter.parameters[0].value = 1.0
    parameter.parameters[1].param_name = "x"
    parameter.parameters[1].value = 2.0
    parameter.add_row()
    parameter.parameters[2].param_name = "y"
    parameter.parameters[2].value = 3.0
    parameter.push()
    assert [socket.name for socket in parameter.inputs] == ["parameter", "t", "x", "y"]
    assert parameter.inputs[0].bl_idname == "NodeSocketBundle"
    assert all(socket.bl_idname == "NodeSocketFloat" for socket in parameter.inputs[1:])

    # Connect Position -> Separate XYZ -> Parameter.x (real Field!) and Value(4.0) -> Parameter.y
    pos_node = tree.nodes.new("GeometryNodeInputPosition")
    sep_node = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(pos_node.outputs["Position"], sep_node.inputs["Vector"])
    x_link = tree.links.new(sep_node.outputs["X"], next(s for s in parameter.inputs if s.name == "x"))

    value_node = tree.nodes.new("ShaderNodeValue")
    value_node.outputs[0].default_value = 4.0
    y_link = tree.links.new(value_node.outputs[0], next(s for s in parameter.inputs if s.name == "y"))

    param_math = tree.nodes.new("GeometryNodeNodeBoosterMathExpression")
    param_math.user_mathexp = "x+y+z"
    assert not param_math.error_message, param_math.error_message
    param_in_sock = next(s for s in param_math.inputs if s.name == "parameter")
    assert param_in_sock.bl_idname == "NodeSocketBundle"
    for socket in param_math.inputs:
        if socket.name == "z":
            socket.default_value = 7.0
    bundle_link = tree.links.new(parameter.outputs["parameter"], param_in_sock)
    parameter.push()
    assert x_link.is_valid and y_link.is_valid and bundle_link.is_valid
    # Static Value node (4.0) is automatically read into row y; dynamic Separate XYZ keeps row x at 2.0.
    assert abs(parameter.parameters[1].value - 2.0) < 1e-6, parameter.parameters[1].value
    assert abs(parameter.parameters[2].value - 4.0) < 1e-6, parameter.parameters[2].value
    # NO messy external links on param_math.inputs['x'] or ['y']! Only the single Bundle link!
    assert not next(s for s in param_math.inputs if s.name == "x").links
    assert not next(s for s in param_math.inputs if s.name == "y").links
    unpack_node = param_math.node_tree.nodes.get("_LaTeXParameterUnpack")
    assert unpack_node is not None and unpack_node.bl_idname == "NodeSeparateBundle"
    assert [it.name for it in unpack_node.bundle_items] == ["x", "y"]

    # Evaluate real Geometry Nodes modifier: Cube vertex Z offset = Position.X + 4.0 + 7.0 = Pos.X + 11.0
    m_in = tree.nodes.new("NodeGroupInput")
    m_out = tree.nodes.new("NodeGroupOutput")
    comb = tree.nodes.new("ShaderNodeCombineXYZ")
    setp = tree.nodes.new("GeometryNodeSetPosition")
    tree.links.new(param_math.outputs["Result"], comb.inputs["Z"])
    tree.links.new(m_in.outputs["Geometry"], setp.inputs["Geometry"])
    tree.links.new(comb.outputs["Vector"], setp.inputs["Offset"])
    tree.links.new(setp.outputs["Geometry"], m_out.inputs["Geometry"])
    cube = bpy.data.objects.get("Cube")
    if cube is not None:
        mod = cube.modifiers.new("SmokeGN", "NODES")
        mod.node_group = tree
        deps = bpy.context.evaluated_depsgraph_get()
        mesh = cube.evaluated_get(deps).to_mesh()
        # Cube orig x in {-1, 1}, z in {-1, 1}. Offset Z = x + 11 -> z_new in {9, 11, 13}.
        zs = sorted(set(round(v.co.z, 3) for v in mesh.vertices))
        assert zs == [9.0, 11.0, 13.0], zs
        cube.modifiers.remove(mod)

    # Unlinking the row inputs retains the read value (4.0).
    tree.links.remove(x_link)
    tree.links.remove(y_link)
    parameter.push()
    assert abs(parameter.parameters[2].value - 4.0) < 1e-6, parameter.parameters[2].value

    # Rebuilding the expression must not wipe the manual z value and must recreate Bundle unpack.
    param_math.user_mathexp = "x*y+z"
    assert not param_math.error_message, param_math.error_message
    values = {socket.name: getattr(socket, "default_value", None) for socket in param_math.inputs}
    assert values["x"] == 2.0 and values["y"] == 4.0 and values["z"] == 7.0, values
    assert param_math.node_tree.nodes.get("_LaTeXParameterUnpack") is not None

    param_vec = tree.nodes.new("GeometryNodeNodeBoosterVectorExpression")
    param_vec.user_mathexp = "[x,y,z]"
    assert not param_vec.error_message, param_vec.error_message
    for socket in param_vec.inputs:
        if socket.name == "z":
            socket.default_value = 9.0
    tree.links.new(
        parameter.outputs["parameter"],
        next(s for s in param_vec.inputs if s.name == "parameter"),
    )
    parameter.push()
    vec_values = {socket.name: getattr(socket, "default_value", None) for socket in param_vec.inputs}
    assert vec_values["x"] == 2.0 and vec_values["y"] == 4.0 and vec_values["z"] == 9.0, vec_values
    assert param_vec.node_tree.nodes.get("_LaTeXParameterUnpack") is not None

    # Chained Parameter -> Parameter -> Math Expression with LOCAL vs UPSTREAM override toggle.
    p_up = tree.nodes.new("GeometryNodeNodeBoosterParameter")
    p_up.parameters[0].param_name = "a"
    p_up.parameters[0].value = 10.0
    p_up.parameters[1].param_name = "x"
    p_up.parameters[1].value = 100.0
    p_up.push()

    p_dn = tree.nodes.new("GeometryNodeNodeBoosterParameter")
    p_dn.parameters[0].param_name = "x"
    p_dn.parameters[0].value = 20.0
    p_dn.parameters[1].param_name = "b"
    p_dn.parameters[1].value = 5.0
    p_dn.push()

    chain_link = tree.links.new(p_up.outputs["parameter"], p_dn.inputs["parameter"])
    assert chain_link.is_valid

    chain_math = tree.nodes.new("GeometryNodeNodeBoosterMathExpression")
    chain_math.user_mathexp = "a+x+b"
    assert not chain_math.error_message, chain_math.error_message
    tree.links.new(
        p_dn.outputs["parameter"],
        next(s for s in chain_math.inputs if s.name == "parameter"),
    )
    p_dn.push()

    if cube is not None:
        chain_tree = bpy.data.node_groups.new("ChainEvalTree", "GeometryNodeTree")
        chain_tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        chain_tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        c_in = chain_tree.nodes.new("NodeGroupInput")
        c_out = chain_tree.nodes.new("NodeGroupOutput")
        pa = chain_tree.nodes.new("GeometryNodeNodeBoosterParameter")
        pa.parameters[0].param_name = "a"
        pa.parameters[0].value = 10.0
        pa.parameters[1].param_name = "x"
        pa.parameters[1].value = 100.0
        pa.push()
        pb = chain_tree.nodes.new("GeometryNodeNodeBoosterParameter")
        pb.parameters[0].param_name = "x"
        pb.parameters[0].value = 20.0
        pb.parameters[1].param_name = "b"
        pb.parameters[1].value = 5.0
        pb.push()
        l_ab = chain_tree.links.new(pa.outputs["parameter"], pb.inputs["parameter"])
        assert l_ab.is_valid
        cm = chain_tree.nodes.new("GeometryNodeNodeBoosterMathExpression")
        cm.user_mathexp = "a+x+b"
        chain_tree.links.new(pb.outputs["parameter"], next(s for s in cm.inputs if s.name == "parameter"))
        pb.push()
        cb_xyz = chain_tree.nodes.new("ShaderNodeCombineXYZ")
        sp_node = chain_tree.nodes.new("GeometryNodeSetPosition")
        chain_tree.links.new(cm.outputs["Result"], cb_xyz.inputs["Z"])
        chain_tree.links.new(c_in.outputs["Geometry"], sp_node.inputs["Geometry"])
        chain_tree.links.new(cb_xyz.outputs["Vector"], sp_node.inputs["Offset"])
        chain_tree.links.new(sp_node.outputs["Geometry"], c_out.inputs["Geometry"])

        mod = cube.modifiers.new("ChainGN", "NODES")
        mod.node_group = chain_tree
        # LOCAL override (default): a(10) + x(20) + b(5) = 35 -> cube Z in {34, 36}
        pb.override_mode = "LOCAL"
        deps = bpy.context.evaluated_depsgraph_get()
        zs_local = sorted(set(round(v.co.z, 3) for v in cube.evaluated_get(deps).to_mesh().vertices))
        assert zs_local == [34.0, 36.0], zs_local

        # UPSTREAM override: a(10) + x(100) + b(5) = 115 -> cube Z in {114, 116}
        pb.override_mode = "UPSTREAM"
        deps = bpy.context.evaluated_depsgraph_get()
        zs_up = sorted(set(round(v.co.z, 3) for v in cube.evaluated_get(deps).to_mesh().vertices))
        assert zs_up == [114.0, 116.0], zs_up
        cube.modifiers.remove(mod)

    parameter.remove_last_row()
    assert len(parameter.parameters) == 2
    parameter.add_row()
    assert len(parameter.parameters) == 3

    node_booster_expand.unregister()
    assert "latex" not in [socket.name for socket in math_node.inputs]
    assert "parameter" not in [socket.name for socket in math_node.inputs]

    fresh = tree.nodes.new("GeometryNodeNodeBoosterMathExpression")
    fresh.user_mathexp = "a*sin(b)+2"
    assert not fresh.error_message, fresh.error_message
    assert {"a", "b"}.issubset({socket.name for socket in fresh.inputs})

    print("SMOKE OK")


if __name__ == "__main__":
    main()
