# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Module 4: Intrinsic Metric g_{mu,nu}, Custom Christoffel / Torsion Connections,
2D/3D/4D General Relativity Spacetime Geodesics, Parallel Transport, and
Metric Indicatrix / Local Light Cones.
"""

from __future__ import annotations

import ast
import math

import bpy

from .dg_common import (
    DGCustomGroupBase,
    GNBuilder,
    _ast_num,
    _bin,
    _is_const,
    build_arrow_mesh,
    collect_formula_variables,
    diff_ast,
    emit_ast_scalar,
    get_dg_default_material,
    get_or_create_emission_transparent_material,
    get_or_create_material,
    parse_formula_to_ast,
    simplify_ast,
    substitute_ast,
)
from .dg_vector_field import _geometry_has_data
from .latex_parser import LatexError


# ---------------------------------------------------------------------------
# Dimension & coordinate alias helpers
# ---------------------------------------------------------------------------

DIMENSION_ITEMS = [
    ("2D", "2D (x¹, x²)", "二维内禀流形（如球面地图 (θ, φ)、庞加莱双曲圆盘 (x, y)）"),
    ("3D", "3D (x¹, x², x³)", "三维内禀空间流形"),
    ("4D", "4D Spacetime (t, x¹, x², x³)", "四维伪黎曼/广义相对论洛伦兹时空"),
]

_ACTIVE_INDICES = {
    "2D": (1, 2),
    "3D": (1, 2, 3),
    "4D": (0, 1, 2, 3),
}

_CONN_CLOSURE_INPUT_SPEC = (
    ("FLOAT", "x0"),
    ("VECTOR", "x123"),
    ("FLOAT", "u0"),
    ("VECTOR", "u123"),
    ("FLOAT", "w0"),
    ("VECTOR", "w123"),
)

_CONN_CLOSURE_OUTPUT_SPEC = (
    ("FLOAT", "G0"),
    ("VECTOR", "G123"),
    ("BOOLEAN", "HasMetric"),
    ("INT", "Dim"),
    ("FLOAT", "g00"),
    ("VECTOR", "g0i"),
    ("VECTOR", "g_diag"),
    ("VECTOR", "g_off"),
)


def _dim_int(dimension: str) -> int:
    return 4 if dimension == "4D" else (3 if dimension == "3D" else 2)


def _collect_ast_names(trees: list[ast.AST]) -> set[str]:
    names: set[str] = set()
    for t in trees:
        for n in ast.walk(t):
            if isinstance(n, ast.Name):
                names.add(n.id)
    return names


def _build_coord_alias_map(dimension: str, trees: list[ast.AST]) -> dict[str, ast.AST]:
    """Map user coordinate names (x,y,z,t,u,v,r,theta,phi,x0..x3) to canonical c0..c3."""

    def _nm(cid: str) -> ast.Name:
        return ast.Name(id=cid, ctx=ast.Load())

    used = _collect_ast_names(trees)
    if dimension == "2D":
        amap = {
            "x": _nm("c1"),
            "y": _nm("c2"),
            "u": _nm("c1"),
            "v": _nm("c2"),
            "x1": _nm("c1"),
            "x2": _nm("c2"),
        }
        if "r" in used or "rho" in used:
            amap["r"] = _nm("c1")
            amap["rho"] = _nm("c1")
            amap["theta"] = _nm("c2")
            amap["phi"] = _nm("c2")
        else:
            amap["theta"] = _nm("c1")
            amap["phi"] = _nm("c2")
        return amap

    if dimension == "3D":
        amap = {
            "x": _nm("c1"),
            "y": _nm("c2"),
            "z": _nm("c3"),
            "u": _nm("c1"),
            "v": _nm("c2"),
            "w": _nm("c3"),
            "x1": _nm("c1"),
            "x2": _nm("c2"),
            "x3": _nm("c3"),
        }
        if "rho" in used:
            amap["rho"] = _nm("c1")
            amap["phi"] = _nm("c2")
        else:
            amap["r"] = _nm("c1")
            amap["theta"] = _nm("c2")
            amap["phi"] = _nm("c3")
        return amap

    # 4D Spacetime: c0 = t, c1 = x/r, c2 = y/theta, c3 = z/phi
    return {
        "t": _nm("c0"),
        "x0": _nm("c0"),
        "x": _nm("c1"),
        "x1": _nm("c1"),
        "r": _nm("c1"),
        "rho": _nm("c1"),
        "y": _nm("c2"),
        "x2": _nm("c2"),
        "theta": _nm("c2"),
        "z": _nm("c3"),
        "x3": _nm("c3"),
        "phi": _nm("c3"),
    }


# ---------------------------------------------------------------------------
# Symbolic block-aware metric matrix inversion & Levi-Civita compiler
# ---------------------------------------------------------------------------


def _ast_neg(node: ast.AST) -> ast.AST:
    return simplify_ast(ast.UnaryOp(op=ast.USub(), operand=node))


def _ast_add(a: ast.AST, b: ast.AST) -> ast.AST:
    return _bin(a, ast.Add(), b)


def _ast_sub(a: ast.AST, b: ast.AST) -> ast.AST:
    return _bin(a, ast.Sub(), b)


def _ast_mul(a: ast.AST, b: ast.AST) -> ast.AST:
    return _bin(a, ast.Mult(), b)


def _ast_div(a: ast.AST, b: ast.AST) -> ast.AST:
    return _bin(a, ast.Div(), b)


def _det2_ast(m: list[list[ast.AST]]) -> ast.AST:
    return _ast_sub(_ast_mul(m[0][0], m[1][1]), _ast_mul(m[0][1], m[1][0]))


def _det3_ast(m: list[list[ast.AST]]) -> ast.AST:
    c0 = _ast_sub(_ast_mul(m[1][1], m[2][2]), _ast_mul(m[1][2], m[2][1]))
    c1 = _ast_sub(_ast_mul(m[1][2], m[2][0]), _ast_mul(m[1][0], m[2][2]))
    c2 = _ast_sub(_ast_mul(m[1][0], m[2][1]), _ast_mul(m[1][1], m[2][0]))
    return _ast_add(_ast_add(_ast_mul(m[0][0], c0), _ast_mul(m[0][1], c1)), _ast_mul(m[0][2], c2))


def _invert_dense_block_ast(A: list[list[ast.AST]]) -> list[list[ast.AST]]:
    """Symbolic inverse of a 1x1, 2x2, 3x3, or 4x4 dense AST submatrix."""

    m = len(A)
    if m == 1:
        return [[_ast_div(_ast_num(1.0), A[0][0])]]

    if m == 2:
        det = _det2_ast(A)
        return [
            [_ast_div(A[1][1], det), _ast_div(_ast_neg(A[0][1]), det)],
            [_ast_div(_ast_neg(A[1][0]), det), _ast_div(A[0][0], det)],
        ]

    if m == 3:
        cof: list[list[ast.AST]] = [[_ast_num(0.0)] * 3 for _ in range(3)]
        for i in range(3):
            for j in range(3):
                minor = [[A[r][c] for c in range(3) if c != j] for r in range(3) if r != i]
                d = _det2_ast(minor)
                cof[i][j] = _ast_neg(d) if ((i + j) % 2 == 1) else d
        det = _ast_add(
            _ast_add(_ast_mul(A[0][0], cof[0][0]), _ast_mul(A[0][1], cof[0][1])),
            _ast_mul(A[0][2], cof[0][2]),
        )
        return [[_ast_div(cof[j][i], det) for j in range(3)] for i in range(3)]

    if m == 4:
        cof4: list[list[ast.AST]] = [[_ast_num(0.0)] * 4 for _ in range(4)]
        for i in range(4):
            for j in range(4):
                minor = [[A[r][c] for c in range(4) if c != j] for r in range(4) if r != i]
                d = _det3_ast(minor)
                cof4[i][j] = _ast_neg(d) if ((i + j) % 2 == 1) else d
        det = _ast_num(0.0)
        for j in range(4):
            det = _ast_add(det, _ast_mul(A[0][j], cof4[0][j]))
        return [[_ast_div(cof4[j][i], det) for j in range(4)] for i in range(4)]

    raise ValueError(f"Unsupported metric block dimension: {m}")


def invert_metric_ast(G: list[list[ast.AST]]) -> list[list[ast.AST]]:
    """Invert symmetric N x N metric AST matrix by connected-component block decomposition.

    Diagonal metrics invert in O(N) as 1/g_ii; block-sparse metrics (like Kerr or
    Eddington-Finkelstein) decouple isolated coordinates before cofactor inversion,
    avoiding unnecessary determinant factor cancellations in float32.
    """

    n = len(G)
    inv: list[list[ast.AST]] = [[_ast_num(0.0)] * n for _ in range(n)]
    visited = [False] * n

    for start in range(n):
        if visited[start]:
            continue
        comp: list[int] = []
        queue = [start]
        visited[start] = True
        while queue:
            cur = queue.pop(0)
            comp.append(cur)
            for nb in range(n):
                if not visited[nb] and (not _is_const(G[cur][nb], 0.0) or not _is_const(G[nb][cur], 0.0)):
                    visited[nb] = True
                    queue.append(nb)
        comp.sort()
        sub = [[G[r][c] for c in comp] for r in comp]
        sub_inv = _invert_dense_block_ast(sub)
        for p, r in enumerate(comp):
            for q, c in enumerate(comp):
                inv[r][c] = sub_inv[p][q]

    return inv


def compile_levi_civita_ast(
    G: list[list[ast.AST]],
    coord_vars: list[str],
) -> dict[tuple[int, int, int], ast.AST]:
    """Symbolically compute non-zero Levi-Civita Christoffel symbols:
    Gamma^lam_{mu,nu} = 1/2 * g^{lam,rho} * (d_mu g_{nu,rho} + d_nu g_{mu,rho} - d_rho g_{mu,nu})
    returned as a dict keyed by local index triples (lam, mu, nu) in 0..N-1.
    """

    n = len(G)
    G_inv = invert_metric_ast(G)

    # Partial derivatives dG[s][a][b] = d(G[a][b]) / d(coord_vars[s])
    dG: list[list[list[ast.AST]]] = [
        [[_ast_num(0.0)] * n for _ in range(n)] for _ in range(n)
    ]
    for s, cvar in enumerate(coord_vars):
        for a in range(n):
            for b in range(a, n):
                deriv = simplify_ast(diff_ast(G[a][b], cvar))
                dG[s][a][b] = deriv
                dG[s][b][a] = deriv

    half = _ast_num(0.5)
    gammas: dict[tuple[int, int, int], ast.AST] = {}
    for lam in range(n):
        for mu in range(n):
            for nu in range(mu, n):
                acc = _ast_num(0.0)
                for rho in range(n):
                    g_up = G_inv[lam][rho]
                    if _is_const(g_up, 0.0):
                        continue
                    bracket = _ast_sub(_ast_add(dG[mu][nu][rho], dG[nu][mu][rho]), dG[rho][mu][nu])
                    if _is_const(bracket, 0.0):
                        continue
                    acc = _ast_add(acc, _ast_mul(g_up, bracket))
                val = _ast_mul(half, acc)
                if not _is_const(val, 0.0):
                    gammas[(lam, mu, nu)] = val
                    if mu != nu:
                        gammas[(lam, nu, mu)] = val
    return gammas


def _emit_connection_closure(
    b: GNBuilder,
    dimension: str,
    env: dict[str, bpy.types.NodeSocket],
    memo: dict[str, bpy.types.NodeSocket],
    gamma_global: dict[tuple[int, int, int], ast.AST],
    has_metric: bool,
    metric_global: dict[tuple[int, int], ast.AST] | None = None,
):
    """Build the standardized Connection Closure inside *b* and return Closure socket.

    *gamma_global* uses global slot indices in {0, 1, 2, 3} (where 0 = t, 1..3 = spatial).
    *metric_global* maps symmetric pairs (min(a,b), max(a,b)) in {0..3} -> AST.
    """

    ci = b.new("NodeClosureInput", "Conn Closure In", (-360, 0))
    co = b.new("NodeClosureOutput", "Conn Closure Out", (460, 0))
    ci.pair_with_output(co)
    for stype, sname in _CONN_CLOSURE_INPUT_SPEC:
        co.input_items.new(stype, sname)
    for stype, sname in _CONN_CLOSURE_OUTPUT_SPEC:
        co.output_items.new(stype, sname)

    x1, x2, x3 = b.sep_xyz(ci.outputs["x123"])
    u1, u2, u3 = b.sep_xyz(ci.outputs["u123"])
    w1, w2, w3 = b.sep_xyz(ci.outputs["w123"])

    local_env = dict(env)
    local_env["c0"] = ci.outputs["x0"]
    local_env["c1"] = x1
    local_env["c2"] = x2
    local_env["c3"] = x3

    u_comp = {0: ci.outputs["u0"], 1: u1, 2: u2, 3: u3}
    w_comp = {0: ci.outputs["w0"], 1: w1, 2: w2, 3: w3}

    active = _ACTIVE_INDICES[dimension]

    # Emit bilinear connection action G^lam(u, w) = sum_{mu,nu} Gamma^lam_{mu,nu}(x) u^mu w^nu
    g_act: dict[int, object] = {0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0}
    for lam in active:
        terms = []
        for idx_m, mu in enumerate(active):
            # Diagonal mu == nu
            ast_diag = gamma_global.get((lam, mu, mu))
            if ast_diag is not None and not _is_const(ast_diag, 0.0):
                gsock = emit_ast_scalar(b, ast_diag, local_env, memo)
                terms.append(b.mul(gsock, b.mul(u_comp[mu], w_comp[mu])))

            # Off-diagonal pairs mu < nu
            for nu in active[idx_m + 1 :]:
                ast_mn = gamma_global.get((lam, mu, nu))
                ast_nm = gamma_global.get((lam, nu, mu))
                mn_nz = ast_mn is not None and not _is_const(ast_mn, 0.0)
                nm_nz = ast_nm is not None and not _is_const(ast_nm, 0.0)
                if not mn_nz and not nm_nz:
                    continue
                if mn_nz and nm_nz and ast.dump(ast_mn) == ast.dump(ast_nm):
                    # Symmetric fast-path: Gamma * (u^mu w^nu + u^nu w^mu)
                    gsock = emit_ast_scalar(b, ast_mn, local_env, memo)
                    sym_uw = b.add(b.mul(u_comp[mu], w_comp[nu]), b.mul(u_comp[nu], w_comp[mu]))
                    terms.append(b.mul(gsock, sym_uw))
                else:
                    if mn_nz:
                        gsock_mn = emit_ast_scalar(b, ast_mn, local_env, memo)
                        terms.append(b.mul(gsock_mn, b.mul(u_comp[mu], w_comp[nu])))
                    if nm_nz:
                        gsock_nm = emit_ast_scalar(b, ast_nm, local_env, memo)
                        terms.append(b.mul(gsock_nm, b.mul(u_comp[nu], w_comp[mu])))

        if terms:
            acc_s = terms[0]
            for t_sock in terms[1:]:
                acc_s = b.add(acc_s, t_sock)
            g_act[lam] = acc_s

    b._connect_or_set(co.inputs["G0"], g_act[0])
    b.link(b.comb_xyz(g_act[1], g_act[2], g_act[3]), co.inputs["G123"])
    co.inputs["HasMetric"].default_value = bool(has_metric)
    co.inputs["Dim"].default_value = _dim_int(dimension)

    def _m_sock(i: int, j: int):
        if not has_metric or metric_global is None:
            return 0.0
        key = (min(i, j), max(i, j))
        mast = metric_global.get(key)
        if mast is None or _is_const(mast, 0.0):
            return 0.0
        return emit_ast_scalar(b, mast, local_env, memo)

    b._connect_or_set(co.inputs["g00"], _m_sock(0, 0))
    b.link(b.comb_xyz(_m_sock(0, 1), _m_sock(0, 2), _m_sock(0, 3)), co.inputs["g0i"])
    b.link(b.comb_xyz(_m_sock(1, 1), _m_sock(2, 2), _m_sock(3, 3)), co.inputs["g_diag"])
    b.link(b.comb_xyz(_m_sock(1, 2), _m_sock(1, 3), _m_sock(2, 3)), co.inputs["g_off"])
    return co.outputs["Closure"]


# ---------------------------------------------------------------------------
# Node 1: DG Intrinsic Metric (2D / 3D / 4D Spacetime)
# ---------------------------------------------------------------------------

METRIC_PRESET_ITEMS = [
    ("CUSTOM", "Custom", "自定义内禀度规分量表达式（支持普通表达式与 LaTeX）"),
    ("SPHERE_2D", "2D Sphere S² (θ, φ)", "二维单位球面度规 ds² = dθ² + sin²θ dφ²"),
    ("POINCARE_DISK_2D", "2D Poincaré Disk H² (x, y)", "庞加莱双曲圆盘度规 ds² = 4(dx²+dy²)/(1-x²-y²)²"),
    ("POINCARE_HALF_2D", "2D Poincaré Half-Plane H² (x, y)", "庞加莱双曲上半平面度规 ds² = (dx²+dy²)/y²"),
    ("MINKOWSKI_4D", "4D Minkowski (t, x, y, z)", "四维闵可夫斯基平直时空 ds² = -dt² + dx² + dy² + dz²"),
    ("SCHWARZSCHILD_4D", "4D Schwarzschild (t, r, θ, φ)", "四维史瓦西黑洞时空（自动暴露史瓦西半径参数 rs）"),
    (
        "EDDINGTON_FINKELSTEIN_4D",
        "4D Eddington-Finkelstein (t, r, θ, φ)",
        "四维爱丁顿-芬克尔斯坦黑洞度规（无视界坐标奇点，光锥在 r=rs 平滑向内倾倒）",
    ),
]


def _on_metric_prop_update(self, context):
    if getattr(self, "_updating_props", False):
        return None
    self.rebuild()
    return None


def _on_metric_preset_update(self, context):
    if getattr(self, "_updating_props", False):
        return None
    if self.preset != "CUSTOM":
        self._apply_preset_formulas(self.preset)
    self.rebuild()
    return None


class NODEBOOSTER_NG_GN_DGIntrinsicMetric(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGIntrinsicMetric"
    bl_label = "DG Intrinsic Metric"
    bl_description = (
        "定义 2D / 3D / 4D 时空内禀度规张量 g_μν（支持对角快捷模式、完整对称模式与广义相对论黑洞/双曲几何预设）。\n"
        "自动执行 Python AST 符号矩阵求逆与符号偏导，精确编译生成解析 Levi-Civita 克氏符 Connection (Closure)。"
    )
    bl_width_default = 300
    bl_width_min = 210

    _updating_props = False

    preset: bpy.props.EnumProperty(
        name="Preset",
        description="一键填入内置经典黎曼/双曲/广义相对论时空度规公式（填入后仍可自由编辑）",
        items=METRIC_PRESET_ITEMS,
        default="SPHERE_2D",
        update=_on_metric_preset_update,
    )
    dimension: bpy.props.EnumProperty(
        name="Dimension",
        description="流形或时空维度",
        items=DIMENSION_ITEMS,
        default="2D",
        update=_on_metric_prop_update,
    )
    entry_mode: bpy.props.EnumProperty(
        name="Entry Mode",
        description="度规矩阵录入方式",
        items=[
            ("DIAGONAL", "Diagonal", "对角快捷模式（未显示的非对角交叉项恒为 0）"),
            ("SYMMETRIC_FULL", "Symmetric Full", "完整对称矩阵模式（支持 g03 等旋转黑洞/参考系拖曳交叉项）"),
        ],
        default="DIAGONAL",
        update=_on_metric_prop_update,
    )

    g00: bpy.props.StringProperty(name="g00", default="-1", update=_on_metric_prop_update)
    g11: bpy.props.StringProperty(name="g11", default="1", update=_on_metric_prop_update)
    g22: bpy.props.StringProperty(name="g22", default="sin(theta)**2", update=_on_metric_prop_update)
    g33: bpy.props.StringProperty(name="g33", default="1", update=_on_metric_prop_update)

    g01: bpy.props.StringProperty(name="g01", default="0", update=_on_metric_prop_update)
    g02: bpy.props.StringProperty(name="g02", default="0", update=_on_metric_prop_update)
    g03: bpy.props.StringProperty(name="g03", default="0", update=_on_metric_prop_update)
    g12: bpy.props.StringProperty(name="g12", default="0", update=_on_metric_prop_update)
    g13: bpy.props.StringProperty(name="g13", default="0", update=_on_metric_prop_update)
    g23: bpy.props.StringProperty(name="g23", default="0", update=_on_metric_prop_update)

    error_message: bpy.props.StringProperty(default="", options={"HIDDEN"})
    using_bundle: bpy.props.BoolProperty(default=False, options={"HIDDEN"})

    def init(self, context):
        self.width = 300
        self._apply_preset_formulas(self.preset)
        self.rebuild()
        return None

    def draw_label(self):
        return self.label or "DG Intrinsic Metric"

    def _apply_preset_formulas(self, preset_id: str):
        cls = type(self)
        cls._updating_props = True
        try:
            # Reset off-diagonals
            for off_p in ("g01", "g02", "g03", "g12", "g13", "g23"):
                setattr(self, off_p, "0")

            if preset_id == "SPHERE_2D":
                self.dimension = "2D"
                self.entry_mode = "DIAGONAL"
                self.g11 = "1"
                self.g22 = "sin(theta)**2"
            elif preset_id == "POINCARE_DISK_2D":
                self.dimension = "2D"
                self.entry_mode = "DIAGONAL"
                self.g11 = "4 / (1 - x**2 - y**2)**2"
                self.g22 = "4 / (1 - x**2 - y**2)**2"
            elif preset_id == "POINCARE_HALF_2D":
                self.dimension = "2D"
                self.entry_mode = "DIAGONAL"
                self.g11 = "1 / y**2"
                self.g22 = "1 / y**2"
            elif preset_id == "MINKOWSKI_4D":
                self.dimension = "4D"
                self.entry_mode = "DIAGONAL"
                self.g00 = "-1"
                self.g11 = "1"
                self.g22 = "1"
                self.g33 = "1"
            elif preset_id == "SCHWARZSCHILD_4D":
                self.dimension = "4D"
                self.entry_mode = "DIAGONAL"
                self.g00 = "-(1 - rs/r)"
                self.g11 = "1 / (1 - rs/r)"
                self.g22 = "r**2"
                self.g33 = "(r**2) * (sin(theta)**2)"
            elif preset_id == "EDDINGTON_FINKELSTEIN_4D":
                self.dimension = "4D"
                self.entry_mode = "SYMMETRIC_FULL"
                self.g00 = "-(1 - rs/r)"
                self.g01 = "rs/r"
                self.g11 = "1 + rs/r"
                self.g22 = "r**2"
                self.g33 = "(r**2) * (sin(theta)**2)"
        finally:
            cls._updating_props = False

    def _active_component_props(self) -> list[tuple[int, int, str]]:
        idxs = _ACTIVE_INDICES[self.dimension]
        props: list[tuple[int, int, str]] = []
        for a in idxs:
            props.append((a, a, f"g{a}{a}"))
        if self.entry_mode == "SYMMETRIC_FULL":
            for ia, a in enumerate(idxs):
                for b in idxs[ia + 1 :]:
                    props.append((a, b, f"g{a}{b}"))
        return props

    def rebuild(self):
        ng = self._ensure_tree("DGIntrinsicMetric")
        b = GNBuilder(ng)

        active = _ACTIVE_INDICES[self.dimension]
        n = len(active)
        comp_props = self._active_component_props()

        try:
            raw_asts: dict[tuple[int, int], ast.AST] = {}
            all_trees: list[ast.AST] = []
            for a, b_idx, pname in comp_props:
                tree = parse_formula_to_ast(getattr(self, pname, "0"))
                raw_asts[(a, b_idx)] = tree
                all_trees.append(tree)

            alias_map = _build_coord_alias_map(self.dimension, all_trees)
            builtins = set(alias_map.keys()) | {"c0", "c1", "c2", "c3"}
            free_vars: list[str] = []
            for tree in all_trees:
                for var in collect_formula_variables(tree, builtins):
                    if var not in free_vars:
                        free_vars.append(var)

            # Build N x N local AST matrix G and global metric dict
            G_local: list[list[ast.AST]] = [[_ast_num(0.0)] * n for _ in range(n)]
            metric_global: dict[tuple[int, int], ast.AST] = {}
            for ia, ga in enumerate(active):
                for ib, gb in enumerate(active):
                    if ia > ib:
                        continue
                    raw_t = raw_asts.get((ga, gb))
                    if raw_t is None:
                        canon = _ast_num(0.0)
                    else:
                        canon = simplify_ast(substitute_ast(raw_t.body, alias_map))
                    G_local[ia][ib] = canon
                    G_local[ib][ia] = canon
                    metric_global[(ga, gb)] = canon

            coord_vars = [f"c{ga}" for ga in active]
            gam_local = compile_levi_civita_ast(G_local, coord_vars)
            gamma_global: dict[tuple[int, int, int], ast.AST] = {
                (active[lam], active[mu], active[nu]): expr_ast
                for (lam, mu, nu), expr_ast in gam_local.items()
            }
            self.error_message = ""
        except (LatexError, SyntaxError, ValueError, ZeroDivisionError) as exc:
            self.error_message = str(exc)
            return None

        param_in = self.inputs.get("parameter") if getattr(self, "node_tree", None) is not None else None
        use_bundle = param_in is not None and bool(param_in.links)
        self.using_bundle = use_bundle

        b.begin_rebuild(self)
        b.add_output("Connection", "NodeSocketClosure", "内禀联络与度规 Closure（可连入内禀测地线、平行移动与光锥场节点）")
        b.add_input("parameter", "NodeSocketBundle", description="可选：接入 Parameter 节点的 Bundle 覆盖同名自由参数")
        for var in free_vars:
            b.add_input(var, "NodeSocketFloat", default=1.0)

        in_nod = b.new("NodeGroupInput", "Group Input", (-640, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (680, 0))

        unpack = None
        if free_vars and use_bundle:
            unpack = b.new("NodeSeparateBundle", "Unpack Params", (-480, -240))
            for var in free_vars:
                unpack.bundle_items.new("FLOAT", var)
            b.link(in_nod.outputs["parameter"], unpack.inputs["Bundle"])

        env: dict[str, bpy.types.NodeSocket] = {}
        for var in free_vars:
            if unpack is not None and var in unpack.outputs:
                env[var] = unpack.outputs[var]
            else:
                env[var] = in_nod.outputs[var]

        memo: dict[str, bpy.types.NodeSocket] = {}
        try:
            conn_sock = _emit_connection_closure(
                b,
                self.dimension,
                env,
                memo,
                gamma_global,
                has_metric=True,
                metric_global=metric_global,
            )
            b.link(conn_sock, out_nod.inputs["Connection"])
        except Exception as exc:
            self.error_message = str(exc)
            b.end_rebuild(self)
            return None

        b.end_rebuild(self)
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        col.prop(self, "preset", text="Preset")
        row = col.row(align=True)
        row.prop(self, "dimension", text="")
        row.prop(self, "entry_mode", text="")
        col.separator(factor=0.35)

        for _a, _b, pname in self._active_component_props():
            r = col.row(align=True)
            lbl = r.row(align=True)
            lbl.ui_units_x = 2.4
            lbl.label(text=f"{pname} =")
            fld = r.row(align=True)
            fld.alert = bool(self.error_message)
            fld.prop(self, pname, text="")

        if self.error_message:
            err = col.row()
            err.alert = True
            err.label(text=self.error_message[:68], icon="ERROR")
        return None


# ---------------------------------------------------------------------------
# Node 2: DG Custom Christoffel (Sparse Dynamic Entries + Torsion Toggle)
# ---------------------------------------------------------------------------

_IDX_ITEMS_2D = (
    ("1", "1 (x¹/θ)", "第 1 内禀坐标 (x / u / θ)", "NONE", 1),
    ("2", "2 (x²/φ)", "第 2 内禀坐标 (y / v / φ)", "NONE", 2),
)
_IDX_ITEMS_3D = (
    ("1", "1 (x¹/r)", "第 1 内禀坐标 (x / r)", "NONE", 1),
    ("2", "2 (x²/θ)", "第 2 内禀坐标 (y / θ)", "NONE", 2),
    ("3", "3 (x³/φ)", "第 3 内禀坐标 (z / φ)", "NONE", 3),
)
_IDX_ITEMS_4D = (
    ("0", "0 (t/x⁰)", "第 0 时间坐标 t", "NONE", 0),
    ("1", "1 (x¹/r)", "第 1 空间坐标 (x / r)", "NONE", 1),
    ("2", "2 (x²/θ)", "第 2 空间坐标 (y / θ)", "NONE", 2),
    ("3", "3 (x³/φ)", "第 3 空间坐标 (z / φ)", "NONE", 3),
)


def _christoffel_idx_items(self, context):
    dm = getattr(self, "dim_mode", "4D")
    if dm == "2D":
        return _IDX_ITEMS_2D
    if dm == "3D":
        return _IDX_ITEMS_3D
    return _IDX_ITEMS_4D


def _on_christoffel_item_update(self, context):
    tree = getattr(self, "id_data", None)
    if tree is not None and hasattr(tree, "nodes"):
        for n in tree.nodes:
            if getattr(n, "bl_idname", "") == "GeometryNodeDGCustomChristoffel":
                if not getattr(n, "_updating_items", False):
                    n.rebuild()
        return None
    for ng in bpy.data.node_groups:
        for n in ng.nodes:
            if getattr(n, "bl_idname", "") == "GeometryNodeDGCustomChristoffel":
                if not getattr(n, "_updating_items", False):
                    n.rebuild()
    return None


class DGChristoffelItem(bpy.types.PropertyGroup):
    dim_mode: bpy.props.StringProperty(default="4D", options={"HIDDEN"})
    upper_idx: bpy.props.EnumProperty(
        name="λ",
        description="克氏符上指标 λ",
        items=_christoffel_idx_items,
        update=_on_christoffel_item_update,
    )
    lower_mu: bpy.props.EnumProperty(
        name="μ",
        description="克氏符第 1 下指标 μ（与切速度 u^μ 缩并）",
        items=_christoffel_idx_items,
        update=_on_christoffel_item_update,
    )
    lower_nu: bpy.props.EnumProperty(
        name="ν",
        description="克氏符第 2 下指标 ν（与被平移矢量 W^ν 缩并）",
        items=_christoffel_idx_items,
        update=_on_christoffel_item_update,
    )
    expr: bpy.props.StringProperty(
        name="Formula",
        description="Γ^λ_μν 的解析公式（支持普通表达式与 LaTeX）",
        default="0",
        update=_on_christoffel_item_update,
    )


def _find_custom_christoffel_node(context, node_name: str):
    try:
        tree = context.space_data.edit_tree
    except Exception:
        tree = None
    if tree is not None:
        n = tree.nodes.get(node_name)
        if n is not None and n.bl_idname == "GeometryNodeDGCustomChristoffel":
            return n
    for ng in bpy.data.node_groups:
        n = ng.nodes.get(node_name)
        if n is not None and n.bl_idname == "GeometryNodeDGCustomChristoffel":
            return n
    return None


class DG_OT_ChristoffelItemAdd(bpy.types.Operator):
    bl_idname = "dg.christoffel_item_add"
    bl_label = "Add Christoffel Entry"
    bl_description = "添加一条非零克氏符分量 Γ^λ_μν（未列出的分量默认恒为 0）"
    bl_options = {"REGISTER", "UNDO"}

    node_name: bpy.props.StringProperty()

    def execute(self, context):
        node = _find_custom_christoffel_node(context, self.node_name)
        if node is None:
            return {"CANCELLED"}
        node.add_entry()
        return {"FINISHED"}


class DG_OT_ChristoffelItemRemove(bpy.types.Operator):
    bl_idname = "dg.christoffel_item_remove"
    bl_label = "Remove Christoffel Entry"
    bl_description = "删除一条非零克氏符分量"
    bl_options = {"REGISTER", "UNDO"}

    node_name: bpy.props.StringProperty()
    index: bpy.props.IntProperty(default=-1)

    def execute(self, context):
        node = _find_custom_christoffel_node(context, self.node_name)
        if node is None:
            return {"CANCELLED"}
        node.remove_entry(self.index)
        return {"FINISHED"}


def _on_custom_christoffel_dim_update(self, context):
    if getattr(self, "_updating_items", False):
        return None
    self._sync_item_dim_modes()
    self.rebuild()
    return None


class NODEBOOSTER_NG_GN_DGCustomChristoffel(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGCustomChristoffel"
    bl_label = "DG Custom Christoffel"
    bl_description = (
        "稀疏录入非零手推克氏符 Γ^λ_μν（未列出分量自动为 0），输出与 DG Intrinsic Metric 完全兼容的 Connection (Closure)。\n"
        "• 默认开启无挠对称 Γ^λ_μν = Γ^λ_νμ；关闭后可用于演示有挠仿射联络（Torsion）。"
    )
    bl_width_default = 320
    bl_width_min = 220

    _updating_items = False

    dimension: bpy.props.EnumProperty(
        name="Dimension",
        description="流形或时空维度",
        items=DIMENSION_ITEMS,
        default="2D",
        update=_on_custom_christoffel_dim_update,
    )
    torsion_free: bpy.props.BoolProperty(
        name="Torsion-Free Symmetric",
        description="无挠对称联络（自动令未单独指定的 Γ^λ_νμ = Γ^λ_μν）；关闭后允许非对称有挠联络",
        default=True,
        update=lambda self, ctx: self.rebuild(),
    )
    items: bpy.props.CollectionProperty(type=DGChristoffelItem)
    error_message: bpy.props.StringProperty(default="", options={"HIDDEN"})
    using_bundle: bpy.props.BoolProperty(default=False, options={"HIDDEN"})

    def init(self, context):
        self.width = 320
        # Pre-populate 2D Sphere S² non-zero Christoffel symbols as a ready-to-use example
        self.add_entry("1", "2", "2", "-sin(theta)*cos(theta)", rebuild_now=False)
        self.add_entry("2", "1", "2", "cos(theta)/sin(theta)", rebuild_now=False)
        self.rebuild()
        return None

    def draw_label(self):
        return self.label or "DG Custom Christoffel"

    def _sync_item_dim_modes(self):
        cls = type(self)
        cls._updating_items = True
        try:
            valid = {str(i) for i in _ACTIVE_INDICES[self.dimension]}
            fallback = "0" if self.dimension == "4D" else "1"
            for it in self.items:
                # Expand to 4D temporarily before clamping so every identifier is valid
                it.dim_mode = "4D"
                if it.upper_idx not in valid:
                    it.upper_idx = fallback
                if it.lower_mu not in valid:
                    it.lower_mu = fallback
                if it.lower_nu not in valid:
                    it.lower_nu = fallback
                it.dim_mode = self.dimension
        finally:
            cls._updating_items = False

    def clear_entries(self, rebuild_now: bool = True):
        cls = type(self)
        cls._updating_items = True
        try:
            self.items.clear()
        finally:
            cls._updating_items = False
        if rebuild_now:
            self.rebuild()

    def add_entry(
        self,
        upper: str | int | None = None,
        mu: str | int | None = None,
        nu: str | int | None = None,
        expr: str = "0",
        rebuild_now: bool = True,
    ):
        cls = type(self)
        cls._updating_items = True
        try:
            it = self.items.add()
            it.dim_mode = "4D"
            def_first = "0" if self.dimension == "4D" else "1"
            def_second = "1" if self.dimension == "4D" else "2"
            it.upper_idx = str(upper) if upper is not None else def_first
            it.lower_mu = str(mu) if mu is not None else def_first
            it.lower_nu = str(nu) if nu is not None else def_second
            it.dim_mode = self.dimension
            it.expr = expr
        finally:
            cls._updating_items = False
        if rebuild_now:
            self.rebuild()
        return it

    def remove_entry(self, index: int = -1, rebuild_now: bool = True):
        if len(self.items) == 0:
            return
        idx = (len(self.items) - 1) if index < 0 or index >= len(self.items) else index
        cls = type(self)
        cls._updating_items = True
        try:
            self.items.remove(idx)
        finally:
            cls._updating_items = False
        if rebuild_now:
            self.rebuild()

    def rebuild(self):
        ng = self._ensure_tree("DGCustomChristoffel")
        b = GNBuilder(ng)
        active_set = set(_ACTIVE_INDICES[self.dimension])

        try:
            parsed_rows: list[tuple[int, int, int, ast.Expression]] = []
            all_trees: list[ast.AST] = []
            for it in self.items:
                lam, mu, nu = int(it.upper_idx), int(it.lower_mu), int(it.lower_nu)
                if lam not in active_set or mu not in active_set or nu not in active_set:
                    continue
                tree = parse_formula_to_ast(it.expr)
                parsed_rows.append((lam, mu, nu, tree))
                all_trees.append(tree)

            alias_map = _build_coord_alias_map(self.dimension, all_trees)
            builtins = set(alias_map.keys()) | {"c0", "c1", "c2", "c3"}
            free_vars: list[str] = []
            for tree in all_trees:
                for var in collect_formula_variables(tree, builtins):
                    if var not in free_vars:
                        free_vars.append(var)

            explicit_map: dict[tuple[int, int, int], ast.AST] = {}
            for lam, mu, nu, tree in parsed_rows:
                explicit_map[(lam, mu, nu)] = simplify_ast(substitute_ast(tree.body, alias_map))

            gamma_global = dict(explicit_map)
            if self.torsion_free:
                for (lam, mu, nu), expr_ast in list(explicit_map.items()):
                    if mu != nu and (lam, nu, mu) not in explicit_map:
                        gamma_global[(lam, nu, mu)] = expr_ast

            self.error_message = ""
        except (LatexError, SyntaxError, ValueError) as exc:
            self.error_message = str(exc)
            return None

        param_in = self.inputs.get("parameter") if getattr(self, "node_tree", None) is not None else None
        use_bundle = param_in is not None and bool(param_in.links)
        self.using_bundle = use_bundle

        b.begin_rebuild(self)
        b.add_output("Connection", "NodeSocketClosure", "自定义仿射联络 Closure（兼容内禀测地线与内禀平行移动）")
        b.add_input("parameter", "NodeSocketBundle", description="可选：接入 Parameter 节点的 Bundle 覆盖同名自由参数")
        for var in free_vars:
            b.add_input(var, "NodeSocketFloat", default=1.0)

        in_nod = b.new("NodeGroupInput", "Group Input", (-640, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (680, 0))

        unpack = None
        if free_vars and use_bundle:
            unpack = b.new("NodeSeparateBundle", "Unpack Params", (-480, -240))
            for var in free_vars:
                unpack.bundle_items.new("FLOAT", var)
            b.link(in_nod.outputs["parameter"], unpack.inputs["Bundle"])

        env: dict[str, bpy.types.NodeSocket] = {}
        for var in free_vars:
            if unpack is not None and var in unpack.outputs:
                env[var] = unpack.outputs[var]
            else:
                env[var] = in_nod.outputs[var]

        memo: dict[str, bpy.types.NodeSocket] = {}
        try:
            conn_sock = _emit_connection_closure(
                b,
                self.dimension,
                env,
                memo,
                gamma_global,
                has_metric=False,
                metric_global=None,
            )
            b.link(conn_sock, out_nod.inputs["Connection"])
        except Exception as exc:
            self.error_message = str(exc)
            b.end_rebuild(self)
            return None

        b.end_rebuild(self)
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        top = col.row(align=True)
        top.prop(self, "dimension", text="")
        btns = top.row(align=True)
        btns.scale_x = 0.6
        add_op = btns.operator("dg.christoffel_item_add", text="+")
        add_op.node_name = self.name
        rem_op = btns.operator("dg.christoffel_item_remove", text="-")
        rem_op.node_name = self.name
        rem_op.index = -1

        col.prop(self, "torsion_free", text="Torsion-Free Symmetric")
        col.separator(factor=0.3)

        if len(self.items) == 0:
            col.label(text="All Γ^λ_μν = 0 (Flat Connection)", icon="INFO")
        else:
            for idx, it in enumerate(self.items):
                box = col.box()
                hdr = box.row(align=True)
                hdr.label(text="Γ^")
                s_up = hdr.row(align=True)
                s_up.scale_x = 0.85
                s_up.prop(it, "upper_idx", text="")
                hdr.label(text="_")
                s_mu = hdr.row(align=True)
                s_mu.scale_x = 0.85
                s_mu.prop(it, "lower_mu", text="")
                s_nu = hdr.row(align=True)
                s_nu.scale_x = 0.85
                s_nu.prop(it, "lower_nu", text="")
                del_op = hdr.operator("dg.christoffel_item_remove", text="", icon="X", emboss=False)
                del_op.node_name = self.name
                del_op.index = idx

                erow = box.row(align=True)
                erow.alert = bool(self.error_message)
                erow.prop(it, "expr", text="=")

        if self.error_message:
            err = col.row()
            err.alert = True
            err.label(text=self.error_message[:68], icon="ERROR")
        return None


# ---------------------------------------------------------------------------
# Runtime GN evaluation helpers for Connection, Causal Type, and Projections
# ---------------------------------------------------------------------------

PROJECTION_MODE_ITEMS = [
    ("CARTESIAN", "Cartesian Chart", "笛卡尔坐标图投影 (x¹, x², x³)（2D 下为平面 (x¹, x², 0)）"),
    (
        "SPHERICAL_SPATIAL",
        "Spherical Spatial (r, θ, φ -> XYZ)",
        "球对称空间三维投影 (r sinθ cosφ, r sinθ sinφ, r cosθ)（适用史瓦西轨道与光线偏折）",
    ),
    (
        "SPACETIME_CARTESIAN",
        "Spacetime Diagram (x¹, x², t)",
        "时空图投影：平面空间 (x¹, x²) + 竖直时间轴 Z = t * Time Z Scale",
    ),
    (
        "SPACETIME_POLAR",
        "Spacetime Diagram (Polar XY + t)",
        "球对称时空图投影：(r sinθ cosφ, r sinθ sinφ) + 竖直时间轴 Z = t * Time Z Scale",
    ),
    (
        "CUSTOM_CLOSURE",
        "Custom Projection (Closure)",
        "自定义投影映射 Closure (x⁰, x¹..³) -> (X, Y, Z)（亦兼容 Formula Vector Field / Surface Closure）",
    ),
]

CAUSAL_TYPE_ITEMS = [
    ("MANUAL", "Manual", "手动使用全部初速度分量 (dx⁰, dx¹, dx², dx³)"),
    (
        "TIMELIKE",
        "Timelike (ds² < 0)",
        "4D 类时有质量粒子：由空间初速度自动求解 g_μν u^μ u^ν = -1 补全未来指向 dx⁰/dλ",
    ),
    (
        "NULL",
        "Null / Lightlike (ds² = 0)",
        "4D 类光光线：由空间初速度自动求解 g_μν k^μ k^ν = 0 补全未来指向 dx⁰/dλ",
    ),
]


def _eval_connection_action(b: GNBuilder, conn_sock, x0, x123, u0, u123, w0, w123):
    """Evaluate bilinear connection action G^lam(u, w) = Gamma^lam_{mu,nu}(x) u^mu w^nu."""
    res = b.eval_closure(
        conn_sock,
        [
            ("FLOAT", "x0", x0),
            ("VECTOR", "x123", x123),
            ("FLOAT", "u0", u0),
            ("VECTOR", "u123", u123),
            ("FLOAT", "w0", w0),
            ("VECTOR", "w123", w123),
        ],
        [
            ("FLOAT", "G0"),
            ("VECTOR", "G123"),
        ],
    )
    return res["G0"], res["G123"]


def _eval_connection_metric(b: GNBuilder, conn_sock, x0, x123) -> dict[str, bpy.types.NodeSocket]:
    """Evaluate metric components & metadata from a Connection Closure at (x0, x123)."""
    z3 = (0.0, 0.0, 0.0)
    return b.eval_closure(
        conn_sock,
        [
            ("FLOAT", "x0", x0),
            ("VECTOR", "x123", x123),
            ("FLOAT", "u0", 0.0),
            ("VECTOR", "u123", z3),
            ("FLOAT", "w0", 0.0),
            ("VECTOR", "w123", z3),
        ],
        [
            ("BOOLEAN", "HasMetric"),
            ("INT", "Dim"),
            ("FLOAT", "g00"),
            ("VECTOR", "g0i"),
            ("VECTOR", "g_diag"),
            ("VECTOR", "g_off"),
        ],
    )


def _mask_by_dim(b: GNBuilder, dim_sock, q0, q123):
    """Zero out unused coordinate slots so 2D/3D manifolds ignore stray Z or t inputs."""
    is_4d = b.compare("INT", "EQUAL", dim_sock, 4)
    has_3d = b.compare("INT", "GREATER_EQUAL", dim_sock, 3)
    m0 = b.switch("FLOAT", is_4d, 0.0, q0)
    qx, qy, qz = b.sep_xyz(q123)
    mz = b.switch("FLOAT", has_3d, 0.0, qz)
    return m0, b.comb_xyz(qx, qy, mz)


def _metric_inner_product(b: GNBuilder, m_info: dict, a0, a123, b0, b123):
    """Compute g_{mu,nu} A^mu B^nu (returns 0 when upstream Connection has no metric)."""
    ax, ay, az = b.sep_xyz(a123)
    bx, by, bz = b.sep_xyz(b123)
    g11, g22, g33 = b.sep_xyz(m_info["g_diag"])
    g12, g13, g23 = b.sep_xyz(m_info["g_off"])
    g0i = m_info["g0i"]

    t00 = b.mul(m_info["g00"], b.mul(a0, b0))
    t0i = b.add(b.mul(a0, b.vdot(g0i, b123)), b.mul(b0, b.vdot(g0i, a123)))
    tdiag = b.add(b.add(b.mul(g11, b.mul(ax, bx)), b.mul(g22, b.mul(ay, by))), b.mul(g33, b.mul(az, bz)))
    toff = b.add(
        b.add(
            b.mul(g12, b.add(b.mul(ax, by), b.mul(ay, bx))),
            b.mul(g13, b.add(b.mul(ax, bz), b.mul(az, bx))),
        ),
        b.mul(g23, b.add(b.mul(ay, bz), b.mul(az, by))),
    )
    total = b.add(b.add(t00, t0i), b.add(tdiag, toff))
    return b.switch("FLOAT", m_info["HasMetric"], 0.0, total)


def _solve_causal_dx0(b: GNBuilder, m_info: dict, causal_type: str, manual_dx0, v123):
    """Solve g_{mu,nu} u^mu u^nu = kappa for future-directed u^0 > 0 in 4D Lorentzian metrics."""
    if causal_type == "MANUAL":
        return manual_dx0

    g00 = m_info["g00"]
    g0i = m_info["g0i"]
    vx, vy, vz = b.sep_xyz(v123)
    g11, g22, g33 = b.sep_xyz(m_info["g_diag"])
    g12, g13, g23 = b.sep_xyz(m_info["g_off"])

    b_lin = b.vdot(g0i, v123)
    c_sp = b.add(
        b.add(b.add(b.mul(g11, b.mul(vx, vx)), b.mul(g22, b.mul(vy, vy))), b.mul(g33, b.mul(vz, vz))),
        b.mul(
            2.0,
            b.add(
                b.add(b.mul(g12, b.mul(vx, vy)), b.mul(g13, b.mul(vx, vz))),
                b.mul(g23, b.mul(vy, vz)),
            ),
        ),
    )

    if causal_type == "TIMELIKE":
        # Support both (-,+,+,+) [g00 <= 0 -> kappa = -1] and (+,-,-,-) [g00 > 0 -> kappa = +1]
        kappa = b.switch("FLOAT", b.compare("FLOAT", "GREATER_THAN", g00, 0.0), -1.0, 1.0)
    else:
        kappa = 0.0

    c_rhs = b.sub(c_sp, kappa)
    disc = b.math("MAXIMUM", b.sub(b.mul(b_lin, b_lin), b.mul(g00, c_rhs)), 0.0)
    sqrt_d = b.math("SQRT", disc)
    neg_b = b.mul(b_lin, -1.0)

    r1 = b.safe_div(b.sub(neg_b, sqrt_d), g00, eps=1e-7)
    r2 = b.safe_div(b.add(neg_b, sqrt_d), g00, eps=1e-7)
    quad_root = b.math("MAXIMUM", r1, r2)

    # Degenerate g00 == 0 horizon limit (e.g. r = rs in Eddington-Finkelstein): 2 b_lin u0 + c_rhs = 0
    lin_root = b.safe_div(b.mul(c_rhs, -1.0), b.mul(2.0, b_lin), eps=1e-7)
    g00_small = b.compare("FLOAT", "LESS_THAN", b.math("ABSOLUTE", g00), 1e-7)
    solved_u0 = b.switch("FLOAT", g00_small, quad_root, lin_root)

    is_4d = b.compare("INT", "EQUAL", m_info["Dim"], 4)
    can_solve = b.math("MULTIPLY", m_info["HasMetric"], is_4d)
    return b.switch("FLOAT", can_solve, manual_dx0, solved_u0)


def _eval_custom_proj_closure(b: GNBuilder, proj_closure, x0, x123):
    """Evaluate a custom projection Closure; accepts x0/x123, Position->Vector, or UV->Position."""
    if proj_closure is None:
        return x123
    res = b.eval_closure(
        proj_closure,
        [
            ("FLOAT", "x0", x0),
            ("VECTOR", "x123", x123),
            ("VECTOR", "Position", x123),
            ("VECTOR", "UV", x123),
        ],
        [
            ("VECTOR", "Position"),
            ("VECTOR", "Vector"),
        ],
    )
    return b.vadd(res["Position"], res["Vector"])


def _project_point(b: GNBuilder, mode: str, dim_sock, x0, x123, t_scale, proj_closure):
    """Map intrinsic coordinates (x0, x123) -> 3D viewport Position (X, Y, Z)."""
    x1, x2, x3 = b.sep_xyz(x123)

    if mode == "CARTESIAN":
        return x123

    if mode == "SPACETIME_CARTESIAN":
        return b.comb_xyz(x1, x2, b.mul(x0, t_scale))

    if mode == "SPHERICAL_SPATIAL":
        is_2d = b.compare("INT", "EQUAL", dim_sock, 2)
        r = b.switch("FLOAT", is_2d, x1, 1.0)
        th = b.switch("FLOAT", is_2d, x2, x1)
        ph = b.switch("FLOAT", is_2d, x3, x2)
        st, ct = b.math("SINE", th), b.math("COSINE", th)
        sp, cp = b.math("SINE", ph), b.math("COSINE", ph)
        return b.comb_xyz(b.mul(r, b.mul(st, cp)), b.mul(r, b.mul(st, sp)), b.mul(r, ct))

    if mode == "SPACETIME_POLAR":
        is_2d = b.compare("INT", "EQUAL", dim_sock, 2)
        r = x1
        th = b.switch("FLOAT", is_2d, x2, 0.5 * math.pi)
        ph = b.switch("FLOAT", is_2d, x3, x2)
        rho = b.mul(r, b.math("SINE", th))
        return b.comb_xyz(
            b.mul(rho, b.math("COSINE", ph)),
            b.mul(rho, b.math("SINE", ph)),
            b.mul(x0, t_scale),
        )

    return _eval_custom_proj_closure(b, proj_closure, x0, x123)


def _project_tangent(b: GNBuilder, mode: str, dim_sock, x0, x123, w0, w123, t_scale, proj_closure):
    """Push forward an intrinsic tangent vector (w0, w123) through the viewport projection Jacobian dR(W)."""
    x1, x2, x3 = b.sep_xyz(x123)
    w1, w2, w3 = b.sep_xyz(w123)

    if mode == "CARTESIAN":
        return w123

    if mode == "SPACETIME_CARTESIAN":
        return b.comb_xyz(w1, w2, b.mul(w0, t_scale))

    if mode == "SPHERICAL_SPATIAL":
        is_2d = b.compare("INT", "EQUAL", dim_sock, 2)
        r = b.switch("FLOAT", is_2d, x1, 1.0)
        th = b.switch("FLOAT", is_2d, x2, x1)
        ph = b.switch("FLOAT", is_2d, x3, x2)
        dr = b.switch("FLOAT", is_2d, w1, 0.0)
        dth = b.switch("FLOAT", is_2d, w2, w1)
        dph = b.switch("FLOAT", is_2d, w3, w2)

        st, ct = b.math("SINE", th), b.math("COSINE", th)
        sp, cp = b.math("SINE", ph), b.math("COSINE", ph)
        e_r = b.comb_xyz(b.mul(st, cp), b.mul(st, sp), ct)
        e_th = b.comb_xyz(b.mul(r, b.mul(ct, cp)), b.mul(r, b.mul(ct, sp)), b.mul(r, b.mul(st, -1.0)))
        e_ph = b.comb_xyz(b.mul(r, b.mul(st, b.mul(sp, -1.0))), b.mul(r, b.mul(st, cp)), 0.0)
        return b.vadd(b.vadd(b.vscale(e_r, dr), b.vscale(e_th, dth)), b.vscale(e_ph, dph))

    if mode == "SPACETIME_POLAR":
        is_2d = b.compare("INT", "EQUAL", dim_sock, 2)
        r = x1
        th = b.switch("FLOAT", is_2d, x2, 0.5 * math.pi)
        ph = b.switch("FLOAT", is_2d, x3, x2)
        dr = w1
        dth = b.switch("FLOAT", is_2d, w2, 0.0)
        dph = b.switch("FLOAT", is_2d, w3, w2)

        st, ct = b.math("SINE", th), b.math("COSINE", th)
        sp, cp = b.math("SINE", ph), b.math("COSINE", ph)
        drho = b.add(b.mul(dr, st), b.mul(r, b.mul(ct, dth)))
        rho = b.mul(r, st)
        dx = b.sub(b.mul(drho, cp), b.mul(rho, b.mul(sp, dph)))
        dy = b.add(b.mul(drho, sp), b.mul(rho, b.mul(cp, dph)))
        return b.comb_xyz(dx, dy, b.mul(w0, t_scale))

    # Central finite difference pushforward for CUSTOM_CLOSURE
    eps = 1e-3
    w_norm = b.math("SQRT", b.add(b.mul(w0, w0), b.vdot(w123, w123)))
    is_zero = b.compare("FLOAT", "LESS_THAN", w_norm, 1e-12)
    inv_n = b.safe_div(eps, w_norm, eps=1e-12)
    dx0 = b.mul(w0, inv_n)
    dx123 = b.vscale(w123, inv_n)
    rp = _eval_custom_proj_closure(b, proj_closure, b.add(x0, dx0), b.vadd(x123, dx123))
    rm = _eval_custom_proj_closure(b, proj_closure, b.sub(x0, dx0), b.vsub(x123, dx123))
    deriv = b.vscale(b.vsub(rp, rm), b.div(w_norm, 2.0 * eps))
    return b.switch("VECTOR", is_zero, deriv, (0.0, 0.0, 0.0))


# ---------------------------------------------------------------------------
# Intrinsic 4D Adaptive RK4 Integrator Kernels
# ---------------------------------------------------------------------------


def _compute_intrinsic_substeps(b: GNBuilder, v0, v123, a0, a123, h, adapt_bool, max_sub_sock):
    """Adaptive substep count in [1, MaxSubsteps] driven by coordinate speed and Christoffel acceleration."""
    v_mag = b.math("SQRT", b.add(b.mul(v0, v0), b.vdot(v123, v123)))
    a_mag = b.math("SQRT", b.add(b.mul(a0, a0), b.vdot(a123, a123)))
    abs_h = b.math("ABSOLUTE", h)
    by_vel = b.div(b.mul(v_mag, abs_h), 0.14)
    by_acc = b.div(b.mul(b.math("SQRT", a_mag), abs_h), 0.10)
    needed = b.math("CEIL", b.math("MAXIMUM", by_vel, by_acc))
    clamped = b.math("MINIMUM", b.math("MAXIMUM", needed, 1.0), b.math("MAXIMUM", max_sub_sock, 1.0))
    return b.switch("INT", adapt_bool, 1, clamped)


def _build_intrinsic_geodesic_rk4_body(b: GNBuilder, conn, x0, x123, v0, v123, h):
    """Internal RK4 graph body for d^2 x^lam / d lambda^2 + Gamma^lam_{mu,nu} v^mu v^nu = 0."""
    half_h = b.mul(h, 0.5)
    sixth_h = b.div(h, 6.0)

    def accel(qx0, qx123, qv0, qv123):
        g0, g123 = _eval_connection_action(b, conn, qx0, qx123, qv0, qv123, qv0, qv123)
        return b.mul(g0, -1.0), b.vscale(g123, -1.0)

    k1_x0, k1_x = v0, v123
    k1_v0, k1_v = accel(x0, x123, v0, v123)

    x0_2, x_2 = b.add(x0, b.mul(k1_x0, half_h)), b.vadd(x123, b.vscale(k1_x, half_h))
    v0_2, v_2 = b.add(v0, b.mul(k1_v0, half_h)), b.vadd(v123, b.vscale(k1_v, half_h))
    k2_x0, k2_x = v0_2, v_2
    k2_v0, k2_v = accel(x0_2, x_2, v0_2, v_2)

    x0_3, x_3 = b.add(x0, b.mul(k2_x0, half_h)), b.vadd(x123, b.vscale(k2_x, half_h))
    v0_3, v_3 = b.add(v0, b.mul(k2_v0, half_h)), b.vadd(v123, b.vscale(k2_v, half_h))
    k3_x0, k3_x = v0_3, v_3
    k3_v0, k3_v = accel(x0_3, x_3, v0_3, v_3)

    x0_4, x_4 = b.add(x0, b.mul(k3_x0, h)), b.vadd(x123, b.vscale(k3_x, h))
    v0_4, v_4 = b.add(v0, b.mul(k3_v0, h)), b.vadd(v123, b.vscale(k3_v, h))
    k4_x0, k4_x = v0_4, v_4
    k4_v0, k4_v = accel(x0_4, x_4, v0_4, v_4)

    def comb_f(val, c1, c2, c3, c4):
        s = b.add(b.add(c1, b.mul(c2, 2.0)), b.add(b.mul(c3, 2.0), c4))
        return b.add(val, b.mul(s, sixth_h))

    def comb_v(val, c1, c2, c3, c4):
        s = b.vadd(b.vadd(c1, b.vscale(c2, 2.0)), b.vadd(b.vscale(c3, 2.0), c4))
        return b.vadd(val, b.vscale(s, sixth_h))

    return (
        comb_f(x0, k1_x0, k2_x0, k3_x0, k4_x0),
        comb_v(x123, k1_x, k2_x, k3_x, k4_x),
        comb_f(v0, k1_v0, k2_v0, k3_v0, k4_v0),
        comb_v(v123, k1_v, k2_v, k3_v, k4_v),
    )


def _get_or_build_intr_geo_rk4_kernel():
    kname = ".DG_Kernel_IntrGeoRK4_v4"
    ng = bpy.data.node_groups.get(kname)
    if ng is not None and len(ng.nodes) > 0:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(kname, "GeometryNodeTree")
        ng.use_fake_user = False

    kb = GNBuilder(ng)
    kb.begin_rebuild(None)
    for oname, otype in (
        ("X0", "NodeSocketFloat"),
        ("X123", "NodeSocketVector"),
        ("V0", "NodeSocketFloat"),
        ("V123", "NodeSocketVector"),
    ):
        kb.add_output(oname, otype)
    kb.add_input("Connection", "NodeSocketClosure")
    kb.add_input("X0", "NodeSocketFloat")
    kb.add_input("X123", "NodeSocketVector")
    kb.add_input("V0", "NodeSocketFloat")
    kb.add_input("V123", "NodeSocketVector")
    kb.add_input("H", "NodeSocketFloat")

    kin = kb.new("NodeGroupInput", "Group Input", (-450, 0))
    kout = kb.new("NodeGroupOutput", "Group Output", (450, 0))
    nx0, nx123, nv0, nv123 = _build_intrinsic_geodesic_rk4_body(
        kb,
        kin.outputs["Connection"],
        kin.outputs["X0"],
        kin.outputs["X123"],
        kin.outputs["V0"],
        kin.outputs["V123"],
        kin.outputs["H"],
    )
    kb.link(nx0, kout.inputs["X0"])
    kb.link(nx123, kout.inputs["X123"])
    kb.link(nv0, kout.inputs["V0"])
    kb.link(nv123, kout.inputs["V123"])
    kb.end_rebuild(None)
    return ng


def _build_intrinsic_geodesic_rk4_step(b: GNBuilder, conn, x0, x123, v0, v123, h):
    """Single RK4 step via shared ``.DG_Kernel_IntrGeoRK4_v4`` subgroup."""
    grp = b.new("GeometryNodeGroup")
    grp.node_tree = _get_or_build_intr_geo_rk4_kernel()
    b._connect_or_set(grp.inputs["Connection"], conn)
    b._connect_or_set(grp.inputs["X0"], x0)
    b._connect_or_set(grp.inputs["X123"], x123)
    b._connect_or_set(grp.inputs["V0"], v0)
    b._connect_or_set(grp.inputs["V123"], v123)
    b._connect_or_set(grp.inputs["H"], h)
    return grp.outputs["X0"], grp.outputs["X123"], grp.outputs["V0"], grp.outputs["V123"]


def _build_intrinsic_geodesic_macro_step(b: GNBuilder, conn, x0, x123, v0, v123, h, adapt_bool, max_sub):
    """Execute 1..MaxSubsteps adaptive RK4 micro-steps across macro affine parameter step *h*."""
    g0_init, g123_init = _eval_connection_action(b, conn, x0, x123, v0, v123, v0, v123)
    sub_n = _compute_intrinsic_substeps(
        b, v0, v123, b.mul(g0_init, -1.0), b.vscale(g123_init, -1.0), h, adapt_bool, max_sub
    )
    h_sub = b.div(h, b.math("MAXIMUM", sub_n, 1.0))

    sri = b.new("GeometryNodeRepeatInput")
    sro = b.new("GeometryNodeRepeatOutput")
    b.pair_repeat(sri, sro)
    sro.repeat_items.new("FLOAT", "X0")
    sro.repeat_items.new("VECTOR", "X123")
    sro.repeat_items.new("FLOAT", "V0")
    sro.repeat_items.new("VECTOR", "V123")

    b.link(sub_n, sri.inputs["Iterations"])
    b.link(x0, sri.inputs["X0"])
    b.link(x123, sri.inputs["X123"])
    b.link(v0, sri.inputs["V0"])
    b.link(v123, sri.inputs["V123"])

    nx0, nx123, nv0, nv123 = _build_intrinsic_geodesic_rk4_step(
        b, conn, sri.outputs["X0"], sri.outputs["X123"], sri.outputs["V0"], sri.outputs["V123"], h_sub
    )
    b.link(nx0, sro.inputs["X0"])
    b.link(nx123, sro.inputs["X123"])
    b.link(nv0, sro.inputs["V0"])
    b.link(nv123, sro.inputs["V123"])
    return sro.outputs["X0"], sro.outputs["X123"], sro.outputs["V0"], sro.outputs["V123"]


def _build_intrinsic_pt_rk4_body(b: GNBuilder, conn, x0, x123, v0, v123, w0, w123, h):
    """Internal RK4 graph body for geodesic (x, v) + parallel transport (w)."""
    half_h = b.mul(h, 0.5)
    sixth_h = b.div(h, 6.0)

    def derivs(qx0, qx123, qv0, qv123, qw0, qw123):
        gv0, gv = _eval_connection_action(b, conn, qx0, qx123, qv0, qv123, qv0, qv123)
        gw0, gw = _eval_connection_action(b, conn, qx0, qx123, qv0, qv123, qw0, qw123)
        return b.mul(gv0, -1.0), b.vscale(gv, -1.0), b.mul(gw0, -1.0), b.vscale(gw, -1.0)

    k1_x0, k1_x = v0, v123
    k1_v0, k1_v, k1_w0, k1_w = derivs(x0, x123, v0, v123, w0, w123)

    x0_2, x_2 = b.add(x0, b.mul(k1_x0, half_h)), b.vadd(x123, b.vscale(k1_x, half_h))
    v0_2, v_2 = b.add(v0, b.mul(k1_v0, half_h)), b.vadd(v123, b.vscale(k1_v, half_h))
    w0_2, w_2 = b.add(w0, b.mul(k1_w0, half_h)), b.vadd(w123, b.vscale(k1_w, half_h))
    k2_x0, k2_x = v0_2, v_2
    k2_v0, k2_v, k2_w0, k2_w = derivs(x0_2, x_2, v0_2, v_2, w0_2, w_2)

    x0_3, x_3 = b.add(x0, b.mul(k2_x0, half_h)), b.vadd(x123, b.vscale(k2_x, half_h))
    v0_3, v_3 = b.add(v0, b.mul(k2_v0, half_h)), b.vadd(v123, b.vscale(k2_v, half_h))
    w0_3, w_3 = b.add(w0, b.mul(k2_w0, half_h)), b.vadd(w123, b.vscale(k2_w, half_h))
    k3_x0, k3_x = v0_3, v_3
    k3_v0, k3_v, k3_w0, k3_w = derivs(x0_3, x_3, v0_3, v_3, w0_3, w_3)

    x0_4, x_4 = b.add(x0, b.mul(k3_x0, h)), b.vadd(x123, b.vscale(k3_x, h))
    v0_4, v_4 = b.add(v0, b.mul(k3_v0, h)), b.vadd(v123, b.vscale(k3_v, h))
    w0_4, w_4 = b.add(w0, b.mul(k3_w0, h)), b.vadd(w123, b.vscale(k3_w, h))
    k4_x0, k4_x = v0_4, v_4
    k4_v0, k4_v, k4_w0, k4_w = derivs(x0_4, x_4, v0_4, v_4, w0_4, w_4)

    def comb_f(val, c1, c2, c3, c4):
        s = b.add(b.add(c1, b.mul(c2, 2.0)), b.add(b.mul(c3, 2.0), c4))
        return b.add(val, b.mul(s, sixth_h))

    def comb_v(val, c1, c2, c3, c4):
        s = b.vadd(b.vadd(c1, b.vscale(c2, 2.0)), b.vadd(b.vscale(c3, 2.0), c4))
        return b.vadd(val, b.vscale(s, sixth_h))

    return (
        comb_f(x0, k1_x0, k2_x0, k3_x0, k4_x0),
        comb_v(x123, k1_x, k2_x, k3_x, k4_x),
        comb_f(v0, k1_v0, k2_v0, k3_v0, k4_v0),
        comb_v(v123, k1_v, k2_v, k3_v, k4_v),
        comb_f(w0, k1_w0, k2_w0, k3_w0, k4_w0),
        comb_v(w123, k1_w, k2_w, k3_w, k4_w),
    )


def _get_or_build_intr_pt_rk4_kernel():
    kname = ".DG_Kernel_IntrPTRK4_v4"
    ng = bpy.data.node_groups.get(kname)
    if ng is not None and len(ng.nodes) > 0:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(kname, "GeometryNodeTree")
        ng.use_fake_user = False

    kb = GNBuilder(ng)
    kb.begin_rebuild(None)
    for oname, otype in (
        ("X0", "NodeSocketFloat"),
        ("X123", "NodeSocketVector"),
        ("V0", "NodeSocketFloat"),
        ("V123", "NodeSocketVector"),
        ("W0", "NodeSocketFloat"),
        ("W123", "NodeSocketVector"),
    ):
        kb.add_output(oname, otype)
    kb.add_input("Connection", "NodeSocketClosure")
    kb.add_input("X0", "NodeSocketFloat")
    kb.add_input("X123", "NodeSocketVector")
    kb.add_input("V0", "NodeSocketFloat")
    kb.add_input("V123", "NodeSocketVector")
    kb.add_input("W0", "NodeSocketFloat")
    kb.add_input("W123", "NodeSocketVector")
    kb.add_input("H", "NodeSocketFloat")

    kin = kb.new("NodeGroupInput", "Group Input", (-450, 0))
    kout = kb.new("NodeGroupOutput", "Group Output", (450, 0))
    res = _build_intrinsic_pt_rk4_body(
        kb,
        kin.outputs["Connection"],
        kin.outputs["X0"],
        kin.outputs["X123"],
        kin.outputs["V0"],
        kin.outputs["V123"],
        kin.outputs["W0"],
        kin.outputs["W123"],
        kin.outputs["H"],
    )
    for oname, val in zip(("X0", "X123", "V0", "V123", "W0", "W123"), res):
        kb.link(val, kout.inputs[oname])
    kb.end_rebuild(None)
    return ng


def _build_intrinsic_pt_rk4_step(b: GNBuilder, conn, x0, x123, v0, v123, w0, w123, h):
    """Synchronized RK4 step via shared ``.DG_Kernel_IntrPTRK4_v4`` subgroup."""
    grp = b.new("GeometryNodeGroup")
    grp.node_tree = _get_or_build_intr_pt_rk4_kernel()
    b._connect_or_set(grp.inputs["Connection"], conn)
    b._connect_or_set(grp.inputs["X0"], x0)
    b._connect_or_set(grp.inputs["X123"], x123)
    b._connect_or_set(grp.inputs["V0"], v0)
    b._connect_or_set(grp.inputs["V123"], v123)
    b._connect_or_set(grp.inputs["W0"], w0)
    b._connect_or_set(grp.inputs["W123"], w123)
    b._connect_or_set(grp.inputs["H"], h)
    return (
        grp.outputs["X0"],
        grp.outputs["X123"],
        grp.outputs["V0"],
        grp.outputs["V123"],
        grp.outputs["W0"],
        grp.outputs["W123"],
    )


def _build_intrinsic_pt_macro_step(b: GNBuilder, conn, x0, x123, v0, v123, w0, w123, h, adapt_bool, max_sub):
    """Execute 1..MaxSubsteps adaptive RK4 micro-steps for geodesic + parallel transport."""
    g0_init, g123_init = _eval_connection_action(b, conn, x0, x123, v0, v123, v0, v123)
    sub_n = _compute_intrinsic_substeps(
        b, v0, v123, b.mul(g0_init, -1.0), b.vscale(g123_init, -1.0), h, adapt_bool, max_sub
    )
    h_sub = b.div(h, b.math("MAXIMUM", sub_n, 1.0))

    sri = b.new("GeometryNodeRepeatInput")
    sro = b.new("GeometryNodeRepeatOutput")
    b.pair_repeat(sri, sro)
    for stype, sname in (
        ("FLOAT", "X0"),
        ("VECTOR", "X123"),
        ("FLOAT", "V0"),
        ("VECTOR", "V123"),
        ("FLOAT", "W0"),
        ("VECTOR", "W123"),
    ):
        sro.repeat_items.new(stype, sname)

    b.link(sub_n, sri.inputs["Iterations"])
    for sname, val in (("X0", x0), ("X123", x123), ("V0", v0), ("V123", v123), ("W0", w0), ("W123", w123)):
        b.link(val, sri.inputs[sname])

    nx0, nx123, nv0, nv123, nw0, nw123 = _build_intrinsic_pt_rk4_step(
        b,
        conn,
        sri.outputs["X0"],
        sri.outputs["X123"],
        sri.outputs["V0"],
        sri.outputs["V123"],
        sri.outputs["W0"],
        sri.outputs["W123"],
        h_sub,
    )
    for sname, nval in (("X0", nx0), ("X123", nx123), ("V0", nv0), ("V123", nv123), ("W0", nw0), ("W123", nw123)):
        b.link(nval, sro.inputs[sname])
    return (
        sro.outputs["X0"],
        sro.outputs["X123"],
        sro.outputs["V0"],
        sro.outputs["V123"],
        sro.outputs["W0"],
        sro.outputs["W123"],
    )


# ---------------------------------------------------------------------------
# Node 3: DG Intrinsic Geodesic (2D / 3D / 4D Spacetime)
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGIntrinsicGeodesic(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGIntrinsicGeodesic"
    bl_label = "DG Intrinsic Geodesic"
    bl_description = (
        "在 2D / 3D / 4D 内禀坐标空间内执行自适应 RK4 求解测地线方程 x''^λ + Γ^λ_μν x'^μ x'^ν = 0，"
        "并通过可切换视口投影映射（平面图、球对称空间、4D 时空螺旋图、自定义嵌入）渲染到三维空间。\n"
        "• 支持 4D 类时粒子 (ds² < 0) 与类光光线 (ds² = 0) 初速度自动求解及守恒量 Metric Norm 实时输出。"
    )
    bl_width_default = 270

    causal_type: bpy.props.EnumProperty(
        name="Causal Type",
        description="4D 时空物理因果类型（自动由空间初速度求解未来指向 dx⁰/dλ）",
        items=CAUSAL_TYPE_ITEMS,
        default="MANUAL",
        update=lambda self, ctx: self._build(),
    )
    projection_mode: bpy.props.EnumProperty(
        name="Projection Mode",
        description="内禀坐标到 Blender 3D 视口的投影映射方式",
        items=PROJECTION_MODE_ITEMS,
        default="CARTESIAN",
        update=lambda self, ctx: self._build(),
    )

    def init(self, context):
        self.width = 270
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Intrinsic Geodesic"

    def _build(self):
        ng = self._ensure_tree("DGIntrinsicGeo")
        b = GNBuilder(ng)
        b.begin_rebuild(self)

        b.add_output("Mesh", "NodeSocketGeometry")
        b.add_output("Curve", "NodeSocketGeometry")
        b.add_output("Position", "NodeSocketVector", "End Lambda 处的三维投影位置")
        b.add_output("End Coords", "NodeSocketVector", "End Lambda 处的内禀坐标 (x¹, x², x³)")
        b.add_output("End x0 (t)", "NodeSocketFloat", "End Lambda 处的第 0 坐标 t")
        b.add_output("Metric Norm", "NodeSocketFloat", "实时守恒量 g_μν x'^μ x'^ν（类光测地线恒为 0，类时测地线恒为 -1）")

        b.add_input("Connection", "NodeSocketClosure")
        b.add_input("Start x0 (t)", "NodeSocketFloat", default=0.0)
        b.add_input("Start Coords", "NodeSocketVector", default=(1.5707963, 0.0, 0.0))
        b.add_input("Initial dx0 (dt)", "NodeSocketFloat", default=1.0)
        b.add_input("Initial Velocity", "NodeSocketVector", default=(0.5, 1.0, 0.0))
        b.add_input("Start Lambda", "NodeSocketFloat", default=0.0)
        b.add_input("End Lambda", "NodeSocketFloat", default=3.1415926)
        b.add_input("Steps", "NodeSocketInt", default=96, min_value=1, max_value=4000)
        b.add_input("Adaptive Substepping", "NodeSocketBool", default=True)
        b.add_input("Max Substeps", "NodeSocketInt", default=8, min_value=1, max_value=32)
        if self.projection_mode in {"SPACETIME_CARTESIAN", "SPACETIME_POLAR"}:
            b.add_input("Time Z Scale", "NodeSocketFloat", default=0.25)
        if self.projection_mode == "CUSTOM_CLOSURE":
            b.add_input("Projection Map", "NodeSocketClosure")
        b.add_input("Curve Radius", "NodeSocketFloat", default=0.015, min_value=0.0005)
        b.add_input("Curve Resolution", "NodeSocketInt", default=8, min_value=3, max_value=32)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-720, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (760, 0))

        conn = in_nod.outputs["Connection"]
        t_scale = in_nod.outputs["Time Z Scale"] if "Time Z Scale" in in_nod.outputs else b.val(1.0)
        proj_closure = in_nod.outputs["Projection Map"] if "Projection Map" in in_nod.outputs else None

        m0 = _eval_connection_metric(b, conn, in_nod.outputs["Start x0 (t)"], in_nod.outputs["Start Coords"])
        dim_sock = m0["Dim"]
        x0_init, x123_init = _mask_by_dim(b, dim_sock, in_nod.outputs["Start x0 (t)"], in_nod.outputs["Start Coords"])
        raw_v0, v123_init = _mask_by_dim(
            b, dim_sock, in_nod.outputs["Initial dx0 (dt)"], in_nod.outputs["Initial Velocity"]
        )
        m_masked = _eval_connection_metric(b, conn, x0_init, x123_init)
        v0_init = _solve_causal_dx0(b, m_masked, self.causal_type, raw_v0, v123_init)

        steps = b.math("MAXIMUM", in_nod.outputs["Steps"], 1.0)
        h0 = b.div(in_nod.outputs["Start Lambda"], steps)
        h = b.div(b.sub(in_nod.outputs["End Lambda"], in_nod.outputs["Start Lambda"]), steps)
        adapt_b = in_nod.outputs["Adaptive Substepping"]
        max_sub = in_nod.outputs["Max Substeps"]

        # Stage 1: pre-advance from lambda = 0 to Start Lambda so gamma(0) = Start Coords
        pre_ri = b.new("GeometryNodeRepeatInput", "Pre Intr In", (-520, 0))
        pre_ro = b.new("GeometryNodeRepeatOutput", "Pre Intr Out", (-300, 0))
        b.pair_repeat(pre_ri, pre_ro)
        for stype, sname in (("FLOAT", "X0"), ("VECTOR", "X123"), ("FLOAT", "V0"), ("VECTOR", "V123")):
            pre_ro.repeat_items.new(stype, sname)
        b.link(steps, pre_ri.inputs["Iterations"])
        b.link(x0_init, pre_ri.inputs["X0"])
        b.link(x123_init, pre_ri.inputs["X123"])
        b.link(v0_init, pre_ri.inputs["V0"])
        b.link(v123_init, pre_ri.inputs["V123"])

        px0, px123, pv0, pv123 = _build_intrinsic_geodesic_macro_step(
            b,
            conn,
            pre_ri.outputs["X0"],
            pre_ri.outputs["X123"],
            pre_ri.outputs["V0"],
            pre_ri.outputs["V123"],
            h0,
            adapt_b,
            max_sub,
        )
        b.link(px0, pre_ro.inputs["X0"])
        b.link(px123, pre_ro.inputs["X123"])
        b.link(pv0, pre_ro.inputs["V0"])
        b.link(pv123, pre_ro.inputs["V123"])

        # Stage 2: trace across [Start Lambda, End Lambda] and record intrinsic attributes per vertex
        mline = b.new("GeometryNodeMeshLine")
        b.link(b.add(steps, 1.0), mline.inputs["Count"])
        mline.inputs["Start Location"].default_value = (0.0, 0.0, 0.0)
        mline.inputs["Offset"].default_value = (0.0, 0.0, 0.0)

        ri = b.new("GeometryNodeRepeatInput", "Intr Geo In", (-100, 0))
        ro = b.new("GeometryNodeRepeatOutput", "Intr Geo Out", (300, 0))
        b.pair_repeat(ri, ro)
        for stype, sname in (("FLOAT", "X0"), ("VECTOR", "X123"), ("FLOAT", "V0"), ("VECTOR", "V123")):
            ro.repeat_items.new(stype, sname)

        b.link(steps, ri.inputs["Iterations"])
        b.link(mline.outputs["Mesh"], ri.inputs["Geometry"])
        b.link(pre_ro.outputs["X0"], ri.inputs["X0"])
        b.link(pre_ro.outputs["X123"], ri.inputs["X123"])
        b.link(pre_ro.outputs["V0"], ri.inputs["V0"])
        b.link(pre_ro.outputs["V123"], ri.inputs["V123"])

        cur_x0, cur_x123 = ri.outputs["X0"], ri.outputs["X123"]
        cur_v0, cur_v123 = ri.outputs["V0"], ri.outputs["V123"]
        cur_pos = _project_point(b, self.projection_mode, dim_sock, cur_x0, cur_x123, t_scale, proj_closure)
        cur_m = _eval_connection_metric(b, conn, cur_x0, cur_x123)
        cur_norm = _metric_inner_product(b, cur_m, cur_v0, cur_v123, cur_v0, cur_v123)

        idx = b.new("GeometryNodeInputIndex").outputs["Index"]
        sel_cur = b.compare("INT", "EQUAL", idx, ri.outputs["Iteration"])
        g_step = ri.outputs["Geometry"]

        setp = b.new("GeometryNodeSetPosition")
        b.link(g_step, setp.inputs["Geometry"])
        b.link(sel_cur, setp.inputs["Selection"])
        b.link(cur_pos, setp.inputs["Position"])
        g_step = setp.outputs["Geometry"]

        for attr_name, dtype, aval in (
            ("_dg_x0", "FLOAT", cur_x0),
            ("_dg_x123", "FLOAT_VECTOR", cur_x123),
            ("_dg_metric_norm", "FLOAT", cur_norm),
        ):
            st = b.new("GeometryNodeStoreNamedAttribute")
            st.data_type = dtype
            st.domain = "POINT"
            b.link(g_step, st.inputs["Geometry"])
            b.link(sel_cur, st.inputs["Selection"])
            st.inputs["Name"].default_value = attr_name
            b.link(aval, st.inputs["Value"])
            g_step = st.outputs["Geometry"]

        nx0, nx123, nv0, nv123 = _build_intrinsic_geodesic_macro_step(
            b, conn, cur_x0, cur_x123, cur_v0, cur_v123, h, adapt_b, max_sub
        )
        b.link(g_step, ro.inputs["Geometry"])
        b.link(nx0, ro.inputs["X0"])
        b.link(nx123, ro.inputs["X123"])
        b.link(nv0, ro.inputs["V0"])
        b.link(nv123, ro.inputs["V123"])

        # Final vertex [Steps]
        end_x0, end_x123 = ro.outputs["X0"], ro.outputs["X123"]
        end_v0, end_v123 = ro.outputs["V0"], ro.outputs["V123"]
        end_pos = _project_point(b, self.projection_mode, dim_sock, end_x0, end_x123, t_scale, proj_closure)
        end_m = _eval_connection_metric(b, conn, end_x0, end_x123)
        end_norm = _metric_inner_product(b, end_m, end_v0, end_v123, end_v0, end_v123)

        sel_end = b.compare("INT", "EQUAL", idx, steps)
        g_end = ro.outputs["Geometry"]
        setp_end = b.new("GeometryNodeSetPosition")
        b.link(g_end, setp_end.inputs["Geometry"])
        b.link(sel_end, setp_end.inputs["Selection"])
        b.link(end_pos, setp_end.inputs["Position"])
        g_end = setp_end.outputs["Geometry"]

        for attr_name, dtype, aval in (
            ("_dg_x0", "FLOAT", end_x0),
            ("_dg_x123", "FLOAT_VECTOR", end_x123),
            ("_dg_metric_norm", "FLOAT", end_norm),
        ):
            st = b.new("GeometryNodeStoreNamedAttribute")
            st.data_type = dtype
            st.domain = "POINT"
            b.link(g_end, st.inputs["Geometry"])
            b.link(sel_end, st.inputs["Selection"])
            st.inputs["Name"].default_value = attr_name
            b.link(aval, st.inputs["Value"])
            g_end = st.outputs["Geometry"]

        m2c = b.new("GeometryNodeMeshToCurve")
        b.link(g_end, m2c.inputs["Mesh"])
        pipe = b.curve_to_mesh(
            m2c.outputs["Curve"],
            in_nod.outputs["Curve Radius"],
            in_nod.outputs["Curve Resolution"],
            fill_caps=True,
        )
        pipe = b.set_material(pipe, in_nod.outputs["Material"])

        b.link(pipe, out_nod.inputs["Mesh"])
        b.link(m2c.outputs["Curve"], out_nod.inputs["Curve"])
        b.link(end_pos, out_nod.inputs["Position"])
        b.link(end_x123, out_nod.inputs["End Coords"])
        b.link(end_x0, out_nod.inputs["End x0 (t)"])
        b.link(end_norm, out_nod.inputs["Metric Norm"])
        b.end_rebuild(self)

        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("integral_curve")
        except Exception:
            pass
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        col.prop(self, "causal_type", text="Causal")
        col.prop(self, "projection_mode", text="View")
        return None


# ---------------------------------------------------------------------------
# Node 4: DG Intrinsic Parallel Transport
# ---------------------------------------------------------------------------


class NODEBOOSTER_NG_GN_DGIntrinsicParallelTransport(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGIntrinsicParallelTransport"
    bl_label = "DG Intrinsic Parallel Transport"
    bl_description = (
        "沿 2D / 3D / 4D 内禀测地线同步自适应 RK4 求解矢量平行移动 W'^λ + Γ^λ_μν x'^μ W^ν = 0。\n"
        "• 支持 True Chart Components（真实度规投影尺缩）与 Normalized Visual Length（归一化视觉长度）切换；\n"
        "• 支持无挠与有挠联络、拖影展示、Metric Norm 守恒量实时输出与第一视角相机自动接管。"
    )
    bl_width_default = 280

    causal_type: bpy.props.EnumProperty(
        name="Causal Type",
        description="4D 时空物理因果类型",
        items=CAUSAL_TYPE_ITEMS,
        default="MANUAL",
        update=lambda self, ctx: self._build(),
    )
    projection_mode: bpy.props.EnumProperty(
        name="Projection Mode",
        description="内禀坐标与切矢量到 Blender 3D 视口的投影方式",
        items=PROJECTION_MODE_ITEMS,
        default="CARTESIAN",
        update=lambda self, ctx: self._build(),
    )
    vector_scale_mode: bpy.props.EnumProperty(
        name="Vector Scale Mode",
        description="推前切矢量箭头在视口中的长度比例模式",
        items=[
            (
                "TRUE_CHART",
                "True Chart Components",
                "严格按显示投影雅可比 dR(W) 尺度绘制（直观体现庞加莱圆盘靠近边界处欧氏表观尺子缩短）",
            ),
            (
                "NORMALIZED",
                "Normalized Visual Length",
                "固定屏幕箭头长度（仅由 Arrow Scale 控制），专注观察平行移动角度旋转与进动",
            ),
        ],
        default="TRUE_CHART",
        update=lambda self, ctx: self._build(),
    )

    def init(self, context):
        self.width = 280
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Intrinsic Parallel Transport"

    def _build(self):
        ng = self._ensure_tree("DGIntrinsicPT")
        b = GNBuilder(ng)
        b.begin_rebuild(self)

        b.add_output("Geometry", "NodeSocketGeometry")
        b.add_output("Position", "NodeSocketVector")
        b.add_output("Transported Vector", "NodeSocketVector", "经视口投影雅可比推前后的三维显示矢量 dR(W)")
        b.add_output("Intrinsic Vector", "NodeSocketVector", "内禀坐标分量 (W¹, W², W³)")
        b.add_output("Intrinsic w0", "NodeSocketFloat", "内禀第 0 分量 W⁰")
        b.add_output("Metric Norm", "NodeSocketFloat", "平行移动不变量 g_μν W^μ W^ν")
        b.add_output("Velocity Norm", "NodeSocketFloat", "测地线速度不变量 g_μν x'^μ x'^ν")
        b.add_output("Frame Rotation", "NodeSocketRotation")

        b.add_input("Connection", "NodeSocketClosure")
        b.add_input("Start x0 (t)", "NodeSocketFloat", default=0.0)
        b.add_input("Start Coords", "NodeSocketVector", default=(1.5707963, 0.0, 0.0))
        b.add_input("Geodesic dx0 (dt)", "NodeSocketFloat", default=1.0)
        b.add_input("Geodesic Velocity", "NodeSocketVector", default=(0.5, 1.0, 0.0))
        b.add_input("Initial Vector w0", "NodeSocketFloat", default=0.0)
        b.add_input("Initial Vector", "NodeSocketVector", default=(1.0, 0.0, 0.0))
        b.add_input("Lambda", "NodeSocketFloat", default=1.5)
        b.add_input("Steps", "NodeSocketInt", default=64, min_value=1, max_value=4000)
        b.add_input("Adaptive Substepping", "NodeSocketBool", default=True)
        b.add_input("Max Substeps", "NodeSocketInt", default=8, min_value=1, max_value=32)
        if self.projection_mode in {"SPACETIME_CARTESIAN", "SPACETIME_POLAR"}:
            b.add_input("Time Z Scale", "NodeSocketFloat", default=0.25)
        if self.projection_mode == "CUSTOM_CLOSURE":
            b.add_input("Projection Map", "NodeSocketClosure")
        b.add_input("Geometry", "NodeSocketGeometry", description="可选自定义箭头/标架几何体")
        b.add_input("Arrow Scale", "NodeSocketFloat", default=0.5, min_value=0.0)
        b.add_input("Show Initial Ghost", "NodeSocketBool", default=False)
        b.add_input("Show Trail", "NodeSocketBool", default=False)
        b.add_input("Trail Interval", "NodeSocketInt", default=8, min_value=1, max_value=256)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-760, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (820, 0))

        conn = in_nod.outputs["Connection"]
        t_scale = in_nod.outputs["Time Z Scale"] if "Time Z Scale" in in_nod.outputs else b.val(1.0)
        proj_closure = in_nod.outputs["Projection Map"] if "Projection Map" in in_nod.outputs else None
        scale_in = in_nod.outputs["Arrow Scale"]

        m0 = _eval_connection_metric(b, conn, in_nod.outputs["Start x0 (t)"], in_nod.outputs["Start Coords"])
        dim_sock = m0["Dim"]
        x0_init, x123_init = _mask_by_dim(b, dim_sock, in_nod.outputs["Start x0 (t)"], in_nod.outputs["Start Coords"])
        raw_v0, v123_init = _mask_by_dim(
            b, dim_sock, in_nod.outputs["Geodesic dx0 (dt)"], in_nod.outputs["Geodesic Velocity"]
        )
        w0_init, w123_init = _mask_by_dim(
            b, dim_sock, in_nod.outputs["Initial Vector w0"], in_nod.outputs["Initial Vector"]
        )
        m_masked = _eval_connection_metric(b, conn, x0_init, x123_init)
        v0_init = _solve_causal_dx0(b, m_masked, self.causal_type, raw_v0, v123_init)

        steps = b.math("MAXIMUM", in_nod.outputs["Steps"], 1.0)
        h = b.div(in_nod.outputs["Lambda"], steps)
        adapt_b = in_nod.outputs["Adaptive Substepping"]
        max_sub = in_nod.outputs["Max Substeps"]

        def_arrow = build_arrow_mesh(b, 0.03, 0.08, 0.25, 10, material=in_nod.outputs["Material"])
        has_geom = _geometry_has_data(b, in_nod.outputs["Geometry"])
        proto = b.switch("GEOMETRY", has_geom, def_arrow, in_nod.outputs["Geometry"])

        def instance_projected_vec(pos_3d, w_3d, v_3d, geom_proto):
            pt = b.new("GeometryNodePoints")
            pt.inputs["Count"].default_value = 1
            b.link(pos_3d, pt.inputs["Position"])

            bn = b.vcross(v_3d, w_3d)
            bn_small = b.compare("FLOAT", "LESS_THAN", b.vlen(bn), 1e-5)
            n_ref = b.switch("VECTOR", bn_small, b.vnorm(bn), (0.0, 0.0, 1.0))
            rot = b.axes_to_rotation(w_3d, n_ref, primary_axis="Z", secondary_axis="Y")

            w_len = b.vlen(w_3d)
            if self.vector_scale_mode == "NORMALIZED":
                nz = b.compare("FLOAT", "GREATER_THAN", w_len, 1e-12)
                s = b.switch("FLOAT", nz, 0.0, scale_in)
            else:
                s = b.mul(w_len, scale_in)

            inst = b.new("GeometryNodeInstanceOnPoints")
            b.link(pt.outputs["Points"], inst.inputs["Points"])
            b.link(geom_proto, inst.inputs["Instance"])
            b.link(rot, inst.inputs["Rotation"])
            b.link(b.comb_xyz(s, s, s), inst.inputs["Scale"])
            return inst.outputs["Instances"], rot, n_ref

        ri = b.new("GeometryNodeRepeatInput", "Intr PT In", (-320, 0))
        ro = b.new("GeometryNodeRepeatOutput", "Intr PT Out", (280, 0))
        b.pair_repeat(ri, ro)
        for stype, sname in (
            ("FLOAT", "X0"),
            ("VECTOR", "X123"),
            ("FLOAT", "V0"),
            ("VECTOR", "V123"),
            ("FLOAT", "W0"),
            ("VECTOR", "W123"),
        ):
            ro.repeat_items.new(stype, sname)

        b.link(steps, ri.inputs["Iterations"])
        b.link(x0_init, ri.inputs["X0"])
        b.link(x123_init, ri.inputs["X123"])
        b.link(v0_init, ri.inputs["V0"])
        b.link(v123_init, ri.inputs["V123"])
        b.link(w0_init, ri.inputs["W0"])
        b.link(w123_init, ri.inputs["W123"])

        cx0, cx123 = ri.outputs["X0"], ri.outputs["X123"]
        cv0, cv123 = ri.outputs["V0"], ri.outputs["V123"]
        cw0, cw123 = ri.outputs["W0"], ri.outputs["W123"]

        c_pos = _project_point(b, self.projection_mode, dim_sock, cx0, cx123, t_scale, proj_closure)
        c_w3d = _project_tangent(b, self.projection_mode, dim_sock, cx0, cx123, cw0, cw123, t_scale, proj_closure)
        c_v3d = _project_tangent(b, self.projection_mode, dim_sock, cx0, cx123, cv0, cv123, t_scale, proj_closure)

        trail_int = b.math("MAXIMUM", in_nod.outputs["Trail Interval"], 1.0)
        rem = b.math("MODULO", ri.outputs["Iteration"], trail_int)
        on_step = b.compare("FLOAT", "LESS_THAN", rem, 0.5)
        trail_inst, _, _ = instance_projected_vec(c_pos, c_w3d, c_v3d, proto)
        trail_mat = get_or_create_material("DG_PT_Trail", (0.75, 0.80, 0.95, 1.0), alpha=0.45)
        trail_inst = b.set_material(trail_inst, trail_mat)
        trail_next = b.switch(
            "GEOMETRY",
            b.math("MULTIPLY", in_nod.outputs["Show Trail"], on_step),
            ri.outputs["Geometry"],
            b.join(ri.outputs["Geometry"], trail_inst),
        )

        nx0, nx123, nv0, nv123, nw0, nw123 = _build_intrinsic_pt_macro_step(
            b, conn, cx0, cx123, cv0, cv123, cw0, cw123, h, adapt_b, max_sub
        )
        b.link(trail_next, ro.inputs["Geometry"])
        for sname, nval in (("X0", nx0), ("X123", nx123), ("V0", nv0), ("V123", nv123), ("W0", nw0), ("W123", nw123)):
            b.link(nval, ro.inputs[sname])

        # Final evaluation at Lambda
        fx0, fx123 = ro.outputs["X0"], ro.outputs["X123"]
        fv0, fv123 = ro.outputs["V0"], ro.outputs["V123"]
        fw0, fw123 = ro.outputs["W0"], ro.outputs["W123"]

        p_final = _project_point(b, self.projection_mode, dim_sock, fx0, fx123, t_scale, proj_closure)
        w_final = _project_tangent(b, self.projection_mode, dim_sock, fx0, fx123, fw0, fw123, t_scale, proj_closure)
        v_final = _project_tangent(b, self.projection_mode, dim_sock, fx0, fx123, fv0, fv123, t_scale, proj_closure)

        m_end = _eval_connection_metric(b, conn, fx0, fx123)
        w_norm_inv = _metric_inner_product(b, m_end, fw0, fw123, fw0, fw123)
        v_norm_inv = _metric_inner_product(b, m_end, fv0, fv123, fv0, fv123)

        moved_geom, frame_rot, n_final = instance_projected_vec(p_final, w_final, v_final, proto)

        # Optional initial ghost at Lambda = 0
        p_0 = _project_point(b, self.projection_mode, dim_sock, x0_init, x123_init, t_scale, proj_closure)
        w_0 = _project_tangent(
            b, self.projection_mode, dim_sock, x0_init, x123_init, w0_init, w123_init, t_scale, proj_closure
        )
        v_0 = _project_tangent(
            b, self.projection_mode, dim_sock, x0_init, x123_init, v0_init, v123_init, t_scale, proj_closure
        )
        ghost_geom, _, _ = instance_projected_vec(p_0, w_0, v_0, proto)
        ghost_mat = get_or_create_material("DG_Ghost_Transparent", (0.75, 0.75, 0.85, 1.0), alpha=0.35)
        ghost_geom = b.set_material(ghost_geom, ghost_mat)

        out_geom = b.join(moved_geom, ro.outputs["Geometry"])
        out_geom = b.switch("GEOMETRY", in_nod.outputs["Show Initial Ghost"], out_geom, b.join(out_geom, ghost_geom))

        # Camera-rig attributes for first-person / third-person follow
        for attr_name, data_type, val_sock in (
            ("_dg_cam_valid", "BOOLEAN", True),
            ("_dg_cam_pos", "FLOAT_VECTOR", p_final),
            ("_dg_cam_tan", "FLOAT_VECTOR", b.vnorm(v_final)),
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
        b.link(fw123, out_nod.inputs["Intrinsic Vector"])
        b.link(fw0, out_nod.inputs["Intrinsic w0"])
        b.link(w_norm_inv, out_nod.inputs["Metric Norm"])
        b.link(v_norm_inv, out_nod.inputs["Velocity Norm"])
        b.link(frame_rot, out_nod.inputs["Frame Rotation"])
        b.end_rebuild(self)

        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_dg_default_material("active_vector")
        except Exception:
            pass
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        col.prop(self, "causal_type", text="Causal")
        col.prop(self, "projection_mode", text="View")
        col.prop(self, "vector_scale_mode", text="Scale")
        return None


# ---------------------------------------------------------------------------
# Node 5: DG Metric Indicatrix / Light Cones (Tissot Ellipses & 4D Null Cones)
# ---------------------------------------------------------------------------


def _make_2d_sample_points(b: GNBuilder, min1, max1, cnt1, min2, max2, cnt2):
    """Build a Count1 x Count2 sample point cloud over [Min 1, Max 1] x [Min 2, Max 2]."""
    n1 = b.math("MAXIMUM", cnt1, 1.0)
    n2 = b.math("MAXIMUM", cnt2, 1.0)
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

    inst = b.new("GeometryNodeInstanceOnPoints")
    b.link(l2.outputs["Mesh"], inst.inputs["Points"])
    b.link(l1.outputs["Mesh"], inst.inputs["Instance"])
    real = b.new("GeometryNodeRealizeInstances")
    b.link(inst.outputs["Instances"], real.inputs["Geometry"])
    m2p = b.new("GeometryNodeMeshToPoints")
    b.link(real.outputs["Geometry"], m2p.inputs["Mesh"])

    ux, uy, _ = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
    c1 = b.add(min1, b.mul(ux, b.sub(max1, min1)))
    c2 = b.add(min2, b.mul(uy, b.sub(max2, min2)))
    setp = b.new("GeometryNodeSetPosition")
    b.link(m2p.outputs["Points"], setp.inputs["Geometry"])
    b.link(b.comb_xyz(c1, c2, 0.0), setp.inputs["Position"])
    return setp.outputs["Geometry"]


def _solve_2x2_cholesky_axes(b: GNBuilder, E, F, H, rhs_radius):
    """Given positive-definite 2x2 metric [[E, F], [F, H]], return (a1_x, a2_x, a2_y, valid_bool)
    such that (dx1, dx2) = cos(alpha)*(a1_x, 0) + sin(alpha)*(a2_x, a2_y) satisfies
    E dx1^2 + 2 F dx1 dx2 + H dx2^2 == rhs_radius^2.
    """
    det = b.sub(b.mul(E, H), b.mul(F, F))
    valid = b.math(
        "MULTIPLY",
        b.compare("FLOAT", "GREATER_THAN", E, 1e-8),
        b.compare("FLOAT", "GREATER_THAN", det, 1e-10),
    )
    safe_E = b.math("MAXIMUM", E, 1e-8)
    safe_det = b.math("MAXIMUM", det, 1e-10)
    sqrt_E = b.math("SQRT", safe_E)
    sqrt_det = b.math("SQRT", safe_det)

    a1_x = b.switch("FLOAT", valid, 0.0, b.div(rhs_radius, sqrt_E))
    a2_x = b.switch("FLOAT", valid, 0.0, b.div(b.mul(rhs_radius, b.mul(F, -1.0)), b.mul(sqrt_E, sqrt_det)))
    a2_y = b.switch("FLOAT", valid, 0.0, b.div(b.mul(rhs_radius, sqrt_E), sqrt_det))
    return a1_x, a2_x, a2_y, valid


class NODEBOOSTER_NG_GN_DGMetricIndicatrix(DGCustomGroupBase):
    bl_idname = "GeometryNodeDGMetricIndicatrix"
    bl_label = "DG Metric Indicatrix / Light Cones"
    bl_description = (
        "在采样网格点上直观可视化内禀度规几何结构：\n"
        "• 2D Metric Indicatrix (Tissot)：绘制满足 g_ij dx^i dx^j = ε² 的度规单位圆变形椭圆场（展现球面极点拉伸与庞加莱圆盘边界收缩）；\n"
        "• 4D Local Light Cones：在 2+1 时空切片上绘制满足 g_μν dx^μ dx^ν = 0 的局部光锥场（展现黑洞视界附近光锥倾倒与收窄）。"
    )
    bl_width_default = 285

    glyph_mode: bpy.props.EnumProperty(
        name="Glyph Mode",
        description="度规可视化图元模式",
        items=[
            ("INDICATRIX_2D", "2D Metric Indicatrix (Tissot)", "二维黎曼度规单位圆（Tissot 变形指示椭圆场）"),
            ("LIGHT_CONE_4D", "4D Local Light Cones (ds² = 0)", "四维洛伦兹时空 2+1 局部光锥场"),
        ],
        default="INDICATRIX_2D",
        update=lambda self, ctx: self._build(),
    )
    slice_axes: bpy.props.EnumProperty(
        name="Spacetime Slice",
        description="4D 光锥场在三维视口中的 2+1 切片坐标系",
        items=[
            ("R_PHI", "Equatorial (r, φ, t) at θ", "球对称赤道极坐标平面 (r cosφ, r sinφ) + 竖直时间 t（黑洞视界推荐）"),
            ("X1_X2", "Cartesian Slice (x¹, x², t)", "笛卡尔空间平面 (x¹, x²) + 竖直时间 t"),
        ],
        default="R_PHI",
        update=lambda self, ctx: self._build(),
    )

    def init(self, context):
        self.width = 285
        self._build()
        return None

    def draw_label(self):
        return self.label or "DG Metric Indicatrix / Light Cones"

    def _default_grid_bounds(self):
        if self.glyph_mode == "LIGHT_CONE_4D" and self.slice_axes == "R_PHI":
            # Span across rs=1.0 horizon (from r=0.6 inside horizon to r=2.6 outside) at 6 azimuth angles
            return (0.6, 2.6, 6, 0.0, 5.2359878, 6)
        if self.glyph_mode == "LIGHT_CONE_4D":
            return (-2.0, 2.0, 5, -2.0, 2.0, 5)
        return (-0.75, 0.75, 7, -0.75, 0.75, 7)

    def _build(self):
        ng = self._ensure_tree("DGMetricGlyphs")
        b = GNBuilder(ng)
        d1_min, d1_max, d1_cnt, d2_min, d2_max, d2_cnt = self._default_grid_bounds()

        b.begin_rebuild(self)
        b.add_output("Geometry", "NodeSocketGeometry")
        b.add_output("Sample Points", "NodeSocketGeometry")

        b.add_input("Connection", "NodeSocketClosure")
        b.add_input("Sample Points", "NodeSocketGeometry", description="可选外部采样点（未连时使用下方网格范围自动生成）")
        b.add_input("Min 1", "NodeSocketFloat", default=d1_min)
        b.add_input("Max 1", "NodeSocketFloat", default=d1_max)
        b.add_input("Count 1", "NodeSocketInt", default=d1_cnt, min_value=1, max_value=64)
        b.add_input("Min 2", "NodeSocketFloat", default=d2_min)
        b.add_input("Max 2", "NodeSocketFloat", default=d2_max)
        b.add_input("Count 2", "NodeSocketInt", default=d2_cnt, min_value=1, max_value=64)

        if self.glyph_mode == "LIGHT_CONE_4D":
            b.add_input("Slice t (x0)", "NodeSocketFloat", default=0.0)
            b.add_input("Fixed Coord (θ / x³)", "NodeSocketFloat", default=1.5707963)
            b.add_input("Time Z Scale", "NodeSocketFloat", default=1.0)
            b.add_input("Show Past Cone", "NodeSocketBool", default=False)
            b.add_input("Normalize Cone Size", "NodeSocketBool", default=True)

        b.add_input("Glyph Scale", "NodeSocketFloat", default=0.16, min_value=0.001)
        b.add_input("Resolution", "NodeSocketInt", default=28, min_value=6, max_value=128)
        if self.glyph_mode == "INDICATRIX_2D":
            b.add_input("Line Radius", "NodeSocketFloat", default=0.006, min_value=0.0002)
            b.add_input("Max Stretch Clamp", "NodeSocketFloat", default=4.0, min_value=0.1)
        b.add_input("Material", "NodeSocketMaterial")

        in_nod = b.new("NodeGroupInput", "Group Input", (-740, 0))
        out_nod = b.new("NodeGroupOutput", "Group Output", (760, 0))

        conn = in_nod.outputs["Connection"]
        eps = in_nod.outputs["Glyph Scale"]

        auto_pts = _make_2d_sample_points(
            b,
            in_nod.outputs["Min 1"],
            in_nod.outputs["Max 1"],
            in_nod.outputs["Count 1"],
            in_nod.outputs["Min 2"],
            in_nod.outputs["Max 2"],
            in_nod.outputs["Count 2"],
        )
        has_ext = _geometry_has_data(b, in_nod.outputs["Sample Points"])
        base_pts = b.switch("GEOMETRY", has_ext, auto_pts, in_nod.outputs["Sample Points"])

        if self.glyph_mode == "INDICATRIX_2D":
            px, py, _ = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
            x123 = b.comb_xyz(px, py, 0.0)
            m_info = _eval_connection_metric(b, conn, 0.0, x123)
            g11, g22, _ = b.sep_xyz(m_info["g_diag"])
            g12, _, _ = b.sep_xyz(m_info["g_off"])

            a1_x, a2_x, a2_y, valid = _solve_2x2_cholesky_axes(b, g11, g12, g22, eps)
            max_len = b.mul(eps, in_nod.outputs["Max Stretch Clamp"])

            def _clamp_vec(vx, vy):
                v = b.comb_xyz(vx, vy, 0.0)
                vl = b.vlen(v)
                too_long = b.compare("FLOAT", "GREATER_THAN", vl, max_len)
                return b.switch("VECTOR", too_long, v, b.vscale(b.vnorm(v), max_len))

            e1_vec = _clamp_vec(a1_x, 0.0)
            e2_vec = _clamp_vec(a2_x, a2_y)

            pts_attr = base_pts
            for aname, aval in (("_dg_ind_c", x123), ("_dg_ind_e1", e1_vec), ("_dg_ind_e2", e2_vec)):
                st = b.new("GeometryNodeStoreNamedAttribute")
                st.data_type = "FLOAT_VECTOR"
                st.domain = "POINT"
                b.link(pts_attr, st.inputs["Geometry"])
                st.inputs["Name"].default_value = aname
                b.link(aval, st.inputs["Value"])
                pts_attr = st.outputs["Geometry"]

            ring = b.new("GeometryNodeCurvePrimitiveCircle")
            b.link(in_nod.outputs["Resolution"], ring.inputs["Resolution"])
            ring.inputs["Radius"].default_value = 1.0

            inst = b.new("GeometryNodeInstanceOnPoints")
            b.link(pts_attr, inst.inputs["Points"])
            b.link(ring.outputs["Curve"], inst.inputs["Instance"])
            real = b.new("GeometryNodeRealizeInstances")
            b.link(inst.outputs["Instances"], real.inputs["Geometry"])

            cx, cy, _ = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
            rc = b.new("GeometryNodeInputNamedAttribute")
            rc.data_type = "FLOAT_VECTOR"
            rc.inputs["Name"].default_value = "_dg_ind_c"
            re1 = b.new("GeometryNodeInputNamedAttribute")
            re1.data_type = "FLOAT_VECTOR"
            re1.inputs["Name"].default_value = "_dg_ind_e1"
            re2 = b.new("GeometryNodeInputNamedAttribute")
            re2.data_type = "FLOAT_VECTOR"
            re2.inputs["Name"].default_value = "_dg_ind_e2"

            ell_pos = b.vadd(
                rc.outputs["Attribute"],
                b.vadd(b.vscale(re1.outputs["Attribute"], cx), b.vscale(re2.outputs["Attribute"], cy)),
            )
            setp = b.new("GeometryNodeSetPosition")
            b.link(real.outputs["Geometry"], setp.inputs["Geometry"])
            b.link(ell_pos, setp.inputs["Position"])

            glyph_mesh = b.curve_to_mesh(setp.outputs["Geometry"], in_nod.outputs["Line Radius"], 6, fill_caps=False)
            glyph_mesh = b.set_material(glyph_mesh, in_nod.outputs["Material"])
            out_pts = base_pts
        else:
            # 4D Local Light Cones on 2+1 slice
            s1, s2, _ = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
            t0 = in_nod.outputs["Slice t (x0)"]
            fixed_c = in_nod.outputs["Fixed Coord (θ / x³)"]
            t_scale = in_nod.outputs["Time Z Scale"]

            if self.slice_axes == "R_PHI":
                # (t, r=s1, theta=fixed_c, phi=s2) -> slice coordinates (a=1 [r], b=3 [phi])
                x123 = b.comb_xyz(s1, fixed_c, s2)
                m_info = _eval_connection_metric(b, conn, t0, x123)
                g00 = m_info["g00"]
                g01, _, g03 = b.sep_xyz(m_info["g0i"])
                g11, _, g33 = b.sep_xyz(m_info["g_diag"])
                _, g13, _ = b.sep_xyz(m_info["g_off"])
                g0a, g0b, gaa, gab, gbb = g01, g03, g11, g13, g33

                rho = b.mul(s1, b.math("SINE", fixed_c))
                cp, sp = b.math("COSINE", s2), b.math("SINE", s2)
                center_3d = b.comb_xyz(b.mul(rho, cp), b.mul(rho, sp), b.mul(t0, t_scale))
                # Jacobian basis vectors for (dt, dr, dphi) -> 3D viewport
                st_th = b.math("SINE", fixed_c)
                vec_t = b.comb_xyz(0.0, 0.0, t_scale)
                vec_a = b.comb_xyz(b.mul(st_th, cp), b.mul(st_th, sp), 0.0)
                vec_b = b.comb_xyz(b.mul(rho, b.mul(sp, -1.0)), b.mul(rho, cp), 0.0)
            else:
                # (t, x1=s1, x2=s2, x3=fixed_c) -> slice coordinates (a=1, b=2)
                x123 = b.comb_xyz(s1, s2, fixed_c)
                m_info = _eval_connection_metric(b, conn, t0, x123)
                g00 = m_info["g00"]
                g01, g02, _ = b.sep_xyz(m_info["g0i"])
                g11, g22, _ = b.sep_xyz(m_info["g_diag"])
                g12, _, _ = b.sep_xyz(m_info["g_off"])
                g0a, g0b, gaa, gab, gbb = g01, g02, g11, g12, g22

                center_3d = b.comb_xyz(s1, s2, b.mul(t0, t_scale))
                vec_t = b.comb_xyz(0.0, 0.0, t_scale)
                vec_a = b.vec_const(1.0, 0.0, 0.0)
                vec_b = b.vec_const(0.0, 1.0, 0.0)

            # Branch 1 (Standard / EF / Kerr everywhere G_spatial is positive-definite): fix dt = +1
            det_g2 = b.math("MAXIMUM", b.sub(b.mul(gaa, gbb), b.mul(gab, gab)), 1e-10)
            ca_shift = b.div(b.sub(b.mul(gab, g0b), b.mul(gbb, g0a)), det_g2)
            cb_shift = b.div(b.sub(b.mul(gab, g0a), b.mul(gaa, g0b)), det_g2)
            r2_std = b.math(
                "MAXIMUM",
                b.sub(b.mul(-1.0, b.add(b.mul(g0a, ca_shift), b.mul(g0b, cb_shift))), g00),
                0.0,
            )
            u1_a, u2_a, u2_b, _ = _solve_2x2_cholesky_axes(b, gaa, gab, gbb, b.math("SQRT", r2_std))
            axis_std = b.vadd(vec_t, b.vadd(b.vscale(vec_a, ca_shift), b.vscale(vec_b, cb_shift)))
            rim1_std = b.vscale(vec_a, u1_a)
            rim2_std = b.vadd(b.vscale(vec_a, u2_a), b.vscale(vec_b, u2_b))

            # Branch 2 (Diagonal Schwarzschild inside horizon r < rs where g00 > 0 and g_rr < 0): fix da = -1 (inward)
            flipped = b.math(
                "MULTIPLY",
                b.compare("FLOAT", "LESS_THAN", gaa, 0.0),
                b.compare("FLOAT", "GREATER_THAN", g00, 0.0),
            )
            det_f2 = b.math("MAXIMUM", b.sub(b.mul(g00, gbb), b.mul(g0b, g0b)), 1e-10)
            # With da = -1: [dt, db] G_f [dt, db]^T - 2 [g0a, gab].[dt, db] + gaa = 0 -> shift = +G_f^{-1}[g0a, gab]
            ct_flp = b.div(b.sub(b.mul(gbb, g0a), b.mul(g0b, gab)), det_f2)
            cb_flp = b.div(b.sub(b.mul(g00, gab), b.mul(g0b, g0a)), det_f2)
            r2_flp = b.math(
                "MAXIMUM",
                b.sub(b.add(b.mul(g0a, ct_flp), b.mul(gab, cb_flp)), gaa),
                0.0,
            )
            f1_t, f2_t, f2_b, _ = _solve_2x2_cholesky_axes(b, g00, g0b, gbb, b.math("SQRT", r2_flp))
            axis_flp = b.vadd(b.vscale(vec_a, -1.0), b.vadd(b.vscale(vec_t, ct_flp), b.vscale(vec_b, cb_flp)))
            rim1_flp = b.vscale(vec_t, f1_t)
            rim2_flp = b.vadd(b.vscale(vec_t, f2_t), b.vscale(vec_b, f2_b))

            axis_3d = b.switch("VECTOR", flipped, axis_std, axis_flp)
            rim1_3d = b.switch("VECTOR", flipped, rim1_std, rim1_flp)
            rim2_3d = b.switch("VECTOR", flipped, rim2_std, rim2_flp)

            # Scale cone envelope to Glyph Scale (either normalized envelope or true dt = eps)
            env_mag = b.math(
                "SQRT",
                b.math("MAXIMUM", b.add(b.vdot(axis_3d, axis_3d), b.add(b.vdot(rim1_3d, rim1_3d), b.vdot(rim2_3d, rim2_3d))), 1e-10),
            )
            norm_fac = b.div(eps, env_mag)
            cone_fac = b.switch("FLOAT", in_nod.outputs["Normalize Cone Size"], eps, norm_fac)
            axis_s = b.vscale(axis_3d, cone_fac)
            rim1_s = b.vscale(rim1_3d, cone_fac)
            rim2_s = b.vscale(rim2_3d, cone_fac)

            # Position output sample points in 3D slice space
            sp_set = b.new("GeometryNodeSetPosition")
            b.link(base_pts, sp_set.inputs["Geometry"])
            b.link(center_3d, sp_set.inputs["Position"])
            out_pts = sp_set.outputs["Geometry"]

            pts_attr = out_pts
            for aname, aval in (
                ("_dg_lc_c", center_3d),
                ("_dg_lc_ax", axis_s),
                ("_dg_lc_r1", rim1_s),
                ("_dg_lc_r2", rim2_s),
            ):
                st = b.new("GeometryNodeStoreNamedAttribute")
                st.data_type = "FLOAT_VECTOR"
                st.domain = "POINT"
                b.link(pts_attr, st.inputs["Geometry"])
                st.inputs["Name"].default_value = aname
                b.link(aval, st.inputs["Value"])
                pts_attr = st.outputs["Geometry"]

            # Unit open cone with apex at (0,0,0) and unit circle rim at Z = 1
            cone_proto = b.new("GeometryNodeMeshCone")
            b.link(in_nod.outputs["Resolution"], cone_proto.inputs["Vertices"])
            cone_proto.inputs["Radius Bottom"].default_value = 0.0
            cone_proto.inputs["Radius Top"].default_value = 1.0
            cone_proto.inputs["Depth"].default_value = 1.0
            if hasattr(cone_proto, "fill_type"):
                cone_proto.fill_type = "NONE"
            elif "Fill Type" in cone_proto.inputs:
                cone_proto.inputs["Fill Type"].default_value = "NONE"

            def _build_deformed_cones(sign_val: float):
                inst_c = b.new("GeometryNodeInstanceOnPoints")
                b.link(pts_attr, inst_c.inputs["Points"])
                b.link(cone_proto.outputs["Mesh"], inst_c.inputs["Instance"])
                real_c = b.new("GeometryNodeRealizeInstances")
                b.link(inst_c.outputs["Instances"], real_c.inputs["Geometry"])

                vx, vy, vz = b.sep_xyz(b.new("GeometryNodeInputPosition").outputs["Position"])
                rc = b.new("GeometryNodeInputNamedAttribute")
                rc.data_type = "FLOAT_VECTOR"
                rc.inputs["Name"].default_value = "_dg_lc_c"
                rax = b.new("GeometryNodeInputNamedAttribute")
                rax.data_type = "FLOAT_VECTOR"
                rax.inputs["Name"].default_value = "_dg_lc_ax"
                rr1 = b.new("GeometryNodeInputNamedAttribute")
                rr1.data_type = "FLOAT_VECTOR"
                rr1.inputs["Name"].default_value = "_dg_lc_r1"
                rr2 = b.new("GeometryNodeInputNamedAttribute")
                rr2.data_type = "FLOAT_VECTOR"
                rr2.inputs["Name"].default_value = "_dg_lc_r2"

                ray = b.vadd(
                    b.vscale(rax.outputs["Attribute"], vz),
                    b.vadd(b.vscale(rr1.outputs["Attribute"], vx), b.vscale(rr2.outputs["Attribute"], vy)),
                )
                if sign_val < 0.0:
                    ray = b.vscale(ray, -1.0)
                wpos = b.vadd(rc.outputs["Attribute"], ray)
                sp_c = b.new("GeometryNodeSetPosition")
                b.link(real_c.outputs["Geometry"], sp_c.inputs["Geometry"])
                b.link(wpos, sp_c.inputs["Position"])
                return sp_c.outputs["Geometry"]

            fut_cones = _build_deformed_cones(1.0)
            past_cones = _build_deformed_cones(-1.0)
            both_cones = b.join(fut_cones, past_cones)
            glyph_mesh = b.switch("GEOMETRY", in_nod.outputs["Show Past Cone"], fut_cones, both_cones)
            glyph_mesh = b.set_material(glyph_mesh, in_nod.outputs["Material"])

        b.link(glyph_mesh, out_nod.inputs["Geometry"])
        b.link(out_pts, out_nod.inputs["Sample Points"])
        b.end_rebuild(self)

        try:
            if self.inputs["Material"].default_value is None:
                self.inputs["Material"].default_value = get_or_create_emission_transparent_material(
                    "DG_Mat_LightCone", (1.0, 0.78, 0.18, 1.0), strength=1.1, mix_factor=0.28
                )
        except Exception:
            pass
        return None

    def draw_buttons(self, context, layout):
        col = layout.column(align=True)
        col.prop(self, "glyph_mode", text="")
        if self.glyph_mode == "LIGHT_CONE_4D":
            col.prop(self, "slice_axes", text="Slice")
        return None


MODULE4_CLASSES = (
    DGChristoffelItem,
    DG_OT_ChristoffelItemAdd,
    DG_OT_ChristoffelItemRemove,
    NODEBOOSTER_NG_GN_DGIntrinsicMetric,
    NODEBOOSTER_NG_GN_DGCustomChristoffel,
    NODEBOOSTER_NG_GN_DGIntrinsicGeodesic,
    NODEBOOSTER_NG_GN_DGIntrinsicParallelTransport,
    NODEBOOSTER_NG_GN_DGMetricIndicatrix,
)
