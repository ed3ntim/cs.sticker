# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Integration tests inside Blender: registration, node groups, materials,
spawning and placement math. Run through tests/run_tests.py."""

import json
import math
import os
import tempfile
import unittest

import bpy
from mathutils import Vector

import cs_sticker
from cs_sticker import utils
from cs_sticker.library import finishes as F
from cs_sticker.library import registry
from cs_sticker.nodes import groups, material
from cs_sticker.ops import placement as P


def reset_scene():
    # Not read_factory_settings: that would also reset preferences and
    # disable the add-on under test.
    for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.materials,
                 bpy.data.node_groups, bpy.data.images, bpy.data.collections):
        for block in list(coll):
            coll.remove(block)
    scene = bpy.context.scene
    scene.cursor.location = (0, 0, 0)
    scene.cs_sticker_place.attach = "PARENT"
    registry.refresh(bpy.context)


def add_cube():
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0, 0, 0))
    cube = bpy.context.active_object
    cube.select_set(True)
    return cube


def select_sticker(sticker_id):
    state = bpy.context.window_manager.cs_sticker
    for i, item in enumerate(state.items):
        if item.sticker_id == sticker_id:
            state.index = i
            return
    raise AssertionError(f"{sticker_id} not in list")


class TestRegistration(unittest.TestCase):
    def test_registered(self):
        self.assertTrue(hasattr(bpy.types.WindowManager, "cs_sticker"))
        self.assertTrue(hasattr(bpy.types.Scene, "cs_sticker_place"))
        for op in ("spawn", "place_interactive", "refresh_library", "add_folder",
                   "rotate", "make_unique", "retarget", "reset_placement"):
            self.assertTrue(hasattr(bpy.ops.cs_sticker, op), op)
        self.assertIsNotNone(utils.get_prefs(), "add-on preferences not available")

    def test_icons_exist(self):
        icons = bpy.types.UILayout.bl_rna.functions["prop"].parameters["icon"].enum_items.keys()
        for f in F.FINISHES.values():
            self.assertIn(f.icon, icons, f.id)

    def test_reregister(self):
        cs_sticker.unregister()
        cs_sticker.register()
        registry.refresh(bpy.context)
        self.assertGreater(len(bpy.context.window_manager.cs_sticker.items), 0)


class TestNodeGroups(unittest.TestCase):
    def setUp(self):
        reset_scene()

    def test_all_groups_build(self):
        trees = groups.ensure_all()
        self.assertEqual(len(trees), 13)
        for key in groups.FINISH_GROUP_KEYS:
            tree = groups.ensure_group(key)
            names = [s.name for s in tree.interface.items_tree if s.item_type == "SOCKET"]
            for common in ("Base Color", "Alpha", "Normal Color", "Wear", "Alpha Clip", "Shader"):
                self.assertIn(common, names, f"{key}: {common}")
            bsdf = [n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"]
            self.assertEqual(len(bsdf), 1, key)
            self.assertTrue(bsdf[0].inputs["Alpha"].is_linked, f"{key}: alpha not wired")
            self.assertTrue(bsdf[0].inputs["Normal"].is_linked, f"{key}: normal not wired")

    def test_glitter_mask_is_inverted(self):
        # csgo_weapon: glitter = 1 - glitter mask (flakes where the mask is dark).
        tree = groups.ensure_group("GLITTER")
        sock = next(s for s in tree.interface.items_tree
                    if s.item_type == "SOCKET" and s.name == "Glitter Mask")
        self.assertEqual(sock.default_value, 0.0)
        inp = next(n for n in tree.nodes if n.bl_idname == "NodeGroupInput")
        users = [l.to_node for l in tree.links if l.from_node == inp and l.from_socket.name == "Glitter Mask"]
        self.assertEqual(len(users), 1)
        inv = users[0]
        self.assertEqual((inv.bl_idname, inv.operation), ("ShaderNodeMath", "SUBTRACT"))
        self.assertEqual(inv.inputs[0].default_value, 1.0)

    def test_flake_normal_ignores_blue(self):
        """Source2Viewer 21 leaves the blue channel of the flake map empty."""
        tree = groups.ensure_group("GLITTER")
        inputs = [n for n in tree.nodes if n.type == "GROUP_INPUT"]
        links = [l for n in inputs for l in n.outputs["Flake Normal 2"].links]
        # The first layer runs through the switch to the procedural flakes.
        links += [l for n in inputs for m in n.outputs["Flake Normal"].links
                  for out in m.to_node.outputs for l in out.links]
        self.assertGreaterEqual(len(links), 2)
        for link in links:
            self.assertIn(link.to_node.type, {"SEPXYZ", "SEPARATE_COLOR"})
            self.assertFalse(link.to_node.outputs[2].links)

    def test_glitter_like_the_shader(self):
        # csgo_weapon: colored sparkles (sin of the mirrored view vector) as
        # extra diffuse light, two flake layers, half metallic.
        tree = groups.ensure_group("GLITTER")
        sines = [n for n in tree.nodes if n.bl_idname == "ShaderNodeVectorMath" and n.operation == "SINE"]
        self.assertEqual(len(sines), 2)
        out = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
        shader = out.inputs["Shader"].links[0].from_node
        self.assertEqual(shader.bl_idname, "ShaderNodeAddShader")
        self.assertEqual({l.from_node.bl_idname for s in shader.inputs for l in s.links},
                         {"ShaderNodeBsdfPrincipled", "ShaderNodeBsdfDiffuse"})
        defaults = {s.name: s.default_value for s in tree.interface.items_tree
                    if s.item_type == "SOCKET" and hasattr(s, "default_value")}
        self.assertEqual(defaults["Glitter Metallic"], 0.5)
        self.assertEqual(defaults["Flake Mask 2"], 0.0)
        coords = groups.ensure_group("FLAKE_COORDS")
        scales = [n.inputs["Scale"].default_value for n in coords.nodes
                  if n.bl_idname == "ShaderNodeVectorMath" and n.operation == "SCALE"]
        self.assertEqual(scales, [2.5, 2.5])

    def test_holo_coords_like_the_shader(self):
        # csgo_weapon: spectrum at (G + N.V + V.L, B) in texture space
        # (v from the top), so Blender's v is 1 - B; no tangent term.
        tree = groups.ensure_group("HOLO_COORDS")
        names = {s.name for s in tree.interface.items_tree if s.item_type == "SOCKET"}
        self.assertNotIn("Decal Tangent", names)
        self.assertFalse(any(n.bl_idname == "ShaderNodeTangent" for n in tree.nodes))
        sep = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeSeparateColor")
        blue = [l.to_node for l in tree.links if l.from_node == sep and l.from_socket.name == "Blue"]
        self.assertEqual(len(blue), 1)
        self.assertEqual((blue[0].bl_idname, blue[0].operation), ("ShaderNodeMath", "SUBTRACT"))
        self.assertEqual(blue[0].inputs[0].default_value, 1.0)
        # v is clamped half a texel inside, the repeating image must not wrap.
        out = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
        v = out.inputs["Vector"].links[0].from_node.inputs["Y"].links[0].from_node
        self.assertEqual((v.operation, v.inputs[0].links[0].from_node.operation), ("MAXIMUM", "MINIMUM"))
        dots = [n for n in tree.nodes if n.bl_idname == "ShaderNodeVectorMath" and n.operation == "DOT_PRODUCT"]
        inputs = [{l.from_socket.name for l in tree.links if l.to_node == d} for d in dots]
        self.assertEqual(len(dots), 2)
        self.assertIn({"Normal", "Incoming"}, inputs)
        self.assertIn({"Vector", "Incoming"}, inputs)  # normalized Light Direction
        self.assertIn("Light Direction", names)
        # In-game inspect: only the item turns, V.L stays. Light from above
        # plus an offset gives the same from every side (screenshots, #19).
        socks = {s.name: s for s in tree.interface.items_tree if s.item_type == "SOCKET"}
        self.assertEqual(tuple(socks["Light Direction"].default_value), (0.0, 0.0, 1.0))
        self.assertAlmostEqual(socks["Spectrum Offset"].default_value, 0.3, places=5)

    def test_holo_is_not_metallic(self):
        # csgo_weapon: metalness = metallic flag * (1 - R)
        tree = groups.ensure_group("HOLO")
        sock = next(s for s in tree.interface.items_tree if s.item_type == "SOCKET" and s.name == "Holo Metallic")
        self.assertEqual(sock.default_value, 0.0)

    def test_albedo_fit_like_the_shader(self):
        # csgo_weapon lifts dark colors to a minimum albedo. Expected values:
        # the GLSL formula with g_vHoloAlbedoLevels = (0.05, 0.6215, 0.85).
        cases = {(0.0, 0.0, 0.0): (0.05, 0.05, 0.05), (0.5, 0.02, 0.02): None, (0.02, 0.05, 0.3): None}

        def expected(c):
            lo, exp, hi = 0.05, 0.6215, 0.85
            w = (0.2125, 0.7154, 0.0721)
            m = [max(3e-4, x) for x in c]
            size = sum(x * x for x in m) ** 0.5
            n = [x / size * 1.06 for x in m]
            floor = lo * 1.732 / 1.06 / sum(a * b for a, b in zip(n, w))
            level = lo + (hi - lo) * max(c) ** exp
            t = min(1.0, max(0.0, (sum(a * b for a, b in zip(c, w)) - 3e-4) / (lo - 3e-4)))
            t = (t * t * (3 - 2 * t)) ** 0.5
            return [lo + (max(x * floor, x * level) - lo) * t for x in n]

        tree = groups.ensure_group("ALBEDO_FIT")
        # Own scene: the render settings must not leak into other tests.
        scene = bpy.data.scenes.new("fit")
        self.addCleanup(bpy.data.scenes.remove, scene)
        mesh = bpy.data.meshes.new("fit")
        mesh.from_pydata([(-5, -5, 0), (5, -5, 0), (5, 5, 0), (-5, 5, 0)], [], [(0, 1, 2, 3)])
        scene.collection.objects.link(bpy.data.objects.new("fit", mesh))
        mat = bpy.data.materials.new("fit")
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        grp = nt.nodes.new("ShaderNodeGroup")
        grp.node_tree = tree
        grp.inputs["Black Level"].default_value = 0.05
        grp.inputs["Exponent"].default_value = 0.6215
        emit, out = nt.nodes.new("ShaderNodeEmission"), nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(grp.outputs[0], emit.inputs["Color"])
        nt.links.new(emit.outputs[0], out.inputs["Surface"])
        mesh.materials.append(mat)
        cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
        cam.location.z = 3
        scene.collection.objects.link(cam)
        scene.camera = cam
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 1
        scene.cycles.use_denoising = False
        scene.render.resolution_x = scene.render.resolution_y = 4
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "OPEN_EXR"
        with tempfile.TemporaryDirectory() as tmp:
            for i, (color, want) in enumerate(cases.items()):
                grp.inputs["Color"].default_value = (*color, 1.0)
                scene.render.filepath = os.path.join(tmp, f"{i}.exr")
                bpy.ops.render.render(write_still=True, scene=scene.name)
                img = bpy.data.images.load(scene.render.filepath)
                got = img.pixels[:3]
                bpy.data.images.remove(img)
                for g, e in zip(got, want or expected(color)):
                    self.assertAlmostEqual(g, e, delta=0.004, msg=str(color))

    def test_holo_uses_the_albedo_fit(self):
        for key in ("HOLO", "LENTICULAR"):
            tree = groups.ensure_group(key)
            fits = [n for n in tree.nodes if n.bl_idname == "ShaderNodeGroup"
                    and n.node_tree == groups.ensure_group("ALBEDO_FIT")]
            self.assertEqual(sorted(round(n.inputs["Black Level"].default_value, 3) for n in fits), [0.045, 0.05])
            sock = next(s for s in tree.interface.items_tree if s.item_type == "SOCKET" and s.name == "Color Fit")
            self.assertEqual(sock.default_value, 0.0)

    def test_groups_are_reused(self):
        a = groups.ensure_group("HOLO")
        b = groups.ensure_group("HOLO")
        self.assertEqual(a, b)
        self.assertEqual(len([g for g in bpy.data.node_groups if g.name == groups.group_name("HOLO")]), 1)

    def test_outdated_group_replaced(self):
        old = groups.ensure_group("PAPER")
        old[groups.VERSION_KEY] = 0
        new = groups.ensure_group("PAPER")
        self.assertNotEqual(old, new)
        self.assertEqual(new.name, groups.group_name("PAPER"))
        self.assertTrue(old.name.endswith("(v0)"))


class TestMaterials(unittest.TestCase):
    def setUp(self):
        reset_scene()

    def test_material_per_finish(self):
        cat = registry.get_catalog()
        for s in cat.filter(collection="Demo Capsule"):
            mat, warnings = material.build_material(s)
            self.assertEqual(warnings, [], s.name)
            grp = material.sticker_group_node(mat)
            self.assertIsNotNone(grp, s.name)
            self.assertTrue(grp.inputs["Base Color"].is_linked)
            self.assertTrue(grp.inputs["Alpha"].is_linked)
            if F.ROLE_NORMAL in s.textures:
                self.assertTrue(grp.inputs["Normal Color"].is_linked, s.name)
            if s.finish == "HOLO":
                self.assertTrue(grp.inputs["Spectrum Color"].is_linked)
                self.assertTrue(grp.inputs["Holo Mask"].is_linked)
            if s.finish == "GLITTER":
                self.assertTrue(grp.inputs["Glitter Mask"].is_linked)
            imgs = [n.image for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage"]
            for img in imgs:
                if img.filepath.endswith(("normal.png", "holomask.png", "glitter.png")):
                    self.assertEqual(img.colorspace_settings.name, "Non-Color", img.name)

    def test_lenticular_frames(self):
        s = registry.get_catalog().get("demo_lenticular_eye")
        mat, _ = material.build_material(s)
        coords = [n for n in mat.node_tree.nodes
                  if n.bl_idname == "ShaderNodeGroup" and n.node_tree.name.endswith("Lenticular Coords")]
        self.assertEqual(len(coords), 1)
        self.assertEqual(coords[0].inputs["Frames"].default_value, 2.0)
        self.assertAlmostEqual(P.sticker_aspect(s), 1.0)

    def test_lenticular_cs2_mode(self):
        # CS2 lenticular = holo-style lookup: mask + spectrum, no frame strip.
        from cs_sticker.library.catalog import Sticker
        tex = os.path.join(utils.CORE_LIBRARY_DIR, "textures")
        s = Sticker(id="lenti", name="Lenti", collection="X", finish="LENTICULAR", textures={
            "base": os.path.join(tex, "demo_holo_rings_color.png"),
            "holomask": os.path.join(tex, "demo_holo_rings_holomask.png"),
            "holospectrum": os.path.join(tex, "demo_holo_rings_holospectrum.png"),
        })
        mat, warnings = material.build_material(s)
        self.assertEqual(warnings, [])
        trees = [n.node_tree.name for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeGroup"]
        self.assertIn("CS2 Holo Coords", trees)
        self.assertNotIn("CS2 Lenticular Coords", trees)
        grp = material.sticker_group_node(mat)
        self.assertTrue(grp.inputs["Spectrum Color"].is_linked)
        self.assertTrue(grp.inputs["Holo Mask"].is_linked)
        self.assertAlmostEqual(P.sticker_aspect(s), 1.0)

    def test_emission_mask(self):
        from cs_sticker.library.catalog import Sticker
        tex = os.path.join(utils.CORE_LIBRARY_DIR, "textures")
        s = Sticker(id="glow", name="Glow", collection="X", finish="PAPER", textures={
            "base": os.path.join(tex, "demo_paper_star_color.png"),
            "emission": os.path.join(tex, "demo_glitter_heart_glitter.png"),
        })
        mat, warnings = material.build_material(s)
        self.assertEqual(warnings, [])
        self.assertTrue(material.sticker_group_node(mat).inputs["Emission Mask"].is_linked)

    def test_glitter_flake_texture(self):
        from cs_sticker.library.catalog import Sticker
        tex = os.path.join(utils.CORE_LIBRARY_DIR, "textures")
        textures = {
            "base": os.path.join(tex, "demo_glitter_heart_color.png"),
            "glitter": os.path.join(tex, "demo_glitter_heart_glitter.png"),
        }
        mat, _ = material.build_material(Sticker(id="g1", name="G1", collection="X", finish="GLITTER",
                                                 textures=dict(textures)))
        grp = material.sticker_group_node(mat)
        self.assertFalse(grp.inputs["Flake Normal"].is_linked)
        self.assertEqual(grp.inputs["Use Flake Texture"].default_value, 0.0)

        textures["flakes"] = os.path.join(tex, "demo_foil_shield_normal.png")
        mat, warnings = material.build_material(Sticker(id="g2", name="G2", collection="X", finish="GLITTER",
                                                        textures=textures))
        self.assertEqual(warnings, [])
        grp = material.sticker_group_node(mat)
        self.assertTrue(grp.inputs["Flake Normal"].is_linked)
        self.assertEqual(grp.inputs["Use Flake Texture"].default_value, 1.0)
        node = grp.inputs["Flake Normal"].links[0].from_node
        self.assertEqual(node.extension, "REPEAT")
        self.assertEqual(node.image.colorspace_settings.name, "Non-Color")
        self.assertTrue(node.inputs["Vector"].is_linked)
        for name in ("Flake Mask", "Flake Normal 2", "Flake Mask 2"):
            self.assertTrue(grp.inputs[name].is_linked, name)
        second = grp.inputs["Flake Normal 2"].links[0].from_node
        self.assertNotEqual(second.inputs["Vector"].links[0].from_socket.name,
                            node.inputs["Vector"].links[0].from_socket.name)

    def test_wear_mask_wiring(self):
        from cs_sticker.library.catalog import Sticker
        tex = os.path.join(utils.CORE_LIBRARY_DIR, "textures")
        s = Sticker(id="worn", name="Worn", collection="X", finish="FOIL", textures={
            "base": os.path.join(tex, "demo_foil_shield_color.png"),
            "normal": os.path.join(tex, "demo_foil_shield_normal.png"),
            "wearmask": os.path.join(tex, "demo_glitter_heart_glitter.png"),
            "scratches": os.path.join(tex, "demo_holo_rings_holomask.png"),
        }, params={"Wear Bias": 2.04, "Wear Scratches": 0.5})
        mat, warnings = material.build_material(s)
        self.assertEqual(warnings, [])
        grp = material.sticker_group_node(mat)
        self.assertTrue(grp.inputs["Wear Mask"].is_linked)
        self.assertTrue(grp.inputs["Scratches"].is_linked)
        self.assertEqual(grp.inputs["Use Wear Mask"].default_value, 1.0)
        self.assertAlmostEqual(grp.inputs["Wear Bias"].default_value, 2.04, places=5)
        self.assertAlmostEqual(grp.inputs["Wear Scratches"].default_value, 0.5, places=5)

    def test_steep_face_cutoff(self):
        s = registry.get_catalog().get("demo_paper_star")
        mat, _ = material.build_material(s)
        ramp = next(n for n in mat.node_tree.nodes if n.label == material.STEEP_FACES_LABEL)
        self.assertTrue(ramp.outputs["Result"].is_linked)
        self.assertTrue(material.sticker_group_node(mat).inputs["Alpha"].is_linked)

    def test_gold_legacy_tint_params(self):
        from cs_sticker.library.catalog import Sticker
        base = {"base": os.path.join(utils.CORE_LIBRARY_DIR, "textures", "demo_paper_star_color.png")}
        params = {"Gold Tint": [1.0, 0.68, 0.0, 1.0], "Foil Tint": [1.0, 0.68, 0.0, 1.0],
                  "Tint Amount": 1.0, "Tint Saturation": 0.1}
        mat, _ = material.build_material(
            Sticker(id="cs2_9_sig_gold", name="sig", collection="X", finish="GOLD", textures=base, params=params))
        grp = material.sticker_group_node(mat)
        self.assertAlmostEqual(grp.inputs["Tint Saturation"].default_value, 0.1, 4)
        self.assertAlmostEqual(grp.inputs["Tint Amount"].default_value, 1.0, 4)
        self.assertAlmostEqual(grp.inputs["Gold Tint"].default_value[1], 0.68, 4)
        foil, _ = material.build_material(
            Sticker(id="cs2_9_foil", name="f", collection="X", finish="FOIL", textures=base, params=params))
        self.assertAlmostEqual(material.sticker_group_node(foil).inputs["Foil Tint"].default_value[2], 0.0, 4)

    def test_wear_seed_per_sticker(self):
        from cs_sticker.library.catalog import Sticker
        base = {"base": os.path.join(utils.CORE_LIBRARY_DIR, "textures", "demo_paper_star_color.png")}

        def seed(sid, params=None):
            mat, _ = material.build_material(
                Sticker(id=sid, name=sid, collection="X", finish="PAPER", textures=base, params=params or {}))
            return material.sticker_group_node(mat).inputs["Wear Seed"].default_value

        self.assertAlmostEqual(seed("cs2_1_a"), material.sticker_seed("cs2_1_a"), places=4)
        self.assertNotAlmostEqual(seed("cs2_1_a"), seed("cs2_2_b"), places=3)
        self.assertEqual(material.sticker_seed("x"), material.sticker_seed("x"))
        self.assertAlmostEqual(seed("cs2_3_c", {"Wear Seed": 7.0}), 7.0, places=5)

    def test_wear_mask_order_render(self):
        """Low mask values wear off first: with Wear 0.5 the left half
        (mask 0.1) is gone, the right half (mask 0.9) stays."""
        from cs_sticker.library.catalog import Sticker
        with tempfile.TemporaryDirectory() as root:
            def png(name, fill):
                img = bpy.data.images.new(name, 16, 16)
                img.pixels = [v for i in range(256) for v in fill(i % 16)]
                img.filepath_raw = os.path.join(root, name + ".png")
                img.file_format = "PNG"
                img.save()
                bpy.data.images.remove(img)
                return os.path.join(root, name + ".png")

            base = png("base", lambda x: (1.0, 1.0, 1.0, 1.0))
            mask = png("mask", lambda x: (0.1, 0.1, 0.1, 1.0) if x < 8 else (0.9, 0.9, 0.9, 1.0))
            s = Sticker(id="order", name="Order", collection="X", finish="PAPER",
                        textures={"base": base, "wearmask": mask}, params={"Wear": 0.5})
            mat, warnings = material.build_material(s)
            self.assertEqual(warnings, [])

            bpy.ops.mesh.primitive_plane_add(size=2.0)
            plane = bpy.context.active_object
            plane.data.materials.append(mat)
            cam_data = bpy.data.cameras.new("cam")
            cam_data.type = "ORTHO"
            cam_data.ortho_scale = 2.0
            cam = bpy.data.objects.new("cam", cam_data)
            cam.location = (0, 0, 3)
            bpy.context.scene.collection.objects.link(cam)
            scene = bpy.context.scene
            scene.camera = cam
            scene.render.engine = "CYCLES"
            scene.cycles.samples = 4
            scene.cycles.device = "CPU"
            scene.render.film_transparent = True
            scene.render.resolution_x = scene.render.resolution_y = 16
            scene.render.resolution_percentage = 100
            scene.render.image_settings.file_format = "PNG"
            scene.render.image_settings.color_mode = "RGBA"
            scene.render.filepath = os.path.join(root, "out.png")
            bpy.ops.render.render(write_still=True)
            out = bpy.data.images.load(scene.render.filepath)
            px = list(out.pixels)
            alpha = lambda x, y: px[(y * 16 + x) * 4 + 3]
            self.assertLess(alpha(3, 8), 0.1)
            self.assertGreater(alpha(12, 8), 0.9)

    def test_mask_background_not_zero(self):
        """Katowice 2019 masks are 4/255 outside the shape (#14): the
        background must still be cut out, in the material and the thumb."""
        from cs_sticker.library import thumbs
        from cs_sticker.library.catalog import Sticker
        bg = 4.0 / 255.0
        with tempfile.TemporaryDirectory() as root:
            def png(name, fill):
                img = bpy.data.images.new(name, 16, 16)
                img.pixels = [v for i in range(256) for v in fill(i % 16)]
                img.filepath_raw = os.path.join(root, name + ".png")
                img.file_format = "PNG"
                img.save()
                bpy.data.images.remove(img)
                return os.path.join(root, name + ".png")

            base = png("base", lambda x: (1.0, 0.0, 0.0, 1.0))
            mask = png("mask", lambda x: (0.8, 0.8, 0.8, 1.0) if 4 <= x < 12 else (bg, bg, bg, 1.0))
            s = Sticker(id="kat", name="Kat", collection="X", finish="PAPER",
                        textures={"base": base, "wearmask": mask})
            mat, warnings = material.build_material(s)
            self.assertEqual(warnings, [])
            shape = next(n for n in mat.node_tree.nodes if n.label == "Sticker Shape")
            self.assertAlmostEqual(shape.inputs[2].default_value, -bg * utils.MASK_SHAPE_GAIN, places=2)

            px = thumbs.compose(s, 16)
            self.assertLess(px[8, 1, 3], 0.01)       # outside: cut
            self.assertGreater(px[8, 8, 3], 0.99)    # inside: kept

            # Gold tint reaches the thumbnail (#15): red base turns gold.
            gold = Sticker(id="atl", name="Atl", collection="X", finish="GOLD",
                           textures={"base": base, "wearmask": mask},
                           params={"Gold Tint": [1.0, 0.9036, 0.49, 1.0], "Tint Amount": 1.0,
                                   "Tint Saturation": 0.04})
            r, g, b = thumbs.compose(gold, 16)[8, 8, :3]
            self.assertGreater(g / r, 0.6)
            self.assertGreater(g, b)

    def test_mask_floor(self):
        import numpy as np
        self.assertEqual(utils.mask_floor(np.zeros((16, 16))), 0.0)
        self.assertAlmostEqual(utils.mask_floor(np.full((16, 16), 4 / 255)), 4 / 255)
        # Shape reaching the corners is not a background.
        self.assertEqual(utils.mask_floor(np.full((16, 16), 0.3)), 0.0)

    def test_thumbnail(self):
        from cs_sticker.library import thumbs
        holo = registry.get_catalog().get("demo_holo_rings")
        px = thumbs.compose(holo, 64)
        self.assertEqual(px.shape, (64, 64, 4))
        self.assertLess(px[..., 3].min(), 0.01)      # cut out
        self.assertGreater(px[..., 3].max(), 0.99)
        with tempfile.TemporaryDirectory() as root:
            path = thumbs.build(holo, os.path.join(root, "t.png"), 64)
            self.assertTrue(os.path.isfile(path))
        self.assertEqual(thumbs.cache_path(holo), thumbs.cache_path(holo))
        self.assertNotEqual(thumbs.cache_path(holo),
                            thumbs.cache_path(registry.get_catalog().get("demo_paper_star")))
        # No temporary images left behind in the user's file.
        self.assertFalse([i for i in bpy.data.images if i.name.startswith("cs_sticker_thumb")])
        # Drawing queues a missing thumbnail; the timer builds the cache file.
        cached = thumbs.cache_path(holo)
        if os.path.isfile(cached):
            os.remove(cached)
        registry.preview_icon(holo)
        self.assertIn(holo, registry._thumb_queue)
        while registry._thumb_queue:
            registry._build_thumbs()
        self.assertTrue(os.path.isfile(cached))

    def test_missing_textures_fallback(self):
        from cs_sticker.library.catalog import Sticker
        s = Sticker(id="ghost", name="Ghost", collection="X", finish="HOLO",
                    textures={"base": "C:/nope/base.png", "holomask": "C:/nope/mask.png"})
        mat, warnings = material.build_material(s)
        self.assertTrue(any("required" in w for w in warnings))
        self.assertTrue(any("not found" in w for w in warnings))
        imgs = [n.image.name for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage"]
        self.assertEqual(imgs, [material.MISSING_IMAGE_NAME])

    def test_shared_material(self):
        s = registry.get_catalog().get("demo_paper_star")
        a, _ = material.build_material(s, unique=False)
        b, _ = material.build_material(s, unique=False)
        c, _ = material.build_material(s, unique=True)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class TestPlacement(unittest.TestCase):
    def setUp(self):
        reset_scene()

    def test_orientation_matrix(self):
        m = P.orientation_matrix(Vector((1, 2, 3)), Vector((1, 0, 0)))
        self.assertAlmostEqual((m.to_3x3() @ Vector((0, 0, 1)) - Vector((1, 0, 0))).length, 0, 5)
        self.assertAlmostEqual((m.to_3x3() @ Vector((0, 1, 0)) - Vector((0, 0, 1))).length, 0, 5)
        self.assertAlmostEqual((m.translation - Vector((1, 2, 3))).length, 0, 5)
        # Floor: normal parallel to world up must not degenerate.
        m = P.orientation_matrix(Vector(), Vector((0, 0, 1)), math.radians(90))
        self.assertAlmostEqual(abs(m.to_3x3().determinant()), 1.0, 5)

    def test_spawn_surface(self):
        cube = add_cube()
        bpy.context.scene.cursor.location = (3, 0.2, 0.1)  # beside the +X face
        for s in registry.get_catalog().filter(collection="Demo Capsule"):
            select_sticker(s.id)
            cube.select_set(True)
            bpy.context.view_layer.objects.active = cube
            result = bpy.ops.cs_sticker.spawn(mode="SURFACE")
            self.assertEqual(result, {"FINISHED"}, s.name)
            obj = bpy.context.active_object
            self.assertTrue(utils.is_sticker(obj))
            self.assertEqual(obj[utils.PROP_STICKER_FINISH], s.finish)
            self.assertEqual([m.type for m in obj.modifiers], ["SUBSURF", "SHRINKWRAP", "NODES"])
            self.assertEqual(obj.modifiers[1].target, cube)
            self.assertEqual(obj.parent, cube)
            loc = obj.matrix_world.translation
            self.assertAlmostEqual(loc.x, 1.0, 4, s.name)
            normal = obj.matrix_world.to_3x3() @ Vector((0, 0, 1))
            self.assertAlmostEqual(normal.normalized().x, 1.0, 4)
            # Evaluated mesh lies on the cube face.
            dg = bpy.context.evaluated_depsgraph_get()
            ev = obj.evaluated_get(dg)
            xs = [(ev.matrix_world @ v.co).x for v in ev.data.vertices]
            self.assertGreater(len(xs), 4)
            for x in xs:
                width = P.sticker_width(bpy.context.scene.cs_sticker_place, cube)
                self.assertAlmostEqual(x, 1.0 + P.surface_offset(bpy.context.scene.cs_sticker_place, width), 3)
        self.assertEqual(len(bpy.data.collections[utils.STICKER_COLLECTION_NAME].objects), 7)

    def test_scenes_keep_their_stickers(self):
        cube = add_cube()
        bpy.context.scene.cursor.location = (3, 0.2, 0.1)
        select_sticker("demo_paper_star")
        cube.select_set(True)
        bpy.context.view_layer.objects.active = cube
        self.assertEqual(bpy.ops.cs_sticker.spawn(mode="SURFACE"), {"FINISHED"})
        first = bpy.context.scene
        mine = set(first.objects)
        second = bpy.data.scenes.new("Second")
        try:
            with bpy.context.temp_override(scene=second, view_layer=second.view_layers[0]):
                coll = utils.sticker_collection(bpy.context)
                self.assertIs(utils.sticker_collection(bpy.context), coll)
            self.assertFalse(mine & set(second.objects))
            self.assertNotIn(coll, list(first.collection.children_recursive))
            self.assertIn(coll, list(second.collection.children_recursive))
            self.assertEqual(set(first.objects), mine)
        finally:
            bpy.data.scenes.remove(second)

    def test_relative_size(self):
        settings = bpy.context.scene.cs_sticker_place
        cube = add_cube()
        cube.scale = (18.85, 1.0, 1.0)  # ~37.7 units long, like a CS2 rifle in Source units
        bpy.context.view_layer.update()
        self.assertEqual(settings.size_mode, "RELATIVE")
        self.assertAlmostEqual(P.sticker_width(settings, cube), 37.7 * 0.065, 3)
        self.assertAlmostEqual(P.sticker_width(settings, None), settings.size)
        settings.size_mode = "ABSOLUTE"
        self.assertAlmostEqual(P.sticker_width(settings, cube), settings.size)
        settings.size_mode = "RELATIVE"
        select_sticker("demo_paper_star")
        cube.select_set(True)
        bpy.context.view_layer.objects.active = cube
        bpy.context.scene.cursor.location = (0, 0, 5)
        self.assertEqual(bpy.ops.cs_sticker.spawn(mode="SURFACE"), {"FINISHED"})
        obj = bpy.context.active_object
        xs = [v.co.x for v in obj.data.vertices]
        self.assertAlmostEqual(max(xs) - min(xs), 37.7 * 0.065, 3)
        self.assertAlmostEqual(obj.modifiers[1].offset, 37.7 * 0.065 * 0.01, 5)

    def test_projection_outermost_and_clipped(self):
        """Decal projection: lands on the outer surface of a raised plate and
        marks the part that hangs past the target's edge."""
        reset_scene()
        mesh = bpy.data.meshes.new("stepped")
        mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0),
                          (-0.1, -0.2, 0.05), (0.3, -0.2, 0.05), (0.3, 0.2, 0.05), (-0.1, 0.2, 0.05)],
                         [], [(0, 1, 2, 3), (4, 5, 6, 7)])
        base = bpy.data.objects.new("stepped", mesh)
        bpy.context.scene.collection.objects.link(base)
        bpy.context.view_layer.update()
        settings = bpy.context.scene.cs_sticker_place
        settings.size_mode = "ABSOLUTE"
        settings.size = 0.6
        sticker = registry.get_catalog().get("demo_paper_star")
        # Centered on the base, partly over the plate: plate wins.
        m = P.orientation_matrix(Vector((0, 0, 0)), Vector((0, 0, 1)))
        ob, _ = P.create_sticker_object(bpy.context, sticker, settings, base, m)
        ev = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
        zs = [(ev.matrix_world @ v.co).z for v in ev.data.vertices if abs(v.co.x - 0.1) < 0.15 and abs(v.co.y) < 0.15]
        self.assertTrue(zs and min(zs) > 0.04, zs[:5])
        # Hanging past the edge: off-surface points are marked.
        m = P.orientation_matrix(Vector((0.95, 0, 0)), Vector((0, 0, 1)))
        edge, _ = P.create_sticker_object(bpy.context, sticker, settings, base, m)
        ev = edge.evaluated_get(bpy.context.evaluated_depsgraph_get())
        attr = ev.data.attributes.get(material.UNPROJECTED_ATTRIBUTE)
        self.assertIsNotNone(attr)
        flags = [d.value for d in attr.data]
        self.assertTrue(0 < sum(flags) < len(flags))
        settings.property_unset("size_mode")
        settings.property_unset("size")

    def test_reset_placement(self):
        settings = bpy.context.scene.cs_sticker_place
        settings.size_mode = "ABSOLUTE"
        settings.size_relative = 12.0
        settings.subdiv_levels = 2
        settings.offset_factor = 0.5
        settings.unique_material = not settings.unique_material
        bpy.ops.cs_sticker.reset_placement()
        for prop in ("size_mode", "size_relative", "subdiv_levels", "offset_factor", "unique_material"):
            self.assertFalse(settings.is_property_set(prop), prop)
        self.assertEqual(settings.size_mode, "RELATIVE")
        self.assertAlmostEqual(settings.size_relative, 6.5, 4)
        self.assertEqual(settings.subdiv_levels, 7)
        self.assertAlmostEqual(settings.offset_factor, 1.0, 4)

    def test_spawn_requires_target(self):
        select_sticker("demo_paper_star")
        with self.assertRaises(RuntimeError):
            bpy.ops.cs_sticker.spawn(mode="SURFACE")

    def test_manual_and_constraint(self):
        cube = add_cube()
        bpy.context.scene.cs_sticker_place.attach = "CONSTRAINT"
        select_sticker("demo_foil_shield")
        self.assertEqual(bpy.ops.cs_sticker.spawn(mode="MANUAL"), {"FINISHED"})
        manual = bpy.context.active_object
        self.assertIsNone(manual.parent)
        self.assertEqual(manual.modifiers[P.MOD_SHRINKWRAP].target, cube)

        cube.select_set(True)
        bpy.context.view_layer.objects.active = cube
        bpy.context.scene.cursor.location = (0, 0, 5)
        self.assertEqual(bpy.ops.cs_sticker.spawn(mode="SURFACE"), {"FINISHED"})
        obj = bpy.context.active_object
        self.assertEqual(obj.constraints[0].type, "CHILD_OF")
        self.assertAlmostEqual(obj.matrix_world.translation.z, 1.0, 4)

        # Constraint keeps the sticker on the moving surface.
        cube.location.x += 2
        bpy.context.view_layer.update()
        self.assertAlmostEqual(obj.matrix_world.translation.x, 2.0, 4)

    def test_raycast_skips_stickers(self):
        cube = add_cube()
        hit = P.raycast_surfaces(bpy.context, Vector((0, 0, 10)), Vector((0, 0, -1)), [cube])
        self.assertIsNotNone(hit)
        self.assertAlmostEqual(hit[1].z, 1.0, 4)
        self.assertAlmostEqual(hit[2].z, 1.0, 4)
        select_sticker("demo_paper_star")
        bpy.ops.cs_sticker.spawn(mode="MANUAL")
        self.assertNotIn(bpy.context.active_object, P.surface_candidates(bpy.context))

    def test_rotate_operator(self):
        add_cube()
        select_sticker("demo_paper_star")
        bpy.ops.cs_sticker.spawn(mode="MANUAL")
        obj = bpy.context.active_object
        before = obj.matrix_world.copy()
        bpy.ops.cs_sticker.rotate(angle=math.radians(90))
        x_after = obj.matrix_world.to_3x3() @ Vector((1, 0, 0))
        y_before = before.to_3x3() @ Vector((0, 1, 0))
        self.assertAlmostEqual((x_after - y_before).length, 0, 4)


class TestUserLibrary(unittest.TestCase):
    def test_user_path_and_render(self):
        reset_scene()
        prefs = utils.get_prefs()
        with tempfile.TemporaryDirectory() as root:
            cap = os.path.join(root, "My Capsule")
            os.makedirs(cap)
            # Copy a demo texture under an exported-looking name.
            src = os.path.join(utils.CORE_LIBRARY_DIR, "textures", "demo_paper_star_color.png")
            with open(src, "rb") as a, open(os.path.join(cap, "lucky_star_color_png_0a1b2c3d.png"), "wb") as b:
                b.write(a.read())
            prefs.user_path = root  # triggers refresh
            items = [i for i in bpy.context.window_manager.cs_sticker.items if i.source == "USER"]
            self.assertEqual([(i.name, i.collection) for i in items], [("Lucky Star", "My Capsule")])

            # Filters
            state = bpy.context.window_manager.cs_sticker
            state.filter_collection = "My Capsule"
            self.assertEqual(registry.selected_sticker(bpy.context).name, "Lucky Star")
            state.filter_collection = "ALL"
            state.search = "zzz"
            self.assertEqual(len(state.items), 0)
            state.search = "star"
            self.assertEqual(sorted(i.name for i in state.items), ["Demo Star", "Lucky Star"])
            state.search = ""
            prefs.user_path = ""
        self.assertFalse(any(i.source == "USER" for i in bpy.context.window_manager.cs_sticker.items))

    def test_list_is_capped(self):
        reset_scene()
        prefs = utils.get_prefs()
        src = os.path.join(utils.CORE_LIBRARY_DIR, "textures", "demo_paper_star_color.png")
        with tempfile.TemporaryDirectory() as root:
            n = registry.MAX_LIST_ITEMS + 50
            entries = [{"name": f"Bulk {i:04d}", "collection": "Bulk", "textures": {"base": src}}
                       for i in range(n)]
            with open(os.path.join(root, "catalog.json"), "w") as fh:
                json.dump({"stickers": entries}, fh)
            prefs.user_path = root
            state = bpy.context.window_manager.cs_sticker
            self.assertEqual(len(state.items), registry.MAX_LIST_ITEMS)
            self.assertEqual(registry.match_count(), n + 7)  # + core demo set
            state.search = "bulk 0049"
            self.assertEqual([i.name for i in state.items], ["Bulk 0049"])
            state.search = ""
            prefs.user_path = ""


if __name__ == "__main__":
    unittest.main()
