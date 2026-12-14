# SPDX-FileCopyrightText: 2026 5baiyifeng
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""First-person & Third-person Camera Binding, Pure Black World utility,
and Render Output Auto-Increment protection for Differential Geometry scenes.
"""

from __future__ import annotations

import os
import re

import bpy
from mathutils import Matrix, Vector


_UPDATING_CAM = False


# ---------------------------------------------------------------------------
# Camera frame extraction (Join-Geometry-order independent via _dg_cam_valid)
# ---------------------------------------------------------------------------


def _find_valid_index(data) -> int | None:
    if data is None or not hasattr(data, "attributes"):
        return None
    valid_attr = data.attributes.get("_dg_cam_valid")
    if valid_attr is not None and len(valid_attr.data) > 0:
        for i, item in enumerate(valid_attr.data):
            if getattr(item, "value", False):
                return i
        return None
    # Backwards-compatible fallback when _dg_cam_valid is absent
    pos_attr = data.attributes.get("_dg_cam_pos")
    if pos_attr is not None and len(pos_attr.data) > 0:
        return 0
    return None


def _read_vec_attr_at(data, name: str, idx: int):
    if data is None or not hasattr(data, "attributes"):
        return None
    attr = data.attributes.get(name)
    if attr is None or idx >= len(attr.data):
        return None
    try:
        return Vector(attr.data[idx].vector)
    except Exception:
        return None


def _read_camera_frame_from_object(target_obj, depsgraph):
    """Extract (_dg_cam_pos, _dg_cam_tan, _dg_cam_e1, _dg_cam_e2) from evaluated geometry."""

    eval_obj = target_obj.evaluated_get(depsgraph)
    data = getattr(eval_obj, "data", None)
    idx = _find_valid_index(data)
    if idx is not None:
        pos = _read_vec_attr_at(data, "_dg_cam_pos", idx)
        if pos is not None:
            return (
                pos,
                _read_vec_attr_at(data, "_dg_cam_tan", idx),
                _read_vec_attr_at(data, "_dg_cam_e1", idx),
                _read_vec_attr_at(data, "_dg_cam_e2", idx),
            )

    # Fallback: check instanced geometry in depsgraph
    for inst in depsgraph.object_instances:
        if inst.is_instance and inst.parent == eval_obj:
            idata = getattr(inst.object, "data", None)
            idx = _find_valid_index(idata)
            if idx is not None:
                pos = _read_vec_attr_at(idata, "_dg_cam_pos", idx)
                if pos is not None:
                    return (
                        pos,
                        _read_vec_attr_at(idata, "_dg_cam_tan", idx),
                        _read_vec_attr_at(idata, "_dg_cam_e1", idx),
                        _read_vec_attr_at(idata, "_dg_cam_e2", idx),
                    )
    return None, None, None, None


def _build_camera_matrix(pos: Vector, tan: Vector | None, e1: Vector | None, e2: Vector | None, mode: str) -> Matrix:
    """Build a right-handed Blender camera matrix (camera looks along -Z, +Y is up)."""

    if mode == "TANGENT" and tan is not None and tan.length > 1e-6:
        forward = tan.normalized()
        up_hint = e2.normalized() if (e2 is not None and e2.length > 1e-6) else Vector((0.0, 0.0, 1.0))
        if abs(forward.dot(up_hint)) > 0.99:
            up_hint = Vector((0.0, 0.0, 1.0)) if abs(forward.z) < 0.95 else Vector((0.0, 1.0, 0.0))
        right = forward.cross(up_hint).normalized()
        up = right.cross(forward).normalized()
        z_axis = -forward
    else:
        x_axis = e1.normalized() if (e1 is not None and e1.length > 1e-6) else Vector((1.0, 0.0, 0.0))
        y_hint = e2.normalized() if (e2 is not None and e2.length > 1e-6) else Vector((0.0, 1.0, 0.0))
        if abs(x_axis.dot(y_hint)) > 0.99:
            y_hint = Vector((0.0, 0.0, 1.0)) if abs(x_axis.z) < 0.95 else Vector((0.0, 1.0, 0.0))
        z_axis = x_axis.cross(y_hint).normalized()
        up = z_axis.cross(x_axis).normalized()
        right = x_axis

    return Matrix((
        (right.x, up.x, z_axis.x, pos.x),
        (right.y, up.y, z_axis.y, pos.y),
        (right.z, up.z, z_axis.z, pos.z),
        (0.0, 0.0, 0.0, 1.0),
    ))


def _build_track_to_matrix(cam_pos: Vector, target_pos: Vector) -> Matrix:
    """Keep camera at *cam_pos* and rotate its -Z axis to point directly at *target_pos*."""

    direction = target_pos - cam_pos
    if direction.length < 1e-6:
        return Matrix.Translation(cam_pos)
    forward = direction.normalized()
    up_hint = Vector((0.0, 0.0, 1.0))
    if abs(forward.dot(up_hint)) > 0.99:
        up_hint = Vector((0.0, 1.0, 0.0))
    right = forward.cross(up_hint).normalized()
    up = right.cross(forward).normalized()
    z_axis = -forward
    return Matrix((
        (right.x, up.x, z_axis.x, cam_pos.x),
        (right.y, up.y, z_axis.y, cam_pos.y),
        (right.z, up.z, z_axis.z, cam_pos.z),
        (0.0, 0.0, 0.0, 1.0),
    ))


def update_bound_cameras(scene, depsgraph=None):
    global _UPDATING_CAM
    if _UPDATING_CAM:
        return
    if depsgraph is None:
        try:
            depsgraph = bpy.context.evaluated_depsgraph_get()
        except Exception:
            return
    _UPDATING_CAM = True
    try:
        for obj in bpy.data.objects:
            if obj.type != "CAMERA":
                continue
            if not getattr(obj, "dg_cam_enabled", False):
                continue
            target = getattr(obj, "dg_cam_target_obj", None)
            if target is None:
                continue
            pos, tan, e1, e2 = _read_camera_frame_from_object(target, depsgraph)
            if pos is None:
                continue
            mode = getattr(obj, "dg_cam_mode", "FOLLOW_OFFSET")
            world_pos = target.matrix_world @ pos

            if mode == "FOLLOW_OFFSET":
                offset = Vector(getattr(obj, "dg_cam_offset", (0.0, 0.0, 0.0)))
                mat = obj.matrix_world.copy()
                mat.translation = world_pos + offset
                obj.matrix_world = mat
            elif mode == "TRACK_TO":
                cam_pos = obj.matrix_world.translation.copy()
                obj.matrix_world = _build_track_to_matrix(cam_pos, world_pos)
            else:
                local_mat = _build_camera_matrix(pos, tan, e1, e2, mode)
                obj.matrix_world = target.matrix_world @ local_mat
    except Exception:
        pass
    finally:
        _UPDATING_CAM = False


@bpy.app.handlers.persistent
def _dg_camera_frame_handler(scene, depsgraph=None):
    update_bound_cameras(scene, depsgraph)


# ---------------------------------------------------------------------------
# Render Output Auto-Increment Protection (Item 8)
# ---------------------------------------------------------------------------


_VERSION_SUFFIX_RE = re.compile(r"^(.*?)(?:_v(\d+))_?$")


def compute_next_render_filepath(raw_filepath: str) -> str:
    """Return a non-colliding render filepath with an incremented ``_vNN_`` prefix
    if files with the current prefix (or bare directory) already exist on disk.
    """

    abs_path = bpy.path.abspath(raw_filepath or "")
    if not abs_path:
        return raw_filepath

    ends_with_sep = raw_filepath.endswith(("/", "\\")) or os.path.isdir(abs_path)
    if ends_with_sep:
        directory = abs_path.rstrip("/\\")
        raw_dir = raw_filepath.rstrip("/\\")
        sep = "\\" if "\\" in raw_filepath else "/"
        base_stem = "render"
        current_ver = 0
    else:
        directory = os.path.dirname(abs_path)
        raw_dir = os.path.dirname(raw_filepath)
        sep = "\\" if "\\" in raw_filepath else "/"
        filename = os.path.basename(abs_path)
        stem, _ext = os.path.splitext(filename)
        match = _VERSION_SUFFIX_RE.match(stem)
        if match and match.group(2):
            base_stem = match.group(1) or "render"
            current_ver = int(match.group(2))
        else:
            base_stem = stem.rstrip("_") or "render"
            current_ver = 0

    try:
        existing = os.listdir(directory) if (directory and os.path.isdir(directory)) else []
    except Exception:
        existing = []

    def _has_collision(prefix: str) -> bool:
        low_p = prefix.lower()
        return any(name.lower().startswith(low_p) for name in existing)

    if current_ver == 0 and not ends_with_sep:
        # Check if exact prefix already has rendered files on disk
        if not _has_collision(base_stem):
            return raw_filepath
        ver = 1
    else:
        ver = max(1, current_ver)

    while True:
        candidate_prefix = f"{base_stem}_v{ver:02d}_"
        if not _has_collision(candidate_prefix):
            if raw_dir:
                return f"{raw_dir}{sep}{candidate_prefix}"
            return candidate_prefix
        ver += 1


@bpy.app.handlers.persistent
def _dg_render_init_handler(scene, depsgraph=None):
    try:
        if not getattr(scene, "dg_auto_increment_render", False):
            return
        cur = scene.render.filepath
        nxt = compute_next_render_filepath(cur)
        if nxt and nxt != cur:
            scene.render.filepath = nxt
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Operators & Sidebar Panels
# ---------------------------------------------------------------------------


class DG_OT_BindCamera(bpy.types.Operator):
    bl_idname = "dg.bind_camera"
    bl_label = "Bind Camera to Flow/Geodesic"
    bl_description = "将当前摄像机绑定到所选几何节点对象输出的 Position 与正交标架旋转"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        cam = context.scene.camera
        if context.active_object is not None and context.active_object.type == "CAMERA":
            cam = context.active_object
        if cam is None:
            self.report({"WARNING"}, "未找到摄像机对象（请先选中一个 Camera 或设置场景活动摄像机）")
            return {"CANCELLED"}

        target = cam.dg_cam_target_obj
        if target is None and context.active_object is not None and context.active_object != cam:
            target = context.active_object
        if target is None:
            self.report({"WARNING"}, "请先在面板中选择承载 DG Flow Transport / Geodesic 节点的几何对象")
            return {"CANCELLED"}

        cam.dg_cam_target_obj = target
        # Automatically record relative offset when binding in FOLLOW_OFFSET mode
        if cam.dg_cam_mode == "FOLLOW_OFFSET":
            deps = context.evaluated_depsgraph_get()
            pos, _, _, _ = _read_camera_frame_from_object(target, deps)
            if pos is not None:
                world_pos = target.matrix_world @ pos
                cam.dg_cam_offset = tuple(cam.matrix_world.translation - world_pos)

        cam.dg_cam_enabled = True
        update_bound_cameras(context.scene)
        self.report({"INFO"}, f"已将摄像机 {cam.name} 绑定到 {target.name}")
        return {"FINISHED"}


class DG_OT_UnbindCamera(bpy.types.Operator):
    bl_idname = "dg.unbind_camera"
    bl_label = "Unbind Camera"
    bl_description = "解除当前摄像机的流搬运/测地线绑定"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        cam = context.scene.camera
        if context.active_object is not None and context.active_object.type == "CAMERA":
            cam = context.active_object
        if cam is None:
            return {"CANCELLED"}
        cam.dg_cam_enabled = False
        self.report({"INFO"}, f"已解除摄像机 {cam.name} 的绑定")
        return {"FINISHED"}


class DG_OT_SetPureBlackWorld(bpy.types.Operator):
    bl_idname = "dg.set_pure_black_world"
    bl_label = "Set Pure Black World"
    bl_description = "一键将当前场景的世界环境背景设为纯黑（兼顾 2D、3D 曲面与第一视角巡航）"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        world = scene.world
        if world is None:
            world = bpy.data.worlds.new("DG_PureBlack_World")
            scene.world = world
        world.color = (0.0, 0.0, 0.0)
        world.use_nodes = True
        nt = world.node_tree
        bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None)
        out = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None)
        if out is None:
            out = nt.nodes.new("ShaderNodeOutputWorld")
            out.location = (250, 0)
        if bg is None:
            bg = nt.nodes.new("ShaderNodeBackground")
            bg.location = (0, 0)
        bg.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
        bg.inputs["Strength"].default_value = 0.0
        if not any(l.from_node == bg for l in out.inputs["Surface"].links):
            nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
        self.report({"INFO"}, "已将当前场景世界环境设为纯黑")
        return {"FINISHED"}


def _draw_camera_panel(layout, context):
    cam = context.scene.camera
    if context.active_object is not None and context.active_object.type == "CAMERA":
        cam = context.active_object

    if cam is None:
        layout.label(text="No active camera in scene", icon="CAMERA_DATA")
    else:
        layout.label(text=f"Camera: {cam.name}", icon="CAMERA_DATA")
        layout.prop(cam, "dg_cam_target_obj", text="Target Object")
        layout.prop(cam, "dg_cam_mode", text="View Mode")
        if cam.dg_cam_mode == "FOLLOW_OFFSET":
            layout.prop(cam, "dg_cam_offset", text="Offset")
        row = layout.row(align=True)
        if cam.dg_cam_enabled:
            row.operator("dg.unbind_camera", text="Unbind Camera", icon="UNLINKED")
        else:
            row.operator("dg.bind_camera", text="Bind Camera", icon="LINKED")

    layout.separator()
    layout.label(text="Scene Environment", icon="WORLD")
    layout.operator("dg.set_pure_black_world", text="Set Pure Black World", icon="WORLD_DATA")

    layout.separator()
    layout.label(text="Render Protection", icon="RENDER_ANIMATION")
    layout.prop(context.scene, "dg_auto_increment_render", text="Auto-Increment Output Name")


class NODE_PT_DGCameraBind(bpy.types.Panel):
    bl_label = "DG Camera & Utilities"
    bl_idname = "NODE_PT_dg_camera_bind"
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "UI"
    bl_category = "DiffGeo"

    @classmethod
    def poll(cls, context):
        try:
            return context.space_data.tree_type == "GeometryNodeTree"
        except Exception:
            return False

    def draw(self, context):
        _draw_camera_panel(self.layout, context)


class VIEW3D_PT_DGCameraBind(bpy.types.Panel):
    bl_label = "DG Camera & Utilities"
    bl_idname = "VIEW3D_PT_dg_camera_bind"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "DiffGeo"

    def draw(self, context):
        _draw_camera_panel(self.layout, context)


CAMERA_CLASSES = (
    DG_OT_BindCamera,
    DG_OT_UnbindCamera,
    DG_OT_SetPureBlackWorld,
    NODE_PT_DGCameraBind,
    VIEW3D_PT_DGCameraBind,
)


def register_camera():
    bpy.types.Object.dg_cam_target_obj = bpy.props.PointerProperty(
        name="DG Target Object",
        description="包含 DG Vector Flow Transport 或 DG Geodesic Parallel Transport 节点的几何对象",
        type=bpy.types.Object,
    )
    bpy.types.Object.dg_cam_mode = bpy.props.EnumProperty(
        name="DG View Mode",
        description="摄像机跟随/朝向模式",
        items=[
            ("FOLLOW_OFFSET", "Third-Person Follow", "第三人称平移跟拍：保持当前朝向与偏移量，位置随 P(t) 平移"),
            ("TRACK_TO", "Track To Center", "固定机位转头追踪：相机位置不动，镜头始终瞄准 P(t)"),
            ("TANGENT", "First-Person Tangent", "第一视角沿切向观察：位置在 P(t)，朝向沿切矢"),
            ("LOCAL_FRAME", "First-Person Frame", "第一视角固定局部标架：位置在 P(t)，绑定正交化标架"),
        ],
        default="FOLLOW_OFFSET",
    )
    bpy.types.Object.dg_cam_offset = bpy.props.FloatVectorProperty(
        name="Camera Offset",
        description="第三人称平移跟拍时相对 P(t) 的三维偏移（点击绑定时自动按当前机位计算）",
        subtype="TRANSLATION",
        default=(0.0, -4.0, 2.5),
    )
    bpy.types.Object.dg_cam_enabled = bpy.props.BoolProperty(
        name="DG Camera Bound",
        default=False,
    )
    bpy.types.Scene.dg_auto_increment_render = bpy.props.BoolProperty(
        name="Auto-Increment Output Name",
        description="渲染输出防覆盖保护：开始渲染时若目标路径已存在渲染文件，自动递增 _v01_ / _v02_ 编号",
        default=True,
    )
    for cls in CAMERA_CLASSES:
        bpy.utils.register_class(cls)
    if _dg_camera_frame_handler not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(_dg_camera_frame_handler)
    if _dg_camera_frame_handler not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_dg_camera_frame_handler)
    if _dg_render_init_handler not in bpy.app.handlers.render_init:
        bpy.app.handlers.render_init.append(_dg_render_init_handler)


def unregister_camera():
    for handlers, fn in (
        (bpy.app.handlers.frame_change_post, _dg_camera_frame_handler),
        (bpy.app.handlers.depsgraph_update_post, _dg_camera_frame_handler),
        (bpy.app.handlers.render_init, _dg_render_init_handler),
    ):
        try:
            handlers.remove(fn)
        except Exception:
            pass
    for cls in reversed(CAMERA_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
    for prop in ("dg_cam_enabled", "dg_cam_offset", "dg_cam_mode", "dg_cam_target_obj"):
        try:
            delattr(bpy.types.Object, prop)
        except Exception:
            pass
    try:
        delattr(bpy.types.Scene, "dg_auto_increment_render")
    except Exception:
        pass
