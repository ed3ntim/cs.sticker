# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""3D Viewport sidebar panels (N-panel, tab "cs.sticker")."""

import math

import bpy

from .. import utils
from ..kit import inspect_link, ui
from ..library import finishes as F
from ..library import registry
from ..nodes import decal as D
from ..nodes import material as M
from ..ops import placement as P


class _Base:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "cs.sticker"


class CSSTICKER_PT_library(_Base, bpy.types.Panel):
    bl_label = "Library"

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.cs_sticker
        inspect_link.draw(layout, state, "cs_sticker.import_inspect")
        ui.search(layout, state, "cs_sticker.refresh_library")
        row = layout.row(align=True)
        row.prop(state, "filter_collection", text="")
        row.prop(state, "filter_finish", text="")
        layout.template_list("CSSTICKER_UL_stickers", "", state, "items", state, "index", rows=6)
        ui.count(layout, len(state.items), registry.match_count(), "stickers")
        sticker = registry.selected_sticker(context)
        if sticker is not None:
            finish = F.FINISHES.get(sticker.finish)
            required = sticker.missing_required()
            missing = list(required) + [r for r in sticker.missing_files() if r not in required]
            ui.info(layout, "cs_sticker_preview", sticker.name, (
                (sticker.collection, "OUTLINER_COLLECTION"),
                (finish.label if finish else sticker.finish, finish.icon if finish else "NONE"),
                (f"Missing: {', '.join(missing)}" if missing else "", "ERROR"),
            ), registry.preview_icon(sticker))
        if not utils.user_library_dir():
            layout.label(text="More stickers: Create Library in the preferences", icon="INFO")
        ui.warnings(layout, "cs_sticker_warnings", registry.get_catalog().report.warnings)


class CSSTICKER_PT_place(_Base, bpy.types.Panel):
    bl_label = "Placement"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.cs_sticker_place
        target = P.pick_target(context)
        in_material = settings.method == "MATERIAL"
        layout.row(align=True).prop(settings, "method", expand=True)
        layout.row(align=True).prop(settings, "size_mode", expand=True)
        col = layout.column(align=True)
        if settings.size_mode == "RELATIVE":
            col.prop(settings, "size_relative")
        else:
            col.prop(settings, "size")
        col.prop(settings, "rotation")
        if settings.size_mode == "RELATIVE" and target is not None:
            width = P.sticker_width(settings, target)
            layout.label(text=f"= {width:.4g} units on {target.name}", icon="DRIVER_DISTANCE")
        layout.prop(settings, "attach")
        layout.prop(settings, "align_up")
        body = ui.section(layout, "cs_sticker_advanced", "Advanced", closed=True)
        if body is not None:
            col = body.column(align=True)
            mesh_only = col.column(align=True)
            mesh_only.active = not in_material
            mesh_only.prop(settings, "subdiv_levels")
            mesh_only.prop(settings, "offset_factor")
            col.prop(settings, "project_limit")
            row = body.row()
            row.active = not in_material
            row.prop(settings, "unique_material")
        layout.operator("cs_sticker.reset_placement", icon="LOOP_BACK")

        col = layout.column()
        col.enabled = registry.selected_sticker(context) is not None
        ui.primary(col, "cs_sticker.place_interactive", "Place Interactively", "RESTRICT_SELECT_OFF")
        col = col.column(align=True)
        row = col.row(align=True)
        row.enabled = target is not None or not in_material
        row.operator("cs_sticker.spawn", text="Spawn at Cursor", icon="PIVOT_CURSOR").mode = "MANUAL"
        row = col.row(align=True)
        row.enabled = target is not None
        row.operator("cs_sticker.spawn", text="Spawn on Selected", icon="SNAP_FACE").mode = "SURFACE"
        if target is None:
            layout.label(text="Select a mesh to snap onto", icon="INFO")
        elif in_material:
            mats = D.target_materials(target, create=False)
            shared = [m.name for m in mats if m.users > 1]
            if not mats:
                layout.label(text="No material yet, one will be added", icon="INFO")
            elif shared:
                layout.label(text=f"Shared material: {shared[0]}", icon="ERROR")
                layout.label(text="Meshes using it show the sticker inside the box too")


class CSSTICKER_PT_active(_Base, bpy.types.Panel):
    bl_label = "Active Sticker"

    @classmethod
    def poll(cls, context):
        return utils.is_sticker(context.active_object)

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        decal = utils.is_decal(obj)
        ui.head(layout, obj.name, "cs_sticker.select_in_library")

        body = ui.section(layout, "cs_sticker_transform", "Transform")
        if body is not None:
            row = body.row(align=True)
            row.operator("cs_sticker.rotate", text="-15°").angle = -math.radians(15)
            row.operator("cs_sticker.rotate", text="+15°").angle = math.radians(15)
            row.operator("cs_sticker.rotate", text="90°").angle = math.radians(90)
            body.row(align=True).prop(obj, "scale", text="")

        body = ui.section(layout, "cs_sticker_surface", "Surface")
        if body is not None:
            if decal:
                self._draw_targets(body, obj)
            else:
                col = body.column(align=True)
                sub = obj.modifiers.get(P.MOD_SUBDIV)
                sw = obj.modifiers.get(P.MOD_SHRINKWRAP)
                if sw:
                    col.prop(sw, "target", text="")
                    col.prop(sw, "offset")
                    col.prop(sw, "project_limit")
                if sub:
                    col.prop(sub, "levels", text="Subdivisions")
            body.operator("cs_sticker.retarget", icon="SNAP_FACE")

        body = ui.section(layout, "cs_sticker_material", "Material")
        if body is not None:
            group = (D.sticker_group_node(P.decal_group(obj)) if decal
                     else M.sticker_group_node(obj.active_material))
            _draw_group_inputs(body, group)
            if not decal:
                body.operator("cs_sticker.make_unique", icon="DUPLICATE")
        ui.delete(layout, "cs_sticker.delete", "Delete Sticker")

    @staticmethod
    def _draw_targets(layout, obj):
        tree = P.decal_group(obj)
        mats = D.materials_with(tree) if tree is not None else []
        col = layout.column(align=True)
        for mat in mats:
            col.label(text=f"In material: {mat.name}", icon="MATERIAL")
        if not mats:
            col.label(text="In no material, retarget it to a mesh", icon="ERROR")


HIDDEN_INPUTS = ("Normal Color", "Holo Mask", "Use Wear Mask", "Scratches", "Wear Mask")


def _draw_group_inputs(layout, grp):
    """Tweakable values of a sticker's finish group."""
    if grp is None:
        return
    col = layout.column(align=True)
    for sock in grp.inputs:
        # Only plain values the user can tweak; texture-driven ones are linked.
        if sock.is_linked or not hasattr(sock, "default_value") or sock.type == "SHADER":
            continue
        if sock.name in HIDDEN_INPUTS or sock.name.startswith("Decal") or sock.type == "VECTOR":
            continue
        col.prop(sock, "default_value", text=sock.name)


classes = (CSSTICKER_PT_library, CSSTICKER_PT_place, CSSTICKER_PT_active)
