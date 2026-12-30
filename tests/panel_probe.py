# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Draws sidebar panels headless and records what they show. Fails on
unknown icons, properties and operators. Shared: agent-kit
blender/addon_tools, never edit the copies in tests/."""


import bpy

ICONS = bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items


class FakeOperator:
    """Operator properties returned by layout.operator()."""

    def __init__(self, idname):
        group, name = idname.split(".")
        self.__dict__["_rna"] = getattr(getattr(bpy.ops, group), name).get_rna_type()

    def __setattr__(self, name, value):
        assert name in self._rna.properties, f"operator has no property {name}"


class FakeLayout:
    """Records what a panel draws; headless Blender has no real layout."""

    def __init__(self, log):
        self.__dict__["log"] = log

    def __setattr__(self, name, value):
        pass

    def _sub(self, *args, **kw):
        return FakeLayout(self.log)

    row = column = box = grid_flow = split = column_flow = _sub

    def panel(self, key, default_closed=False):
        self.log.append(("section", key))
        return FakeLayout(self.log), FakeLayout(self.log)

    def _icon(self, icon):
        assert icon in ICONS, f"unknown icon {icon}"

    def separator(self, **kw):
        pass

    def label(self, text="", icon="NONE", icon_value=0):
        self._icon(icon)
        self.log.append(("label", text))

    def prop(self, data, name, icon="NONE", **kw):
        self._icon(icon)
        found = name[2:-2] in data if name.startswith("[") else hasattr(data, name)
        assert found, f"{data} has no {name}"
        self.log.append(("prop", name))

    def operator(self, idname, text="", icon="NONE", **kw):
        self._icon(icon)
        self.log.append(("operator", idname))
        return FakeOperator(idname)

    def operator_menu_enum(self, idname, prop, **kw):
        return self.operator(idname)

    def template_list(self, *args, **kw):
        self.log.append(("list", args[0]))

    def template_icon(self, icon_value=0, scale=1.0):
        self.log.append(("icon", icon_value))

    def prop_search(self, data, name, *args, **kw):
        self.prop(data, name)

    def prop_menu_enum(self, data, name, **kw):
        self.prop(data, name)


class FakePanel:
    """self of draw(): the layout, everything else comes from the panel class."""

    def __init__(self, panel, log):
        self.panel, self.layout = panel, FakeLayout(log)

    def __getattr__(self, name):
        return getattr(self.panel, name)


def draw(panel, context=None):
    """[(kind, name), ...] of what the panel shows, [] when its poll fails."""
    log = []
    context = context or bpy.context
    if not hasattr(panel, "poll") or panel.poll(context):
        panel.draw(FakePanel(panel, log), context)
    return log
