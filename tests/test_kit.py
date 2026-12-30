# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Update and library buttons: wiring in the add-on. Shared: agent-kit
blender/addon_tools, never edit the copies in tests/."""

import glob
import importlib
import os
import tempfile
import time
import unittest
from unittest import mock

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.basename(os.path.dirname(glob.glob(os.path.join(ROOT, "cs_*", "blender_manifest.toml"))[0]))
utils = importlib.import_module(PACKAGE + ".utils")
library_job = importlib.import_module(PACKAGE + ".kit.library_job")
updater = importlib.import_module(PACKAGE + ".kit.updater")
KIT = importlib.import_module(PACKAGE + ".preferences").KIT
OPS = getattr(bpy.ops, KIT.prefix)
RELEASE = {"version": "99.0.0", "url": "", "digest": ""}


def drain(poll):
    until = time.time() + 20
    while poll() is not None and time.time() < until:
        time.sleep(0.05)


class UpdateTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(KIT, "repo", KIT.repo or "owner/not-public-yet")
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        KIT.release, KIT.update_text, KIT.standalone = None, "", True

    def test_version_comes_from_the_manifest(self):
        self.assertNotEqual(KIT.version, "0.0.0")

    def test_no_network_without_online_access(self):
        self.assertFalse(bpy.app.online_access)    # factory startup
        self.assertFalse(OPS.update_check.poll())
        with mock.patch.object(updater, "_open") as net:
            KIT._daily_check()
        net.assert_not_called()

    def test_check_offers_newer_release(self):
        for version, offered in (("99.0.0", True), (KIT.version, False)):
            with mock.patch.object(updater, "latest_release", return_value={**RELEASE, "version": version}):
                KIT.check()
                drain(KIT._poll_update)
            self.assertEqual(KIT.release is not None, offered)

    def test_error_is_shown(self):
        with mock.patch.object(updater, "latest_release", side_effect=updater.UpdateError("nope")):
            KIT.check()
            drain(KIT._poll_update)
        self.assertEqual((KIT.update_text, KIT.update_error, KIT.busy), ("nope", True, False))

    def test_popup_once_per_version(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(KIT, "user_path", lambda: tmp), \
                mock.patch.object(updater, "latest_release", return_value=RELEASE), \
                mock.patch.object(bpy.app.timers, "register") as register:
            for announced, expected in (("", True), ("99.0.0", False)):
                KIT._write_cache(announced=announced)
                register.reset_mock()
                KIT.check(popup=True)
                drain(KIT._poll_update)
                self.assertEqual(mock.call(KIT._popup, first_interval=0.1) in register.mock_calls, expected)
            self.assertIn("checked", KIT._read_cache())

    def test_host_mode_has_no_update(self):
        KIT.standalone, KIT.release = False, RELEASE
        KIT.draw_update(None)    # draws nothing
        self.assertFalse(OPS.update_install.poll())


@unittest.skipUnless(KIT.script, "no library to export")
class LibraryTest(unittest.TestCase):
    def test_custom_cs2_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = os.path.join(tmp, "Counter-Strike Global Offensive", "game", "csgo")
            os.makedirs(game)
            try:
                utils.prefs().cs2_path = tmp
                self.assertEqual(KIT.cs2_folder(again=True), "")    # no fallback to Steam
                self.assertIn(("CS2 was not found", False), KIT.needs())
                self.assertRaises(RuntimeError, OPS.library_export)
                self.assertIsNone(KIT.job)
                open(os.path.join(game, "pak01_dir.vpk"), "w").close()
                for folder in (tmp, os.path.dirname(os.path.dirname(game)), os.path.dirname(game), game):
                    utils.prefs().cs2_path = folder
                    self.assertEqual(os.path.normcase(KIT.cs2_folder(again=True)), os.path.normcase(game))
            finally:
                utils.prefs().cs2_path = ""

    def test_default_library_folder(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(utils, "DEFAULT_LIBRARY_DIR", tmp):
            old = utils.prefs().user_path
            try:
                utils.prefs().user_path = ""
                self.assertEqual(utils.user_library_dir(), tmp)
                utils.prefs().user_path = os.path.join(tmp, "own")
                self.assertEqual(utils.library_target(), os.path.join(tmp, "own"))
            finally:
                utils.prefs().user_path = old

    def test_exporter_ships_and_library_refreshes(self):
        self.assertTrue(os.path.isfile(KIT.script))
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "x.py")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write("import sys\nprint('1/1 x')\nopen(sys.argv[2] + '/catalog.json', 'w').write('{}')\n")
            lib = os.path.join(tmp, "lib")
            old = utils.prefs().user_path
            utils.prefs().user_path = lib
            try:
                with mock.patch.object(KIT, "script", script), mock.patch.object(KIT, "_cs2", ("", tmp)), mock.patch.object(KIT, "on_library") as refresh:
                    KIT.start_library()
                    drain(KIT._poll_library)
                refresh.assert_called_once()
                self.assertTrue(os.path.isfile(os.path.join(lib, library_job.CATALOG)))
            finally:
                utils.prefs().user_path = old


if __name__ == "__main__":
    unittest.main()
