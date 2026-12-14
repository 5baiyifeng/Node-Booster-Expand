# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Shared Geometry Nodes builders, formula-to-GN compiler, and differential
geometry numerical kernels (RK4, directional derivative pushforward,
induced metric & Christoffel symbols) for Blender 5.3+.
"""

from __future__ import annotations

import ast
import copy
import math

import bpy

from .latex_parser import LatexError, parse_latex


# ---------------------------------------------------------------------------
# EEVEE-friendly default materials
# ---------------------------------------------------------------------------


def get_or_create_material(
    name: str,
    color: tuple[float, float, float, float],
    alpha: float = 1.0,
    roughness: float = 0.35,
    emission: float = 0.0,
):
    """Create or reuse a simple Principled BSDF material.

    Uses ``surface_render_method = 'BLENDED'`` on Blender 5.3 EEVEE whenever
    ``alpha < 1.0``.
    """

    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    if alpha < 0.999 and hasattr(mat, "surface_render_method"):
        try:
            mat.surface_render_method = "BLENDED"
        except Exception:
            pass
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        if "Base Color" in bsdf.inputs:
            bsdf.inputs["Base Color"].default_value = (color[0], color[1], color[2], 1.0)
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = roughness
        if "Alpha" in bsdf.inputs:
            bsdf.inputs["Alpha"].default_value = alpha
        if emission > 0.0 and "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (color[0], color[1], color[2], 1.0)
            bsdf.inputs["Emission Strength"].default_value = emission
    return mat


def get_or_create_emission_transparent_material(
    name: str,
    color: tuple[float, float, float, float],
    strength: float = 1.0,
    mix_factor: float = 0.16,
):
    """Create or reuse a ``Transparent BSDF + Emission -> Mix Shader`` material
    with EEVEE ``surface_render_method = 'BLENDED'``.
    """

    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        try:
            mat.surface_render_method = "BLENDED"
        except Exception:
            pass
    nt = mat.node_tree
    nt.nodes.clear()
    out_nod = nt.nodes.new("ShaderNodeOutputMaterial")
    out_nod.location = (300, 0)
    mix_nod = nt.nodes.new("ShaderNodeMixShader")
    mix_nod.location = (80, 0)
    mix_nod.inputs["Fac"].default_value = float(mix_factor)
    trans_nod = nt.nodes.new("ShaderNodeBsdfTransparent")
    trans_nod.location = (-180, 80)
    emis_nod = nt.nodes.new("ShaderNodeEmission")
    emis_nod.location = (-180, -80)
    emis_nod.inputs["Color"].default_value = (color[0], color[1], color[2], 1.0)
    emis_nod.inputs["Strength"].default_value = float(strength)
    nt.links.new(trans_nod.outputs["BSDF"], mix_nod.inputs[1])
    nt.links.new(emis_nod.outputs["Emission"], mix_nod.inputs[2])
    nt.links.new(mix_nod.outputs["Shader"], out_nod.inputs["Surface"])
    return mat


def get_or_create_colored_cube_material(name: str = "DG_Mat_ColoredCube", emission_strength: float = 0.8):
    """Create or reuse a material reading the FACE-domain ``dg_face_color`` attribute."""

    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out_nod = nt.nodes.new("ShaderNodeOutputMaterial")
    out_nod.location = (320, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (40, 0)
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.3
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = float(emission_strength)
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.location = (-240, 0)
    attr.attribute_name = "dg_face_color"
    nt.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    if "Emission Color" in bsdf.inputs:
        nt.links.new(attr.outputs["Color"], bsdf.inputs["Emission Color"])
    nt.links.new(bsdf.outputs["BSDF"], out_nod.inputs["Surface"])
    return mat


def get_dg_default_material(kind: str):
    """Return one of the built-in out-of-the-box DG visualization materials."""

    if kind == "axis_x":
        return get_or_create_material("DG_Mat_Axis_X", (1.0, 0.10, 0.10, 1.0), alpha=1.0, roughness=0.25, emission=1.5)
    if kind == "axis_y":
        return get_or_create_material("DG_Mat_Axis_Y", (0.12, 1.0, 0.22, 1.0), alpha=1.0, roughness=0.25, emission=1.5)
    if kind == "axis_z":
        return get_or_create_material("DG_Mat_Axis_Z", (0.22, 0.52, 1.0, 1.0), alpha=1.0, roughness=0.25, emission=1.5)
    if kind == "coord_1":
        return get_or_create_material("DG_Mat_CoordGrid_1", (1.0, 0.8556, 0.2443, 1.0), alpha=0.22, roughness=0.45)
    if kind == "coord_2":
        return get_or_create_material("DG_Mat_CoordGrid_2", (1.0, 0.5800, 0.2200, 1.0), alpha=0.22, roughness=0.45)
    if kind == "coord_3":
        return get_or_create_material("DG_Mat_CoordGrid_3", (0.3500, 0.8800, 0.9500, 1.0), alpha=0.22, roughness=0.45)
    if kind == "vector_field":
        return get_or_create_emission_transparent_material(
            "DG_Mat_VectorField", (0.0001, 0.6070, 1.0, 1.0), strength=0.85, mix_factor=0.13
        )
    if kind == "integral_curve":
        return get_or_create_material(
            "DG_Mat_IntegralCurve", (0.8260, 0.1315, 1.0, 1.0), alpha=0.45, roughness=0.4, emission=0.35
        )
    if kind == "active_vector":
        return get_or_create_material(
            "DG_Mat_ActiveVector", (1.0, 0.08, 0.06, 1.0), alpha=1.0, roughness=0.30, emission=1.5
        )
    if kind == "manifold_surface":
        return get_or_create_material("DG_Mat_ManifoldSurface", (0.06, 0.22, 0.42, 1.0), alpha=0.32, roughness=0.35)
    if kind == "colored_cube":
        return get_or_create_colored_cube_material("DG_Mat_ColoredCube", emission_strength=0.8)
    return None


# ---------------------------------------------------------------------------
# Ergonomic Geometry Nodes graph builder
# ---------------------------------------------------------------------------


class GNBuilder:
    """Small wrapper around a ``bpy.types.GeometryNodeTree`` for clean graph construction."""

    def __init__(self, ng: bpy.types.NodeTree):
        self.ng = ng
        self.nodes = ng.nodes
        self.links = ng.links
        self._x = 0
        self._desired_inputs: list[str] = []
        self._desired_outputs: list[str] = []
        self._input_defaults: dict[str, object] = {}
        self._newly_created_inputs: set[str] = set()
        self._saved_defaults: dict[str, object] = {}
        self._saved_in_links: list[tuple[str, bpy.types.NodeSocket]] = []
        self._saved_out_links: list[tuple[str, bpy.types.NodeSocket]] = []

    def clear(self):
        self.nodes.clear()
        self.ng.interface.clear()

    def begin_rebuild(self, owner_node=None):
        """Prepare for an incremental, link-preserving rebuild of *self.ng*."""

        self._desired_inputs = []
        self._desired_outputs = []
        self._input_defaults = {}
        self._newly_created_inputs = set()
        self._saved_defaults = {}
        self._saved_in_links = []
        self._saved_out_links = []

        if owner_node is not None and getattr(owner_node, "node_tree", None) is not None:
            # Snapshot user-edited defaults
            try:
                for s in owner_node.inputs:
                    if hasattr(s, "default_value"):
                        val = s.default_value
                        if hasattr(val, "__len__") and not isinstance(val, str):
                            val = tuple(val)
                        self._saved_defaults[s.name] = val
            except Exception:
                pass

            # Snapshot external links in parent node tree (Scheme B safety net)
            try:
                parent_tree = owner_node.id_data
                if parent_tree is not None and hasattr(parent_tree, "links"):
                    for lnk in list(parent_tree.links):
                        if lnk.to_node == owner_node and lnk.from_socket is not None and lnk.to_socket is not None:
                            self._saved_in_links.append((lnk.to_socket.name, lnk.from_socket))
                        elif lnk.from_node == owner_node and lnk.from_socket is not None and lnk.to_socket is not None:
                            self._saved_out_links.append((lnk.from_socket.name, lnk.to_socket))
            except Exception:
                pass

        # Clear internal nodes only; keep interface sockets intact for diffing!
        self.nodes.clear()

    def _find_iface_item(self, name: str, in_out: str):
        for it in self.ng.interface.items_tree:
            if getattr(it, "in_out", "") == in_out and hasattr(it, "socket_type") and it.name == name:
                return it
        return None

    def end_rebuild(self, owner_node=None):
        """Finalize incremental interface diff, apply defaults, and restore links."""

        desired_in = set(self._desired_inputs)
        desired_out = set(self._desired_outputs)

        # Remove obsolete interface sockets
        for it in list(self.ng.interface.items_tree):
            if not hasattr(it, "socket_type"):
                continue
            io = getattr(it, "in_out", "")
            if io == "INPUT" and it.name not in desired_in:
                try:
                    self.ng.interface.remove(it)
                except Exception:
                    pass
            elif io == "OUTPUT" and it.name not in desired_out:
                try:
                    self.ng.interface.remove(it)
                except Exception:
                    pass

        # Reorder inputs & outputs to match declaration order (two passes)
        try:
            for _pass in range(2):
                for target_idx, name in enumerate(self._desired_outputs):
                    outs = [
                        it for it in self.ng.interface.items_tree
                        if getattr(it, "in_out", "") == "OUTPUT" and hasattr(it, "socket_type")
                    ]
                    idx = next((i for i, it in enumerate(outs) if it.name == name), None)
                    if idx is not None and idx != target_idx:
                        self.ng.interface.move(outs[idx], target_idx)
                for target_idx, name in enumerate(self._desired_inputs):
                    ins = [
                        it for it in self.ng.interface.items_tree
                        if getattr(it, "in_out", "") == "INPUT" and hasattr(it, "socket_type")
                    ]
                    idx = next((i for i, it in enumerate(ins) if it.name == name), None)
                    if idx is not None and idx != target_idx:
                        self.ng.interface.move(ins[idx], target_idx)
        except Exception:
            pass

        if owner_node is None:
            return

        first_bind = getattr(owner_node, "node_tree", None) is None
        if first_bind:
            owner_node.node_tree = self.ng

        # Apply defaults to newly created sockets (or all sockets on first bind)
        for name, default in self._input_defaults.items():
            if not first_bind and name not in self._newly_created_inputs and name in self._saved_defaults:
                continue
            sock = owner_node.inputs.get(name)
            if sock is not None and hasattr(sock, "default_value") and default is not None:
                try:
                    sock.default_value = default
                except Exception:
                    pass

        # Restore preserved user defaults when a socket had to be recreated (e.g. type change)
        if not first_bind:
            for name, val in self._saved_defaults.items():
                if name in self._newly_created_inputs:
                    sock = owner_node.inputs.get(name)
                    if sock is not None and hasattr(sock, "default_value"):
                        try:
                            sock.default_value = val
                        except Exception:
                            pass

        # Safety net: restore any external links dropped during interface changes
        try:
            parent_tree = owner_node.id_data
            if parent_tree is not None and hasattr(parent_tree, "links"):
                for to_name, from_sock in self._saved_in_links:
                    to_sock = owner_node.inputs.get(to_name)
                    if to_sock is None:
                        continue
                    if not any(l.from_socket == from_sock for l in to_sock.links):
                        try:
                            parent_tree.links.new(from_sock, to_sock)
                        except Exception:
                            pass
                for from_name, to_sock in self._saved_out_links:
                    from_sock = owner_node.outputs.get(from_name)
                    if from_sock is None:
                        continue
                    if not any(l.to_socket == to_sock for l in from_sock.links):
                        try:
                            parent_tree.links.new(from_sock, to_sock)
                        except Exception:
                            pass
        except Exception:
            pass

    def new(self, bl_idname: str, name: str | None = None, loc: tuple[float, float] | None = None):
        node = self.nodes.new(bl_idname)
        if name:
            node.name = name
        if loc is not None:
            node.location = loc
        else:
            node.location = (self._x, 0)
            self._x += 20
        return node

    def link(self, src, dst):
        if src is None or dst is None:
            return None
        return self.links.new(src, dst)

    def add_input(self, name: str, socket_type: str, default=None, min_value=None, max_value=None, description: str = ""):
        self._desired_inputs.append(name)
        if default is not None:
            self._input_defaults[name] = default

        it = self._find_iface_item(name, "INPUT")
        if it is not None and getattr(it, "socket_type", "") != socket_type:
            try:
                self.ng.interface.remove(it)
            except Exception:
                pass
            it = None

        if it is None:
            it = self.ng.interface.new_socket(name, in_out="INPUT", socket_type=socket_type)
            self._newly_created_inputs.add(name)

        if default is not None and hasattr(it, "default_value"):
            try:
                it.default_value = default
            except Exception:
                pass
        if min_value is not None and hasattr(it, "min_value"):
            try:
                it.min_value = min_value
            except Exception:
                pass
        if max_value is not None and hasattr(it, "max_value"):
            try:
                it.max_value = max_value
            except Exception:
                pass
        if description and hasattr(it, "description"):
            try:
                it.description = description
            except Exception:
                pass
        return it

    def add_output(self, name: str, socket_type: str, description: str = ""):
        self._desired_outputs.append(name)
        it = self._find_iface_item(name, "OUTPUT")
        if it is not None and getattr(it, "socket_type", "") != socket_type:
            try:
                self.ng.interface.remove(it)
            except Exception:
                pass
            it = None

        if it is None:
            it = self.ng.interface.new_socket(name, in_out="OUTPUT", socket_type=socket_type)

        if description and hasattr(it, "description"):
            try:
                it.description = description
            except Exception:
                pass
        return it

    # --- Constants ---
    def val(self, v: float):
        n = self.new("ShaderNodeValue")
        n.outputs[0].default_value = float(v)
        return n.outputs[0]

    def vec_const(self, x: float, y: float, z: float):
        n = self.new("ShaderNodeCombineXYZ")
        n.inputs[0].default_value = float(x)
        n.inputs[1].default_value = float(y)
        n.inputs[2].default_value = float(z)
        return n.outputs[0]

    def pair_repeat(self, ri, ro):
        """Pair Repeat Input/Output and normalize the default Geometry item name under translated UIs."""
        ri.pair_with_output(ro)
        try:
            if len(ro.repeat_items) > 0 and ro.repeat_items[0].socket_type == "GEOMETRY":
                ro.repeat_items[0].name = "Geometry"
        except Exception:
            pass

    def _connect_or_set(self, sock, arg):
        if isinstance(arg, bpy.types.NodeSocket):
            self.link(arg, sock)
        elif arg is not None:
            sock.default_value = arg

    # --- Scalar math ---
    def math(self, op: str, a, b=None, c=None, clamp: bool = False):
        n = self.new("ShaderNodeMath")
        n.operation = op
        n.use_clamp = clamp
        self._connect_or_set(n.inputs[0], a)
        if b is not None and len(n.inputs) > 1:
            self._connect_or_set(n.inputs[1], b)
        if c is not None and len(n.inputs) > 2:
            self._connect_or_set(n.inputs[2], c)
        return n.outputs[0]

    def add(self, a, b):
        return self.math("ADD", a, b)

    def sub(self, a, b):
        return self.math("SUBTRACT", a, b)

    def mul(self, a, b):
        return self.math("MULTIPLY", a, b)

    def div(self, a, b):
        return self.math("DIVIDE", a, b)

    def safe_div(self, a, b, eps: float = 1e-8):
        # Preserve sign of denominator when near zero
        abs_b = self.math("ABSOLUTE", b)
        is_small = self.compare("FLOAT", "LESS_THAN", abs_b, eps)
        safe_b = self.switch("FLOAT", is_small, b, eps)
        return self.div(a, safe_b)

    # --- Vector math ---
    def vmath(self, op: str, a, b=None, c=None, scale=None):
        n = self.new("ShaderNodeVectorMath")
        n.operation = op
        self._connect_or_set(n.inputs[0], a)
        if b is not None and len(n.inputs) > 1:
            self._connect_or_set(n.inputs[1], b)
        if c is not None and len(n.inputs) > 2:
            self._connect_or_set(n.inputs[2], c)
        if scale is not None:
            for s in n.inputs:
                if s.name == "Scale":
                    self._connect_or_set(s, scale)
                    break
        if op in {"DOT_PRODUCT", "LENGTH", "DISTANCE"}:
            return n.outputs["Value"]
        return n.outputs["Vector"]

    def vadd(self, a, b):
        return self.vmath("ADD", a, b)

    def vsub(self, a, b):
        return self.vmath("SUBTRACT", a, b)

    def vscale(self, v, s):
        return self.vmath("SCALE", v, scale=s)

    def vdot(self, a, b):
        return self.vmath("DOT_PRODUCT", a, b)

    def vcross(self, a, b):
        return self.vmath("CROSS_PRODUCT", a, b)

    def vlen(self, v):
        return self.vmath("LENGTH", v)

    def vnorm(self, v):
        return self.vmath("NORMALIZE", v)

    def comb_xyz(self, x=0.0, y=0.0, z=0.0):
        n = self.new("ShaderNodeCombineXYZ")
        self._connect_or_set(n.inputs["X"], x)
        self._connect_or_set(n.inputs["Y"], y)
        self._connect_or_set(n.inputs["Z"], z)
        return n.outputs["Vector"]

    def sep_xyz(self, v):
        n = self.new("ShaderNodeSeparateXYZ")
        self._connect_or_set(n.inputs["Vector"], v)
        return n.outputs["X"], n.outputs["Y"], n.outputs["Z"]

    # --- Comparison & Switch ---
    def compare(self, data_type: str, op: str, a, b):
        n = self.new("FunctionNodeCompare")
        n.data_type = data_type
        n.operation = op
        idx_a = next(i for i, s in enumerate(n.inputs) if s.enabled and s.name == "A")
        idx_b = next(i for i, s in enumerate(n.inputs) if s.enabled and s.name == "B")
        self._connect_or_set(n.inputs[idx_a], a)
        self._connect_or_set(n.inputs[idx_b], b)
        return n.outputs["Result"]

    def switch(self, input_type: str, cond, false_val, true_val):
        n = self.new("GeometryNodeSwitch")
        n.input_type = input_type
        self._connect_or_set(n.inputs["Switch"], cond)
        self._connect_or_set(n.inputs["False"], false_val)
        self._connect_or_set(n.inputs["True"], true_val)
        return n.outputs["Output"]

    # --- Closure evaluation ---
    def eval_closure_vec(self, closure_sock, in_name: str, in_val, out_name: str):
        ev = self.new("NodeEvaluateClosure")
        ev.input_items.new("VECTOR", in_name)
        ev.output_items.new("VECTOR", out_name)
        self._connect_or_set(ev.inputs["Closure"], closure_sock)
        self._connect_or_set(ev.inputs[in_name], in_val)
        return ev.outputs[out_name]

    def eval_closure(
        self,
        closure_sock,
        inputs: list[tuple[str, str, object]],
        outputs: list[tuple[str, str]],
    ) -> dict[str, bpy.types.NodeSocket]:
        """Evaluate a Closure with arbitrary typed inputs and outputs."""
        ev = self.new("NodeEvaluateClosure")
        for stype, sname, _val in inputs:
            ev.input_items.new(stype, sname)
        for stype, sname in outputs:
            ev.output_items.new(stype, sname)
        self._connect_or_set(ev.inputs["Closure"], closure_sock)
        for _stype, sname, val in inputs:
            if val is not None:
                self._connect_or_set(ev.inputs[sname], val)
        return {sname: ev.outputs[sname] for _stype, sname in outputs}

    # --- Matrix & Rotation ---
    def combine_matrix_cols(self, c1, c2, c3, c4):
        """Build a 4x4 affine matrix from 4 column vectors (c1, c2, c3 linear, c4 translation)."""
        m = self.new("FunctionNodeCombineMatrix")
        cols = (c1, c2, c3, c4)
        for col_idx, col_vec in enumerate(cols, start=1):
            x, y, z = self.sep_xyz(col_vec)
            w = 1.0 if col_idx == 4 else 0.0
            self._connect_or_set(m.inputs[f"Column {col_idx} Row 1"], x)
            self._connect_or_set(m.inputs[f"Column {col_idx} Row 2"], y)
            self._connect_or_set(m.inputs[f"Column {col_idx} Row 3"], z)
            m.inputs[f"Column {col_idx} Row 4"].default_value = w
        return m.outputs["Matrix"]

    def axes_to_rotation(self, primary, secondary, primary_axis: str = "Z", secondary_axis: str = "X"):
        n = self.new("FunctionNodeAxesToRotation")
        n.primary_axis = primary_axis
        n.secondary_axis = secondary_axis
        self._connect_or_set(n.inputs["Primary Axis"], primary)
        self._connect_or_set(n.inputs["Secondary Axis"], secondary)
        return n.outputs["Rotation"]

    def align_rotation_to_vector(self, vec, axis: str = "Z", pivot: str = "AUTO"):
        n = self.new("FunctionNodeAlignRotationToVector")
        n.axis = axis
        n.pivot_axis = pivot
        self._connect_or_set(n.inputs["Vector"], vec)
        return n.outputs["Rotation"]

    def transform_geom(self, geom, translation=None, rotation=None, scale=None, matrix=None):
        tr = self.new("GeometryNodeTransform")
        self._connect_or_set(tr.inputs["Geometry"], geom)
        if matrix is not None:
            tr.inputs["Mode"].default_value = "Matrix"
            self._connect_or_set(tr.inputs["Transform"], matrix)
        else:
            tr.inputs["Mode"].default_value = "Components"
            if translation is not None:
                self._connect_or_set(tr.inputs["Translation"], translation)
            if rotation is not None:
                self._connect_or_set(tr.inputs["Rotation"], rotation)
            if scale is not None:
                self._connect_or_set(tr.inputs["Scale"], scale)
        return tr.outputs["Geometry"]

    def set_material(self, geom, mat_sock):
        n = self.new("GeometryNodeSetMaterial")
        self._connect_or_set(n.inputs["Geometry"], geom)
        self._connect_or_set(n.inputs["Material"], mat_sock)
        return n.outputs["Geometry"]

    def join(self, *geoms):
        n = self.new("GeometryNodeJoinGeometry")
        for g in geoms:
            if g is not None:
                self.link(g, n.inputs["Geometry"])
        return n.outputs["Geometry"]

    def curve_to_mesh(self, curve, radius, resolution=8, fill_caps=True):
        prof = self.new("GeometryNodeCurvePrimitiveCircle")
        self._connect_or_set(prof.inputs["Resolution"], resolution)
        self._connect_or_set(prof.inputs["Radius"], radius)
        c2m = self.new("GeometryNodeCurveToMesh")
        self._connect_or_set(c2m.inputs["Curve"], curve)
        self.link(prof.outputs["Curve"], c2m.inputs["Profile Curve"])
        c2m.inputs["Fill Caps"].default_value = fill_caps
        return c2m.outputs["Mesh"]


# ---------------------------------------------------------------------------
# Formula parsing & AST -> Geometry Nodes compiler (reuses latex_parser.py)
# ---------------------------------------------------------------------------


_CONSTANTS = {
    "pi": math.pi,
    "π": math.pi,
    "e": math.e,
    "tau": math.tau,
}

_UNARY_FUNCS = {
    "sin": "SINE",
    "cos": "COSINE",
    "tan": "TANGENT",
    "asin": "ARCSINE",
    "arcsin": "ARCSINE",
    "acos": "ARCCOSINE",
    "arccos": "ARCCOSINE",
    "atan": "ARCTANGENT",
    "arctan": "ARCTANGENT",
    "sinh": "SINH",
    "cosh": "COSH",
    "tanh": "TANH",
    "sqrt": "SQRT",
    "abs": "ABSOLUTE",
    "exp": "EXPONENT",
    "ln": "LOGARITHM",
    "log": "LOGARITHM",
    "sign": "SIGN",
    "floor": "FLOOR",
    "ceil": "CEIL",
    "round": "ROUND",
    "fract": "FRACT",
    "radians": "RADIANS",
    "degrees": "DEGREES",
}

_BINARY_FUNCS = {
    "atan2": "ARCTAN2",
    "min": "MINIMUM",
    "max": "MAXIMUM",
    "pow": "POWER",
    "mod": "MODULO",
}


def parse_formula_to_ast(raw: str) -> ast.Expression:
    """Parse either a plain Python math expression or a LaTeX expression into an AST.

    Reuses ``latex_parser.parse_latex`` when LaTeX syntax (``\\``, ``^``, ``{``)
    is present or when plain ``ast.parse`` fails.
    """

    text = (raw or "").strip()
    if not text:
        return ast.parse("0.0", mode="eval")

    needs_latex = any(ch in text for ch in ("\\", "{", "}", "^"))
    if not needs_latex:
        normalized = text.replace("π", "pi")
        try:
            return ast.parse(normalized, mode="eval")
        except SyntaxError:
            pass

    parsed = parse_latex(text)
    expr = parsed.expression.replace("π", "pi")
    return ast.parse(expr, mode="eval")


def collect_formula_variables(tree: ast.AST, builtins: set[str]) -> list[str]:
    """Collect free variable names referenced in an AST (excluding builtins/functions)."""

    found: list[str] = []
    seen: set[str] = set()
    func_names = set(_UNARY_FUNCS) | set(_BINARY_FUNCS) | {"clamp"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            name = node.id
            if name in builtins or name in _CONSTANTS or name in func_names:
                continue
            if name not in seen:
                seen.add(name)
                found.append(name)
    return found


def _ast_num(val: float) -> ast.Constant:
    return ast.Constant(value=float(val))


def _is_const(node: ast.AST, target: float | None = None, tol: float = 1e-15) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if target is None:
            return True
        return abs(float(node.value) - target) <= tol
    return False


def _const_val(node: ast.AST) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _CONSTANTS:
        return float(_CONSTANTS[node.id])
    return None


def _bin(left: ast.AST, op: ast.operator, right: ast.AST) -> ast.AST:
    return simplify_ast(ast.BinOp(left=left, op=op, right=right))


def _call(fname: str, *args: ast.AST) -> ast.AST:
    return simplify_ast(ast.Call(func=ast.Name(id=fname, ctx=ast.Load()), args=list(args), keywords=[]))


def simplify_ast(node: ast.AST) -> ast.AST:
    """Lightweight algebraic simplifier & constant folder for symbolic derivatives."""

    if isinstance(node, ast.Expression):
        return ast.Expression(body=simplify_ast(node.body))

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            v = float(node.value)
            return _ast_num(0.0 if v == 0.0 else v)
        return node

    if isinstance(node, ast.Name):
        return node

    if isinstance(node, ast.UnaryOp):
        opnd = simplify_ast(node.operand)
        cv = _const_val(opnd)
        if isinstance(node.op, ast.UAdd):
            return opnd
        if isinstance(node.op, ast.USub):
            if cv is not None:
                return _ast_num(-cv)
            if isinstance(opnd, ast.UnaryOp) and isinstance(opnd.op, ast.USub):
                return opnd.operand
            return ast.UnaryOp(op=ast.USub(), operand=opnd)
        return ast.UnaryOp(op=node.op, operand=opnd)

    if isinstance(node, ast.BinOp):
        left = simplify_ast(node.left)
        right = simplify_ast(node.right)
        lv = _const_val(left)
        rv = _const_val(right)
        op = node.op

        if lv is not None and rv is not None:
            try:
                if isinstance(op, ast.Add):
                    return _ast_num(lv + rv)
                if isinstance(op, ast.Sub):
                    return _ast_num(lv - rv)
                if isinstance(op, ast.Mult):
                    return _ast_num(lv * rv)
                if isinstance(op, ast.Div) and abs(rv) > 1e-30:
                    return _ast_num(lv / rv)
                if isinstance(op, ast.Pow):
                    return _ast_num(lv ** rv)
            except Exception:
                pass

        if isinstance(op, ast.Add):
            if _is_const(left, 0.0):
                return right
            if _is_const(right, 0.0):
                return left
        elif isinstance(op, ast.Sub):
            if _is_const(right, 0.0):
                return left
            if _is_const(left, 0.0):
                return simplify_ast(ast.UnaryOp(op=ast.USub(), operand=right))
            if ast.dump(left) == ast.dump(right):
                return _ast_num(0.0)
        elif isinstance(op, ast.Mult):
            if _is_const(left, 0.0) or _is_const(right, 0.0):
                return _ast_num(0.0)
            if _is_const(left, 1.0):
                return right
            if _is_const(right, 1.0):
                return left
            if _is_const(left, -1.0):
                return simplify_ast(ast.UnaryOp(op=ast.USub(), operand=right))
            if _is_const(right, -1.0):
                return simplify_ast(ast.UnaryOp(op=ast.USub(), operand=left))
        elif isinstance(op, ast.Div):
            if _is_const(left, 0.0):
                return _ast_num(0.0)
            if _is_const(right, 1.0):
                return left
            if _is_const(right, -1.0):
                return simplify_ast(ast.UnaryOp(op=ast.USub(), operand=left))
        elif isinstance(op, ast.Pow):
            if _is_const(right, 0.0):
                return _ast_num(1.0)
            if _is_const(right, 1.0):
                return left
            if _is_const(left, 1.0):
                return _ast_num(1.0)
            if _is_const(left, 0.0) and rv is not None and rv > 0.0:
                return _ast_num(0.0)

        return ast.BinOp(left=left, op=op, right=right)

    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        args = [simplify_ast(a) for a in node.args]
        return ast.Call(func=node.func, args=args, keywords=[])

    return node


def substitute_ast(node: ast.AST, mapping: dict[str, ast.AST]) -> ast.AST:
    """Replace variable references matching keys in *mapping* with AST copies."""

    if isinstance(node, ast.Expression):
        return ast.Expression(body=substitute_ast(node.body, mapping))
    if isinstance(node, ast.Name):
        if node.id in mapping:
            return copy.deepcopy(mapping[node.id])
        return node
    if isinstance(node, ast.UnaryOp):
        return ast.UnaryOp(op=node.op, operand=substitute_ast(node.operand, mapping))
    if isinstance(node, ast.BinOp):
        return ast.BinOp(
            left=substitute_ast(node.left, mapping),
            op=node.op,
            right=substitute_ast(node.right, mapping),
        )
    if isinstance(node, ast.Call):
        return ast.Call(
            func=node.func,
            args=[substitute_ast(a, mapping) for a in node.args],
            keywords=[],
        )
    return node


def diff_ast(node: ast.AST, var: str) -> ast.AST:
    """Symbolic partial derivative d(node)/d(var) with algebraic simplification."""

    if isinstance(node, ast.Expression):
        return ast.Expression(body=simplify_ast(diff_ast(node.body, var)))

    if isinstance(node, ast.Constant):
        return _ast_num(0.0)

    if isinstance(node, ast.Name):
        return _ast_num(1.0 if node.id == var else 0.0)

    if isinstance(node, ast.UnaryOp):
        du = diff_ast(node.operand, var)
        if isinstance(node.op, ast.UAdd):
            return du
        if isinstance(node.op, ast.USub):
            return simplify_ast(ast.UnaryOp(op=ast.USub(), operand=du))
        raise ValueError(f"Unsupported unary op in diff_ast: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        f, g = node.left, node.right
        df = diff_ast(f, var)
        dg = diff_ast(g, var)
        op = node.op

        if isinstance(op, ast.Add):
            return _bin(df, ast.Add(), dg)
        if isinstance(op, ast.Sub):
            return _bin(df, ast.Sub(), dg)
        if isinstance(op, ast.Mult):
            return _bin(_bin(df, ast.Mult(), g), ast.Add(), _bin(f, ast.Mult(), dg))
        if isinstance(op, ast.Div):
            num = _bin(_bin(df, ast.Mult(), g), ast.Sub(), _bin(f, ast.Mult(), dg))
            den = _bin(g, ast.Pow(), _ast_num(2.0))
            return _bin(num, ast.Div(), den)
        if isinstance(op, ast.Pow):
            if _is_const(dg, 0.0):
                # Power rule: g * f^(g - 1) * df
                gm1 = _bin(g, ast.Sub(), _ast_num(1.0))
                return _bin(_bin(g, ast.Mult(), _bin(f, ast.Pow(), gm1)), ast.Mult(), df)
            # General f^g * (dg * ln(|f|) + g * df / f)
            ln_f = _call("ln", _call("max", _call("abs", f), _ast_num(1e-14)))
            term1 = _bin(dg, ast.Mult(), ln_f)
            term2 = _bin(g, ast.Mult(), _bin(df, ast.Div(), f))
            return _bin(_bin(f, ast.Pow(), g), ast.Mult(), _bin(term1, ast.Add(), term2))
        if isinstance(op, (ast.Mod, ast.FloorDiv)):
            return df if isinstance(op, ast.Mod) else _ast_num(0.0)
        raise ValueError(f"Unsupported binary op in diff_ast: {type(op).__name__}")

    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fname = node.func.id
        args = node.args
        if len(args) == 1:
            u = args[0]
            du = diff_ast(u, var)
            if _is_const(du, 0.0):
                return _ast_num(0.0)
            if fname == "sin":
                return _bin(_call("cos", u), ast.Mult(), du)
            if fname == "cos":
                return _bin(simplify_ast(ast.UnaryOp(op=ast.USub(), operand=_call("sin", u))), ast.Mult(), du)
            if fname == "tan":
                return _bin(du, ast.Div(), _bin(_call("cos", u), ast.Pow(), _ast_num(2.0)))
            if fname in ("asin", "arcsin"):
                den = _call("sqrt", _call("max", _bin(_ast_num(1.0), ast.Sub(), _bin(u, ast.Pow(), _ast_num(2.0))), _ast_num(1e-12)))
                return _bin(du, ast.Div(), den)
            if fname in ("acos", "arccos"):
                den = _call("sqrt", _call("max", _bin(_ast_num(1.0), ast.Sub(), _bin(u, ast.Pow(), _ast_num(2.0))), _ast_num(1e-12)))
                return simplify_ast(ast.UnaryOp(op=ast.USub(), operand=_bin(du, ast.Div(), den)))
            if fname in ("atan", "arctan"):
                return _bin(du, ast.Div(), _bin(_ast_num(1.0), ast.Add(), _bin(u, ast.Pow(), _ast_num(2.0))))
            if fname == "sinh":
                return _bin(_call("cosh", u), ast.Mult(), du)
            if fname == "cosh":
                return _bin(_call("sinh", u), ast.Mult(), du)
            if fname == "tanh":
                return _bin(du, ast.Div(), _bin(_call("cosh", u), ast.Pow(), _ast_num(2.0)))
            if fname == "exp":
                return _bin(_call("exp", u), ast.Mult(), du)
            if fname in ("ln", "log"):
                return _bin(du, ast.Div(), u)
            if fname == "sqrt":
                den = _bin(_ast_num(2.0), ast.Mult(), _call("sqrt", _call("max", u, _ast_num(1e-14))))
                return _bin(du, ast.Div(), den)
            if fname == "abs":
                return _bin(_call("sign", u), ast.Mult(), du)
            if fname == "radians":
                return _bin(_ast_num(math.pi / 180.0), ast.Mult(), du)
            if fname == "degrees":
                return _bin(_ast_num(180.0 / math.pi), ast.Mult(), du)
            if fname in ("sign", "floor", "ceil", "round"):
                return _ast_num(0.0)
            if fname == "fract":
                return du

        if len(args) == 2:
            a, b_arg = args[0], args[1]
            if fname == "atan2":
                da = diff_ast(a, var)
                db = diff_ast(b_arg, var)
                num = _bin(_bin(da, ast.Mult(), b_arg), ast.Sub(), _bin(a, ast.Mult(), db))
                den = _call(
                    "max",
                    _bin(_bin(a, ast.Pow(), _ast_num(2.0)), ast.Add(), _bin(b_arg, ast.Pow(), _ast_num(2.0))),
                    _ast_num(1e-14),
                )
                return _bin(num, ast.Div(), den)
            if fname == "pow":
                return diff_ast(ast.BinOp(left=a, op=ast.Pow(), right=b_arg), var)
            if fname in ("ln", "log"):
                return diff_ast(ast.BinOp(left=_call("ln", a), op=ast.Div(), right=_call("ln", b_arg)), var)

        raise ValueError(f"Unsupported function in diff_ast: '{fname}' with {len(args)} args")

    raise ValueError(f"Unsupported AST node in diff_ast: {type(node).__name__}")


def emit_ast_scalar(
    b: GNBuilder,
    node: ast.AST,
    env: dict[str, bpy.types.NodeSocket],
    memo: dict[str, bpy.types.NodeSocket] | None = None,
):
    """Emit Geometry Nodes ``ShaderNodeMath`` graph for a scalar AST expression.

    Supports optional *memo* dict for Common Subexpression Elimination (CSE)
    across multiple derivative expressions sharing the same *env*.
    """

    if isinstance(node, ast.Expression):
        return emit_ast_scalar(b, node.body, env, memo)

    key = ast.dump(node) if memo is not None else None
    if memo is not None and key in memo:
        return memo[key]

    def _store(sock):
        if memo is not None and key is not None:
            memo[key] = sock
        return sock

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return _store(b.val(float(node.value)))
        raise ValueError(f"Unsupported constant: {node.value!r}")

    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _CONSTANTS:
            return _store(b.val(_CONSTANTS[node.id]))
        raise ValueError(f"Unknown variable '{node.id}'")

    if isinstance(node, ast.UnaryOp):
        operand = emit_ast_scalar(b, node.operand, env, memo)
        if isinstance(node.op, ast.UAdd):
            return _store(operand)
        if isinstance(node.op, ast.USub):
            return _store(b.mul(operand, -1.0))
        raise ValueError(f"Unsupported unary operator: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        left = emit_ast_scalar(b, node.left, env, memo)
        right = emit_ast_scalar(b, node.right, env, memo)
        if isinstance(node.op, ast.Add):
            return _store(b.add(left, right))
        if isinstance(node.op, ast.Sub):
            return _store(b.sub(left, right))
        if isinstance(node.op, ast.Mult):
            return _store(b.mul(left, right))
        if isinstance(node.op, ast.Div):
            return _store(b.div(left, right))
        if isinstance(node.op, ast.Pow):
            return _store(b.math("POWER", left, right))
        if isinstance(node.op, ast.Mod):
            return _store(b.math("MODULO", left, right))
        if isinstance(node.op, ast.FloorDiv):
            return _store(b.math("FLOOR", b.div(left, right)))
        raise ValueError(f"Unsupported binary operator: {type(node.op).__name__}")

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ValueError("Only direct function calls are supported")
        fname = node.func.id
        args = [emit_ast_scalar(b, arg, env, memo) for arg in node.args]

        if fname in ("ln", "log"):
            if len(args) == 1:
                return _store(b.math("LOGARITHM", args[0], math.e))
            if len(args) == 2:
                return _store(b.math("LOGARITHM", args[0], args[1]))
            raise ValueError(f"{fname}() expects 1 or 2 arguments")

        if fname in _UNARY_FUNCS:
            if len(args) != 1:
                raise ValueError(f"{fname}() expects 1 argument")
            return _store(b.math(_UNARY_FUNCS[fname], args[0]))

        if fname in _BINARY_FUNCS:
            if len(args) != 2:
                raise ValueError(f"{fname}() expects 2 arguments")
            return _store(b.math(_BINARY_FUNCS[fname], args[0], args[1]))

        if fname == "clamp":
            if len(args) != 3:
                raise ValueError("clamp() expects 3 arguments")
            return _store(b.math("MINIMUM", b.math("MAXIMUM", args[0], args[1]), args[2]))

        raise ValueError(f"Unsupported function '{fname}'")

    raise ValueError(f"Unsupported syntax node: {type(node).__name__}")


# ---------------------------------------------------------------------------
# Standard Arrow & Orthogonal Triad prototypes (tail strictly at (0, 0, 0))
# ---------------------------------------------------------------------------


def build_arrow_mesh(
    b: GNBuilder,
    shaft_radius,
    head_radius,
    head_ratio,
    resolution=12,
    material=None,
):
    """Build a unit-length (+Z) arrow mesh with tail strictly at (0, 0, 0)."""

    clamped_ratio = b.math("MINIMUM", b.math("MAXIMUM", head_ratio, 0.05), 0.9)
    shaft_len = b.sub(1.0, clamped_ratio)

    cyl = b.new("GeometryNodeMeshCylinder")
    b._connect_or_set(cyl.inputs["Vertices"], resolution)
    b._connect_or_set(cyl.inputs["Radius"], shaft_radius)
    b._connect_or_set(cyl.inputs["Depth"], shaft_len)
    shaft_z = b.mul(shaft_len, 0.5)
    shaft_geom = b.transform_geom(cyl.outputs["Mesh"], translation=b.comb_xyz(0.0, 0.0, shaft_z))

    cone = b.new("GeometryNodeMeshCone")
    b._connect_or_set(cone.inputs["Vertices"], resolution)
    cone.inputs["Radius Top"].default_value = 0.0
    b._connect_or_set(cone.inputs["Radius Bottom"], head_radius)
    b._connect_or_set(cone.inputs["Depth"], clamped_ratio)
    # GeometryNodeMeshCone's base is already at Z=0 and tip at Z=Depth; translate by shaft_len directly.
    head_geom = b.transform_geom(cone.outputs["Mesh"], translation=b.comb_xyz(0.0, 0.0, shaft_len))

    arrow = b.join(shaft_geom, head_geom)
    if material is not None:
        arrow = b.set_material(arrow, material)
    return arrow


def build_triad_mesh(
    b: GNBuilder,
    is_3d,
    shaft_radius,
    head_radius,
    head_ratio,
    resolution=12,
    mat_x=None,
    mat_y=None,
    mat_z=None,
):
    """Build an orthogonal triad (+X Red, +Y Green, +Z Blue) rooted at (0, 0, 0)."""

    base_arrow = build_arrow_mesh(b, shaft_radius, head_radius, head_ratio, resolution, material=None)

    # +X arrow: rotate +Z by +90 deg around Y
    rot_x = b.align_rotation_to_vector((1.0, 0.0, 0.0), axis="Z")
    arrow_x = b.transform_geom(base_arrow, rotation=rot_x)
    if mat_x is not None:
        arrow_x = b.set_material(arrow_x, mat_x)

    # +Y arrow: rotate +Z by -90 deg around X
    rot_y = b.align_rotation_to_vector((0.0, 1.0, 0.0), axis="Z")
    arrow_y = b.transform_geom(base_arrow, rotation=rot_y)
    if mat_y is not None:
        arrow_y = b.set_material(arrow_y, mat_y)

    # +Z arrow
    arrow_z = base_arrow
    if mat_z is not None:
        arrow_z = b.set_material(arrow_z, mat_z)

    triad_2d = b.join(arrow_x, arrow_y)
    triad_3d = b.join(arrow_x, arrow_y, arrow_z)
    return b.switch("GEOMETRY", is_3d, triad_2d, triad_3d)


# ---------------------------------------------------------------------------
# Numerical differential geometry kernels (RK4, Lie drag, Christoffel)
# ---------------------------------------------------------------------------


def build_rk4_position_step(b: GNBuilder, field_closure, p, h):
    """Single RK4 step for dp/dt = V(p)."""

    half_h = b.mul(h, 0.5)
    k1 = b.eval_closure_vec(field_closure, "Position", p, "Vector")
    p2 = b.vadd(p, b.vscale(k1, half_h))
    k2 = b.eval_closure_vec(field_closure, "Position", p2, "Vector")
    p3 = b.vadd(p, b.vscale(k2, half_h))
    k3 = b.eval_closure_vec(field_closure, "Position", p3, "Vector")
    p4 = b.vadd(p, b.vscale(k3, h))
    k4 = b.eval_closure_vec(field_closure, "Position", p4, "Vector")

    weighted = b.vadd(
        b.vadd(k1, b.vscale(k2, 2.0)),
        b.vadd(b.vscale(k3, 2.0), k4),
    )
    return b.vadd(p, b.vscale(weighted, b.div(h, 6.0)))


def build_directional_deriv(b: GNBuilder, field_closure, p, u, eps):
    """Central-difference directional derivative:
    D_u V(p) = (V(p + eps * u_hat) - V(p - eps * u_hat)) / (2 * eps) * ||u||
    with safe zero-vector guard.
    """

    ulen = b.vlen(u)
    is_zero = b.compare("FLOAT", "LESS_THAN", ulen, 1e-12)
    u_hat = b.vnorm(u)
    delta = b.vscale(u_hat, eps)
    v_plus = b.eval_closure_vec(field_closure, "Position", b.vadd(p, delta), "Vector")
    v_minus = b.eval_closure_vec(field_closure, "Position", b.vsub(p, delta), "Vector")
    factor = b.div(ulen, b.mul(2.0, b.math("MAXIMUM", eps, 1e-7)))
    deriv = b.vscale(b.vsub(v_plus, v_minus), factor)
    return b.switch("VECTOR", is_zero, deriv, (0.0, 0.0, 0.0))


def _get_or_build_field_dir_kernel():
    """Shared reusable GeometryNodeTree kernel for exact-or-FD directional derivative D_u V(p)."""
    kname = ".DG_Kernel_FieldDirDeriv_v4"
    ng = bpy.data.node_groups.get(kname)
    if ng is not None and len(ng.nodes) > 0:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(kname, "GeometryNodeTree")
        ng.use_fake_user = False

    kb = GNBuilder(ng)
    kb.begin_rebuild(None)
    kb.add_output("dU", "NodeSocketVector")
    kb.add_input("Field", "NodeSocketClosure")
    kb.add_input("Position", "NodeSocketVector")
    kb.add_input("U", "NodeSocketVector")
    kb.add_input("Epsilon", "NodeSocketFloat", default=1e-3)
    kb.add_input("HasExact", "NodeSocketBool", default=False)
    kb.add_input("Jx", "NodeSocketVector")
    kb.add_input("Jy", "NodeSocketVector")
    kb.add_input("Jz", "NodeSocketVector")

    kin = kb.new("NodeGroupInput", "Group Input", (-400, 0))
    kout = kb.new("NodeGroupOutput", "Group Output", (400, 0))

    u = kin.outputs["U"]
    ux, uy, uz = kb.sep_xyz(u)
    exact_du = kb.vadd(
        kb.vadd(kb.vscale(kin.outputs["Jx"], ux), kb.vscale(kin.outputs["Jy"], uy)),
        kb.vscale(kin.outputs["Jz"], uz),
    )
    fd_du = build_directional_deriv(kb, kin.outputs["Field"], kin.outputs["Position"], u, kin.outputs["Epsilon"])
    kb.link(kb.switch("VECTOR", kin.outputs["HasExact"], fd_du, exact_du), kout.inputs["dU"])
    kb.end_rebuild(None)
    return ng


def _eval_field_and_pushforward(b: GNBuilder, field_closure, pt, vecs: list, eps):
    """Evaluate V(pt) and directional derivatives D_{u_i} V(pt) for all u_i in *vecs*.

    Automatically uses exact symbolic Jacobian columns (Jx, Jy, Jz) when the
    upstream Closure provides ``HasExact == True`` (1 closure evaluation total!),
    and seamlessly falls back to central finite differences for black-box Closures.
    """

    res = b.eval_closure(
        field_closure,
        [("VECTOR", "Position", pt)],
        [
            ("VECTOR", "Vector"),
            ("BOOLEAN", "HasExact"),
            ("VECTOR", "Jx"),
            ("VECTOR", "Jy"),
            ("VECTOR", "Jz"),
        ],
    )
    vp = res["Vector"]
    ktree = _get_or_build_field_dir_kernel()

    du_list = []
    for u in vecs:
        grp = b.new("GeometryNodeGroup")
        grp.node_tree = ktree
        b._connect_or_set(grp.inputs["Field"], field_closure)
        b._connect_or_set(grp.inputs["Position"], pt)
        b._connect_or_set(grp.inputs["U"], u)
        b._connect_or_set(grp.inputs["Epsilon"], eps)
        b.link(res["HasExact"], grp.inputs["HasExact"])
        b.link(res["Jx"], grp.inputs["Jx"])
        b.link(res["Jy"], grp.inputs["Jy"])
        b.link(res["Jz"], grp.inputs["Jz"])
        du_list.append(grp.outputs["dU"])
    return vp, du_list


def build_rk4_pushforward_step(b: GNBuilder, field_closure, p, vecs: list, h, eps):
    """Synchronized RK4 step for dp/dt = V(p) and du_i/dt = D_{u_i} V(p) for a list of vectors."""

    half_h = b.mul(h, 0.5)
    sixth_h = b.div(h, 6.0)

    # Stage 1
    kp1, ku1 = _eval_field_and_pushforward(b, field_closure, p, vecs, eps)

    # Stage 2
    p2 = b.vadd(p, b.vscale(kp1, half_h))
    u2 = [b.vadd(u, b.vscale(k, half_h)) for u, k in zip(vecs, ku1)]
    kp2, ku2 = _eval_field_and_pushforward(b, field_closure, p2, u2, eps)

    # Stage 3
    p3 = b.vadd(p, b.vscale(kp2, half_h))
    u3 = [b.vadd(u, b.vscale(k, half_h)) for u, k in zip(vecs, ku2)]
    kp3, ku3 = _eval_field_and_pushforward(b, field_closure, p3, u3, eps)

    # Stage 4
    p4 = b.vadd(p, b.vscale(kp3, h))
    u4 = [b.vadd(u, b.vscale(k, h)) for u, k in zip(vecs, ku3)]
    kp4, ku4 = _eval_field_and_pushforward(b, field_closure, p4, u4, eps)

    p_next = b.vadd(
        p,
        b.vscale(
            b.vadd(b.vadd(kp1, b.vscale(kp2, 2.0)), b.vadd(b.vscale(kp3, 2.0), kp4)),
            sixth_h,
        ),
    )
    vecs_next = []
    for u, k1, k2, k3, k4 in zip(vecs, ku1, ku2, ku3, ku4):
        u_next = b.vadd(
            u,
            b.vscale(
                b.vadd(b.vadd(k1, b.vscale(k2, 2.0)), b.vadd(b.vscale(k3, 2.0), k4)),
                sixth_h,
            ),
        )
        vecs_next.append(u_next)
    return p_next, vecs_next


def _get_or_build_surface_christoffel_kernel():
    """Shared reusable GeometryNodeTree kernel for 2D surface induced metric & Christoffel symbols."""
    kname = ".DG_Kernel_SurfChristoffel_v4"
    ng = bpy.data.node_groups.get(kname)
    if ng is not None and len(ng.nodes) > 0:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(kname, "GeometryNodeTree")
        ng.use_fake_user = False

    kb = GNBuilder(ng)
    kb.begin_rebuild(None)
    for out_name, out_type in (
        ("r", "NodeSocketVector"),
        ("r_u", "NodeSocketVector"),
        ("r_v", "NodeSocketVector"),
        ("normal", "NodeSocketVector"),
        ("gu_uu", "NodeSocketFloat"),
        ("gu_uv", "NodeSocketFloat"),
        ("gu_vv", "NodeSocketFloat"),
        ("gv_uu", "NodeSocketFloat"),
        ("gv_uv", "NodeSocketFloat"),
        ("gv_vv", "NodeSocketFloat"),
    ):
        kb.add_output(out_name, out_type)

    kb.add_input("Surface", "NodeSocketClosure")
    kb.add_input("U", "NodeSocketFloat")
    kb.add_input("V", "NodeSocketFloat")
    kb.add_input("Epsilon", "NodeSocketFloat", default=0.015)

    kin = kb.new("NodeGroupInput", "Group Input", (-500, 0))
    kout = kb.new("NodeGroupOutput", "Group Output", (550, 0))
    surface_closure = kin.outputs["Surface"]
    u = kin.outputs["U"]
    v = kin.outputs["V"]
    eps = kin.outputs["Epsilon"]

    res = kb.eval_closure(
        surface_closure,
        [("VECTOR", "UV", kb.comb_xyz(u, v, 0.0))],
        [
            ("VECTOR", "Position"),
            ("BOOLEAN", "HasExact"),
            ("VECTOR", "ru"),
            ("VECTOR", "rv"),
            ("VECTOR", "ruu"),
            ("VECTOR", "ruv"),
            ("VECTOR", "rvv"),
        ],
    )
    r00 = res["Position"]
    has_exact = res["HasExact"]

    # Matched-dispersion 2nd-order float32 stencil for black-box Closures:
    # - 1st partials at +-eps -> truncation factor (1 - eps^2/6), metric G_ab factor (1 - eps^2/3)
    # - Mixed 2nd partial at +-eps/sqrt(2) -> truncation factor (1 - eps^2/6), denom 2*eps^2
    # - Axial 2nd partials at +-sqrt(2)*eps -> truncation factor (1 - eps^2/6), denom 2*eps^2
    # Ratio g^{kl} (r_ij . r_k) cancels O(eps^2) error to O(eps^4) while halving float32 1/eps^2 noise!
    safe_eps = kb.math("MAXIMUM", eps, 1e-4)
    c_uv = kb.mul(safe_eps, 0.7071067811865476)
    c_ax2 = kb.mul(safe_eps, 1.4142135623730951)
    inv_2e = kb.div(1.0, kb.mul(2.0, safe_eps))
    inv_2e2 = kb.div(1.0, kb.mul(2.0, kb.mul(safe_eps, safe_eps)))

    u1_p, u1_m = kb.add(u, safe_eps), kb.sub(u, safe_eps)
    v1_p, v1_m = kb.add(v, safe_eps), kb.sub(v, safe_eps)
    u2_p, u2_m = kb.add(u, c_ax2), kb.sub(u, c_ax2)
    v2_p, v2_m = kb.add(v, c_ax2), kb.sub(v, c_ax2)
    uc_p, uc_m = kb.add(u, c_uv), kb.sub(u, c_uv)
    vc_p, vc_m = kb.add(v, c_uv), kb.sub(v, c_uv)

    r1_p0 = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u1_p, v, 0.0), "Position")
    r1_m0 = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u1_m, v, 0.0), "Position")
    r1_0p = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u, v1_p, 0.0), "Position")
    r1_0m = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u, v1_m, 0.0), "Position")

    rp0 = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u2_p, v, 0.0), "Position")
    rm0 = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u2_m, v, 0.0), "Position")
    r0p = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u, v2_p, 0.0), "Position")
    r0m = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(u, v2_m, 0.0), "Position")
    rpp = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(uc_p, vc_p, 0.0), "Position")
    rpm = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(uc_p, vc_m, 0.0), "Position")
    rmp = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(uc_m, vc_p, 0.0), "Position")
    rmm = kb.eval_closure_vec(surface_closure, "UV", kb.comb_xyz(uc_m, vc_m, 0.0), "Position")

    fd_ru = kb.vscale(kb.vsub(r1_p0, r1_m0), inv_2e)
    fd_rv = kb.vscale(kb.vsub(r1_0p, r1_0m), inv_2e)
    fd_ruu = kb.vscale(kb.vsub(kb.vadd(rp0, rm0), kb.vscale(r00, 2.0)), inv_2e2)
    fd_rvv = kb.vscale(kb.vsub(kb.vadd(r0p, r0m), kb.vscale(r00, 2.0)), inv_2e2)
    fd_ruv = kb.vscale(kb.vsub(kb.vsub(rpp, rpm), kb.vsub(rmp, rmm)), inv_2e2)

    r_u = kb.switch("VECTOR", has_exact, fd_ru, res["ru"])
    r_v = kb.switch("VECTOR", has_exact, fd_rv, res["rv"])
    r_uu = kb.switch("VECTOR", has_exact, fd_ruu, res["ruu"])
    r_uv = kb.switch("VECTOR", has_exact, fd_ruv, res["ruv"])
    r_vv = kb.switch("VECTOR", has_exact, fd_rvv, res["rvv"])

    E = kb.vdot(r_u, r_u)
    F = kb.vdot(r_u, r_v)
    G = kb.vdot(r_v, r_v)
    det = kb.sub(kb.mul(E, G), kb.mul(F, F))
    inv_det = kb.div(1.0, kb.math("MAXIMUM", det, 1e-10))

    g_uu = kb.mul(G, inv_det)
    g_uv = kb.mul(kb.mul(F, -1.0), inv_det)
    g_vv = kb.mul(E, inv_det)

    def christoffel_pair(r_ij):
        d_u = kb.vdot(r_ij, r_u)
        d_v = kb.vdot(r_ij, r_v)
        gam_u = kb.add(kb.mul(g_uu, d_u), kb.mul(g_uv, d_v))
        gam_v = kb.add(kb.mul(g_uv, d_u), kb.mul(g_vv, d_v))
        return gam_u, gam_v

    gu_uu, gv_uu = christoffel_pair(r_uu)
    gu_uv, gv_uv = christoffel_pair(r_uv)
    gu_vv, gv_vv = christoffel_pair(r_vv)
    normal = kb.vnorm(kb.vcross(r_u, r_v))

    for out_name, sock in (
        ("r", r00),
        ("r_u", r_u),
        ("r_v", r_v),
        ("normal", normal),
        ("gu_uu", gu_uu),
        ("gu_uv", gu_uv),
        ("gu_vv", gu_vv),
        ("gv_uu", gv_uu),
        ("gv_uv", gv_uv),
        ("gv_vv", gv_vv),
    ):
        kb.link(sock, kout.inputs[out_name])

    kb.end_rebuild(None)
    return ng


def build_surface_christoffel(b: GNBuilder, surface_closure, u, v, eps):
    """Evaluate r(u,v), r_u, r_v, unit normal n, and all 6 Christoffel symbols
    via the shared ``.DG_Kernel_SurfChristoffel_v4`` subgroup (1 node per call!).
    """

    grp = b.new("GeometryNodeGroup")
    grp.node_tree = _get_or_build_surface_christoffel_kernel()
    b._connect_or_set(grp.inputs["Surface"], surface_closure)
    b._connect_or_set(grp.inputs["U"], u)
    b._connect_or_set(grp.inputs["V"], v)
    b._connect_or_set(grp.inputs["Epsilon"], eps)
    return {
        key: grp.outputs[key]
        for key in ("r", "r_u", "r_v", "normal", "gu_uu", "gu_uv", "gu_vv", "gv_uu", "gv_uv", "gv_vv")
    }


def build_geodesic_accel(b: GNBuilder, ch: dict, du, dv):
    """Compute (ddu, ddv) from Christoffel symbols and velocity (du, dv)."""

    du2 = b.mul(du, du)
    duv = b.mul(2.0, b.mul(du, dv))
    dv2 = b.mul(dv, dv)

    ddu = b.mul(
        b.add(b.add(b.mul(ch["gu_uu"], du2), b.mul(ch["gu_uv"], duv)), b.mul(ch["gu_vv"], dv2)),
        -1.0,
    )
    ddv = b.mul(
        b.add(b.add(b.mul(ch["gv_uu"], du2), b.mul(ch["gv_uv"], duv)), b.mul(ch["gv_vv"], dv2)),
        -1.0,
    )
    return ddu, ddv


def build_parallel_transport_deriv(b: GNBuilder, ch: dict, du, dv, wu, wv):
    """Compute (dwu/dt, dwv/dt) = -Gamma^k_{ij} dx^i/dt w^j."""

    # k = u
    t_uu = b.mul(ch["gu_uu"], b.mul(du, wu))
    t_uv = b.mul(ch["gu_uv"], b.add(b.mul(du, wv), b.mul(dv, wu)))
    t_vv = b.mul(ch["gu_vv"], b.mul(dv, wv))
    dwu = b.mul(b.add(b.add(t_uu, t_uv), t_vv), -1.0)

    # k = v
    s_uu = b.mul(ch["gv_uu"], b.mul(du, wu))
    s_uv = b.mul(ch["gv_uv"], b.add(b.mul(du, wv), b.mul(dv, wu)))
    s_vv = b.mul(ch["gv_vv"], b.mul(dv, wv))
    dwv = b.mul(b.add(b.add(s_uu, s_uv), s_vv), -1.0)
    return dwu, dwv


# ---------------------------------------------------------------------------
# Base class for DG CustomGroup nodes (manages private node_tree lifecycle)
# ---------------------------------------------------------------------------


class DGCustomGroupBase(bpy.types.GeometryNodeCustomGroup):
    """Base class for Differential Geometry GeometryNodeCustomGroup nodes."""

    tree_type = "GeometryNodeTree"
    bl_icon = "NODETREE"

    @classmethod
    def poll(cls, context):
        return True

    def _ensure_tree(self, prefix: str):
        ng = getattr(self, "node_tree", None)
        if ng is None:
            ng = bpy.data.node_groups.new(f".{prefix}_{self.name or 'Node'}", "GeometryNodeTree")
            ng.use_fake_user = False
        return ng

    def copy(self, node):
        try:
            if getattr(node, "node_tree", None) is not None:
                ng_copy = node.node_tree.copy()
                ng_copy.use_fake_user = False
                self.node_tree = ng_copy
        except Exception:
            pass
        return None

    def free(self):
        try:
            ng = getattr(self, "node_tree", None)
            if ng is not None and ng.users <= 1:
                bpy.data.node_groups.remove(ng)
        except Exception:
            pass
        return None
