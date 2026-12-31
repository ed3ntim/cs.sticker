# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Inspect links: a loose sticker of a real link, wrong item, not in the library."""

import unittest
from unittest import mock

import bpy

from cs_sticker import utils
from cs_sticker.kit import inspect_link
from cs_sticker.library import registry
from cs_sticker.ui import panels
from panel_probe import draw

PREFIX = "steam://rungame/730/76561202255233023/+csgo_econ_action_preview%20"
SNOWFALL = (PREFIX + "58485840E1517858705C685C3A5D505848926B3058285847D99F81")


class InspectLinkTest(unittest.TestCase):
    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        registry.refresh(bpy.context)
        self.sticker = registry.get_catalog().stickers[-1]
        patch = mock.patch.object(self.sticker, "id", "cs2_6602_community2022_snow_glitter")
        patch.start()
        self.addCleanup(patch.stop)

    def test_spawn_at_cursor_and_on_the_selected_mesh(self):
        self.assertEqual(bpy.ops.cs_sticker.import_inspect(link=SNOWFALL), {"FINISHED"})
        obj = bpy.context.active_object
        self.assertTrue(utils.is_sticker(obj))
        self.assertIsNone(obj.parent)
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.active_object
        self.assertEqual(bpy.ops.cs_sticker.import_inspect(link=SNOWFALL), {"FINISHED"})
        self.assertIs(bpy.context.active_object.parent, cube)

    def test_kit_id_is_matched_whole(self):
        self.assertIs(registry.get_catalog().by_kit(6602), self.sticker)
        self.assertIsNone(registry.get_catalog().by_kit(660))

    def test_errors(self):
        for link, text in ((inspect_link.link(defindex=7, paintindex=44), "cs.weapon"),
                           (inspect_link.link(defindex=1209, paintindex=0, stickers=[{"id": 5}]), "Sticker 5 is not"),
                           (inspect_link.link(defindex=1209, paintindex=0), "Sticker 0 is not"),
                           ("hello", "")):
            with self.assertRaisesRegex(RuntimeError, text):
                bpy.ops.cs_sticker.import_inspect(link=link)
        self.assertEqual(len(bpy.data.objects), 0)

    def test_panel_row(self):
        self.assertIn(("operator", "cs_sticker.import_inspect"), draw(panels.CSSTICKER_PT_library))
