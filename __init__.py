# SPDX-FileCopyrightText: 2026 LaTeX to Expression contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Node-Booster-Expand — a companion extension for Node-Booster.

This add-on is intentionally a *guest*: it never edits Node-Booster's files.
While enabled it adds ``latex`` and ``parameter`` inputs to the two
Geometry-Nodes expression nodes, and removes them again when disabled or
uninstalled.
"""

from __future__ import annotations

import sys

import bpy

bl_info = {
    "name": "Node-Booster-Expand",
    "author": "5baiyifeng",
    "version": (2, 0, 0),
    "blender": (4, 2, 0),
    "location": "Node Editor > Add > NodeBooster > Expressions",
    "description": "Convert LaTeX math into Node-Booster expressions and bundle parameters for Expression nodes",
    "warning": "Requires Node-Booster 2.0+ (install and enable it first)",
    "doc_url": "https://github.com/5baiyifeng/Node-Booster-Expand",
    "category": "Node",
}


def _remove_our_modules():
    package = __package__
    if not package:
        return
    for name in list(sys.modules.keys()):
        if name == package or name.startswith(package + "."):
            try:
                del sys.modules[name]
            except Exception:
                pass


def register():
    from . import bridge

    if not bridge.reference_available():
        raise RuntimeError(bridge.MISSING_REFERENCE_MESSAGE)

    bridge.ensure_reference_ready()

    from .dg_camera import register_camera
    from .dg_coordinates import MODULE3_CLASSES
    from .dg_geodesic import MODULE2_CLASSES
    from .dg_globals import GLOBALS_CLASSES
    from .dg_intrinsic import MODULE4_CLASSES
    from .dg_menus import register_menus
    from .dg_vector_field import MODULE1_CLASSES
    from .i18n import register_i18n
    from .node import (
        NODEBOOSTER_NG_GN_LaTeXExpression,
        NODEBOOSTER_NG_GN_Parameter,
        NODEBOOSTER_OT_ParameterAdd,
        NODEBOOSTER_OT_ParameterRemove,
        NODEBOOSTER_PG_ParameterItem,
    )

    classes = (
        NODEBOOSTER_PG_ParameterItem,
        NODEBOOSTER_OT_ParameterAdd,
        NODEBOOSTER_OT_ParameterRemove,
        NODEBOOSTER_NG_GN_LaTeXExpression,
        NODEBOOSTER_NG_GN_Parameter,
        *MODULE1_CLASSES,
        *MODULE2_CLASSES,
        *MODULE3_CLASSES,
        *MODULE4_CLASSES,
        *GLOBALS_CLASSES,
    )
    registered = []
    try:
        for cls in classes:
            bpy.utils.register_class(cls)
            registered.append(cls)
        bridge.register(NODEBOOSTER_NG_GN_LaTeXExpression, NODEBOOSTER_NG_GN_Parameter)
        register_menus()
        register_camera()
        register_i18n()
    except Exception:
        try:
            from .dg_camera import unregister_camera
            from .dg_menus import unregister_menus
            from .i18n import unregister_i18n

            unregister_i18n()
            unregister_camera()
            unregister_menus()
        except Exception:
            pass
        try:
            bridge.unregister()
        except Exception:
            pass
        for cls in reversed(registered):
            try:
                bpy.utils.unregister_class(cls)
            except Exception:
                pass
        raise

    return None


def unregister():
    from . import bridge

    try:
        from .dg_camera import unregister_camera
        from .dg_menus import unregister_menus
        from .i18n import unregister_i18n

        unregister_i18n()
        unregister_camera()
        unregister_menus()
    except Exception:
        pass
    try:
        bridge.unregister()
    finally:
        try:
            from .dg_coordinates import MODULE3_CLASSES
            from .dg_geodesic import MODULE2_CLASSES
            from .dg_globals import GLOBALS_CLASSES
            from .dg_intrinsic import MODULE4_CLASSES
            from .dg_vector_field import MODULE1_CLASSES
            from .node import (
                NODEBOOSTER_NG_GN_LaTeXExpression,
                NODEBOOSTER_NG_GN_Parameter,
                NODEBOOSTER_OT_ParameterAdd,
                NODEBOOSTER_OT_ParameterRemove,
                NODEBOOSTER_PG_ParameterItem,
            )

            for cls in (
                *reversed(GLOBALS_CLASSES),
                *reversed(MODULE4_CLASSES),
                *reversed(MODULE3_CLASSES),
                *reversed(MODULE2_CLASSES),
                *reversed(MODULE1_CLASSES),
                NODEBOOSTER_NG_GN_Parameter,
                NODEBOOSTER_NG_GN_LaTeXExpression,
                NODEBOOSTER_OT_ParameterRemove,
                NODEBOOSTER_OT_ParameterAdd,
                NODEBOOSTER_PG_ParameterItem,
            ):
                try:
                    bpy.utils.unregister_class(cls)
                except Exception:
                    pass
        except Exception:
            pass

    _remove_our_modules()
    return None
