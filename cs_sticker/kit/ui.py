# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Sidebar building blocks, the same look in every cs.* add-on.

Library (search, filters, list, count, info), Placement (options, reset,
spawn), Active X (head, sections, delete)."""

# One icon per section name, the same in every add-on.
ICONS = {
    "Advanced": "PREFERENCES", "Animation": "ANIM", "Attachment": "LINKED", "Bake": "FILE_VOLUME",
    "Charm": "PINNED", "Colliders": "MOD_PHYSICS", "Controls": "EMPTY_DATA", "Density Paint": "BRUSH_DATA",
    "Dynamic Colliders": "MOD_DYNAMICPAINT", "Extras": "ADD", "First Person": "VIEW_CAMERA",
    "Gloves": "HAND", "Grenade": "PHYSICS", "Integrations": "PLUGIN", "Lighting": "LIGHT_SUN",
    "Look": "SHADING_TEXTURE", "Material": "MATERIAL", "Options": "PREFERENCES", "Patches": "TEXTURE",
    "Performance": "MEMORY", "Physics": "PHYSICS", "Pushers": "FORCE_FORCE", "Region": "SELECT_SET",
    "Rig": "ARMATURE_DATA", "Root Motion": "CON_FOLLOWPATH", "Shape": "MESH_UVSPHERE",
    "Special Shader": "SHADING_RENDERED", "StatTrak & Name Tag": "FONT_DATA", "Stickers": "TEXTURE",
    "Surface": "SNAP_FACE", "Textures": "TEXTURE", "Transform": "ORIENTATION_GLOBAL",
    "Weapon": "MOD_ARMATURE", "Weather": "MOD_FLUID",
}


def section(layout, key, title, closed=False):
    """Foldable section; its layout, or None while folded. ``key`` is unique in Blender."""
    header, body = layout.panel(key, default_closed=closed)
    header.label(text=title, icon=ICONS.get(title, "NONE"))
    return body


def search(layout, state, refresh):
    row = layout.row(align=True)
    row.prop(state, "search", text="", icon="VIEWZOOM")
    row.operator(refresh, text="", icon="FILE_REFRESH")


def count(layout, shown, total, what):
    row = layout.row()
    row.active = False
    row.label(text=f"{shown} of {total} {what}" if shown < total else f"{total} {what}")


def info(layout, key, title, lines, icon_id):
    """Box of the selected entry. ``lines``: (text, icon), empty texts are left out."""
    box = layout.box()
    col = box.column(align=True)
    col.label(text=title)
    for text, icon in lines:
        if text:
            col.label(text=text, icon=icon)
    body = section(box, key, "Preview")
    if body is not None:
        if icon_id:
            body.template_icon(icon_value=icon_id, scale=7.0)
        else:
            body.label(text="No preview image", icon="IMAGE_DATA")
    return box


def empty(layout, what, addon):
    """Hint instead of an empty list."""
    col = layout.column(align=True)
    col.label(text=f"No {what} yet", icon="INFO")
    col.label(text="Create Library in the preferences", icon="BLANK1")
    layout.operator("preferences.addon_show", text="Open Preferences", icon="PREFERENCES").module = \
        addon.split(".modules.")[0]    # under cs.blend: the suite


def warnings(layout, key, messages):
    if not messages:
        return
    header, body = layout.panel(key, default_closed=True)
    header.label(text=f"Load Warnings ({len(messages)})", icon="ERROR")
    if body is not None:
        col = body.column(align=True)
        for text in messages[:20]:
            col.label(text=text)
        if len(messages) > 20:
            col.label(text=f"... {len(messages) - 20} more")


def head(layout, text, show=""):
    """Name of the active object, with the lens "Show in Library"."""
    row = layout.row(align=True)
    row.label(text=text)
    if show:
        row.operator(show, text="", icon="VIEWZOOM")


def primary(layout, operator, text, icon):
    """The big button of a panel; returns the operator properties."""
    col = layout.column()
    col.scale_y = 1.4
    return col.operator(operator, text=text, icon=icon)


def delete(layout, operator, text):
    layout.separator()
    row = layout.row()
    row.alert = True
    row.operator(operator, text=text, icon="TRASH")
