# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Every sidebar panel draws, with only existing properties, operators and icons."""

import unittest

import bpy

from cs_sticker import utils
from cs_sticker.library import registry
from cs_sticker.ui import panels
from panel_probe import draw


class PanelTest(unittest.TestCase):
    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        registry.refresh(bpy.context)
        bpy.ops.mesh.primitive_cube_add()

    def spawn(self, method):
        bpy.context.scene.cs_sticker_place.method = method
        self.addCleanup(setattr, bpy.context.scene.cs_sticker_place, "method", "MESH")
        self.assertEqual(bpy.ops.cs_sticker.spawn(mode="SURFACE"), {"FINISHED"})
        self.assertTrue(utils.is_sticker(bpy.context.active_object))

    def test_library_and_placement(self):
        self.assertIn(("list", "CSSTICKER_UL_stickers"), draw(panels.CSSTICKER_PT_library))
        for method in ("MATERIAL", "MESH"):
            bpy.context.scene.cs_sticker_place.method = method
            self.assertIn(("operator", "cs_sticker.place_interactive"), draw(panels.CSSTICKER_PT_place))

    def test_active_and_delete(self):
        for method in ("MESH", "MATERIAL"):
            with self.subTest(method):
                self.setUp()
                self.assertEqual(draw(panels.CSSTICKER_PT_active), [])
                self.spawn(method)
                shown = draw(panels.CSSTICKER_PT_active)
                self.assertIn(("section", "cs_sticker_material"), shown)
                self.assertEqual(shown[-1], ("operator", "cs_sticker.delete"))
                self.assertEqual(bpy.ops.cs_sticker.delete(), {"FINISHED"})
                self.assertEqual([o.name for o in bpy.data.objects], ["Cube"])

    def test_show_in_library(self):
        state = bpy.context.window_manager.cs_sticker
        state.index = len(state.items) - 1
        wanted = registry.selected_id(state)
        self.spawn("MESH")
        state.index = 0
        self.assertEqual(bpy.ops.cs_sticker.select_in_library(), {"FINISHED"})
        self.assertEqual(registry.selected_id(state), wanted)
        state.search = ""


if __name__ == "__main__":
    unittest.main()
