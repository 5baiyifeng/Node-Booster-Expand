# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Top-level Add -> Differential Geometry menu in Geometry Nodes."""

from __future__ import annotations

import bpy


_DG_MENU_SECTIONS = (
    (
        "Vector Field & Flow",
        (
            ("GeometryNodeDGFormulaVectorField", "DG Formula Vector Field"),
            ("GeometryNodeDGArrowPrototype", "DG Arrow Prototype"),
            ("GeometryNodeDGOrthogonalTriad", "DG Orthogonal Triad"),
            ("GeometryNodeDGColoredCube", "DG Colored Cube"),
            ("GeometryNodeDGVectorField", "DG Vector Field"),
            ("GeometryNodeDGIntegralCurve", "DG Integral Curve"),
            ("GeometryNodeDGVectorFlowTransport", "DG Vector Flow Transport"),
        ),
    ),
    (
        "2D Manifold & Geodesics",
        (
            ("GeometryNodeDGFormula2DSurface", "DG Formula 2D Surface"),
            ("GeometryNodeDG2DManifoldSurface", "DG 2D Manifold Surface"),
            ("GeometryNodeDG2DGeodesic", "DG 2D Geodesic"),
            ("GeometryNodeDGGeodesicParallelTransport", "DG Geodesic Parallel Transport"),
        ),
    ),
    (
        "Intrinsic Metric & Spacetime",
        (
            ("GeometryNodeDGIntrinsicMetric", "DG Intrinsic Metric"),
            ("GeometryNodeDGCustomChristoffel", "DG Custom Christoffel"),
            ("GeometryNodeDGIntrinsicGeodesic", "DG Intrinsic Geodesic"),
            ("GeometryNodeDGIntrinsicParallelTransport", "DG Intrinsic Parallel Transport"),
            ("GeometryNodeDGMetricIndicatrix", "DG Metric Indicatrix / Light Cones"),
        ),
    ),
    (
        "Coordinate Systems & Globals",
        (
            ("GeometryNodeDGCoordinateSystem", "DG Coordinate System & Lines"),
            ("GeometryNodeDGGlobalSet", "DG Global Set"),
            ("GeometryNodeDGGlobalGet", "DG Global Get"),
        ),
    ),
)


class NODE_MT_dg_root(bpy.types.Menu):
    bl_idname = "NODE_MT_dg_root"
    bl_label = "Differential Geometry"

    def draw(self, context):
        layout = self.layout
        for sec_idx, (sec_label, entries) in enumerate(_DG_MENU_SECTIONS):
            if sec_idx > 0:
                layout.separator()
            layout.label(text=sec_label)
            for idname, label in entries:
                op = layout.operator("node.add_node", text=label)
                op.type = idname
                op.use_transform = True


def _draw_dg_add_menu(self, context):
    try:
        if context.space_data.tree_type != "GeometryNodeTree":
            return
    except Exception:
        return
    self.layout.menu(NODE_MT_dg_root.bl_idname, text="Differential Geometry")


def register_menus():
    bpy.utils.register_class(NODE_MT_dg_root)
    bpy.types.NODE_MT_add.append(_draw_dg_add_menu)


def unregister_menus():
    try:
        bpy.types.NODE_MT_add.remove(_draw_dg_add_menu)
    except Exception:
        pass
    try:
        bpy.utils.unregister_class(NODE_MT_dg_root)
    except Exception:
        pass
