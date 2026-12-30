# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Preferences buttons: Update Add-on, Create/Update Library, links; update popup.

    kit = buttons.Kit(prefix="cs_chicken", ...)
    kit.register(standalone=host is None) / kit.unregister()
    kit.draw_update(layout) / kit.draw_library(layout) / kit.draw_links(layout)

Threads and processes only write plain attributes; everything that touches
Blender runs in a timer on the main thread."""

import importlib.util
import json
import os
import shutil
import threading
import time
import tomllib

import bpy

from . import library_job, updater

DAY = 24 * 3600
POPUP = "cs_update_popup"    # driver_namespace key: only one add-on shows its popup at a time
CS2_DIR = "Counter-Strike Global Offensive"


def manifest_version(addon_dir):
    """A suite (cs.blend) ships its modules without manifest and updates them itself."""
    try:
        with open(os.path.join(addon_dir, "blender_manifest.toml"), "rb") as fh:
            return tomllib.load(fh)["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "0.0.0"


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type in {"PREFERENCES", "VIEW_3D"}:
                area.tag_redraw()


class Kit:
    def __init__(self, prefix, title, package, version, addon_dir, repo="", asset="", protected=(),
                 user_path=lambda: "", script="", library_path=lambda: "", on_library=lambda: None,
                 size_hint="", settings=lambda: None, website="", export_args=()):
        self.__dict__.update({k: v for k, v in locals().items() if k != "self"})
        self.standalone = False
        self.blender = tuple(bpy.app.version)    # threads must not read bpy
        self.release = None          # newest release when it is newer than this one
        self.update_text = ""
        self.update_error = False
        self.installed = ""          # version waiting for a restart
        self.job = None
        self.library_text = ""
        self.library_error = False
        self._thread = None
        self._result = None
        self._cs2 = (None, "")     # (custom folder, found game folder)
        self.classes = _operators(self)

    # -- register ----------------------------------------------------------------

    def register(self, standalone=True):
        self.standalone = standalone
        for cls in self.classes:
            bpy.utils.register_class(cls)
        if standalone and self.repo and not bpy.app.background:
            bpy.app.timers.register(self._daily_check, first_interval=5.0)

    def unregister(self):
        for timer in (self._daily_check, self._popup, self._poll_update, self._poll_library):
            if bpy.app.timers.is_registered(timer):
                bpy.app.timers.unregister(timer)
        if self.job is not None:
            self.job.cancel()
            shutil.rmtree(self.job.staging, ignore_errors=True)
            self.job = None
        for cls in reversed(self.classes):
            bpy.utils.unregister_class(cls)

    # -- update ------------------------------------------------------------------

    @property
    def busy(self):
        return self._thread is not None

    def _cache(self):
        folder = self.user_path()
        return os.path.join(folder, "update_check.json") if folder else ""

    def _daily_check(self):
        """At most one automatic check a day; needs a user folder to remember it."""
        cache = self._cache()
        if not cache or not bpy.app.online_access or self.busy:
            return None
        last = self._read_cache().get("checked", 0)
        if not isinstance(last, (int, float)) or not 0 <= time.time() - last < DAY:
            self.check(popup=True)
        return None

    def _read_cache(self):
        try:
            with open(self._cache(), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_cache(self, **values):
        if cache := self._cache():
            try:
                data = {**self._read_cache(), **values}
                with open(cache, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
            except OSError:
                pass

    def _popup(self):
        """Tell the user about a new version, once per version."""
        if self.release is None:
            return None
        space, window = bpy.app.driver_namespace, bpy.context.window_manager.windows[0]
        if time.time() - space.get(POPUP, 0) < 60:
            return 5.0    # another add-on's popup is open
        with bpy.context.temp_override(window=window):
            getattr(bpy.ops, self.prefix).update_popup("INVOKE_DEFAULT")
        self._write_cache(announced=self.release["version"])
        return None

    def _run(self, work):
        def body():
            try:
                self._result = (work(), None)
            except updater.UpdateError as exc:
                self._result = (None, str(exc))
            except Exception as exc:  # never leave the button stuck
                self._result = (None, f"Unexpected error: {exc}")
        self._result, self.update_error = None, False
        self._thread = threading.Thread(target=body, daemon=True)
        self._thread.start()
        bpy.app.timers.register(self._poll_update, first_interval=0.2)

    # cs.blend overrides the next three: it updates several packages at once
    def find(self):
        """The newer release or None (runs in a thread)."""
        release = updater.latest_release(self.repo, self.asset)
        return release if updater.is_newer(release["version"], self.version) else None

    def apply(self, release):
        """Install it (runs in a thread)."""
        updater.install(release, self.addon_dir, self.package, self.protected, self.blender)

    def news(self):
        """Lines of the popup."""
        return (f"{self.title} {self.release['version']} is available",
                f"Installed: {self.version}. Your library is kept.")

    def check(self, popup=False):
        self.update_text, self._announce = "Checking ...", popup
        self._run(lambda: ("check", self.find()))

    def install(self):
        release = self.release
        self.update_text = f"Installing {release['version']} ..."
        self._run(lambda: self.apply(release) or ("install", release))

    def _poll_update(self):
        if self._thread.is_alive():
            return 0.2
        self._thread = None
        value, error = self._result
        if error:
            self.update_text, self.update_error = error, True
        elif value[0] == "install":
            self.installed, self.release = value[1]["version"], None
            self.update_text = f"{self.installed} installed, restart Blender"
        else:
            self.release = value[1]
            self.update_text = f"{self.release['version']} is available" if self.release else "Up to date"
            self._write_cache(checked=time.time())
            if self.release and self._announce and self._read_cache().get("announced") != self.release["version"]:
                bpy.app.timers.register(self._popup, first_interval=0.1)
        _redraw()
        return None

    def draw_update(self, layout):
        """Only standalone: under a host the suite updates as a whole."""
        if not self.standalone:
            return
        col = layout.column(align=True)
        if self.release and not self.busy:
            col.operator(f"{self.prefix}.update_install", icon="IMPORT",
                         text=f"Update to {self.release['version']}")
        else:
            col.operator(f"{self.prefix}.update_check", icon="FILE_REFRESH")
        text = self.update_text
        if not self.repo:
            text = "No public release yet"
        elif not bpy.app.online_access:
            text = "Needs Allow Online Access in Preferences > System"
        if text:
            col.label(text=text, icon="ERROR" if self.update_error else "INFO")

    def draw_links(self, layout):
        row = layout.row()
        if self.repo:
            row.operator("wm.url_open", text="GitHub", icon="URL").url = f"https://github.com/{self.repo}"
        if self.website:
            row.operator("wm.url_open", text="ed3n.gallery", icon="WORLD").url = self.website

    # -- library -----------------------------------------------------------------

    def cs2_folder(self, again=False):
        """game/csgo of the chosen or detected CS2, "" if there is none."""
        custom = bpy.path.abspath(getattr(self.settings(), "cs2_path", "") or "")
        if again or self._cs2[0] != custom:
            self._cs2 = (custom, self._find_cs2(custom))
        return self._cs2[1]

    def _find_cs2(self, custom):
        if custom:    # a wrong folder must not silently fall back to Steam's
            for sub in ("", "csgo", os.path.join("game", "csgo"), os.path.join(CS2_DIR, "game", "csgo")):
                path = os.path.normpath(os.path.join(custom, sub))
                if os.path.isfile(os.path.join(path, "pak01_dir.vpk")):
                    return path
            return ""
        try:
            spec = importlib.util.spec_from_file_location("cs_export_script", self.script)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.find_cs2()
        except (SystemExit, Exception):    # the scripts exit when there is no CS2
            return ""

    def draw_cs2(self, layout):
        """Folder field, with an error when there is no CS2."""
        settings = self.settings()
        layout.prop(settings, "cs2_path", placeholder="Found automatically" if self.cs2_folder() else "")
        if not self.cs2_folder():
            col = layout.column(align=True)
            col.alert = True
            col.label(text="No CS2 in this folder" if settings.cs2_path else "CS2 was not found", icon="ERROR")
            col.label(text=f"Choose the folder \"{CS2_DIR}\"", icon="BLANK1")

    def needs(self):
        """[(text, ok)] shown before an export starts."""
        game = self.cs2_folder()
        out = [(f"CS2: {game}", True)] if game else [("CS2 was not found", False)]
        path = self.library_path()
        tool = any(os.path.isfile(os.path.join(path, "_tools", n)) or shutil.which(n) for n in library_job.S2V_NAMES)
        if tool:
            out.append(("Source2Viewer is there", True))
        elif bpy.app.online_access:
            out.append(("Downloads Source2Viewer from GitHub", True))
        else:
            out.append(("Source2Viewer download needs Allow Online Access", False))
        parent = path
        while not os.path.isdir(parent) and os.path.dirname(parent) != parent:
            parent = os.path.dirname(parent)
        if os.path.isdir(parent):
            free = shutil.disk_usage(parent).free / 2 ** 30
            out.append((f"Needs {self.size_hint}, {free:.0f} GB free", True))
        return out

    def start_library(self):
        args = ["--cs2", self.cs2_folder(), *self.export_args]
        if bpy.app.online_access:
            args.append("--download-s2v")
        job = library_job.Job(self.script, self.library_path(), args)
        job.start()
        self.job, self.library_text, self.library_error = job, "", False
        bpy.app.timers.register(self._poll_library, first_interval=0.5)

    def _poll_library(self):
        if self.job.running:
            _redraw()
            return 0.5
        job, self.job = self.job, None
        try:
            job.finish()
            self.library_text, self.library_error = "Library is up to date", False
            self.on_library()
        except library_job.LibraryError as exc:
            self.library_text, self.library_error = str(exc), not job.cancelled
        _redraw()
        return None

    def draw_library(self, layout):
        col = layout.column(align=True)
        if self.job is not None:
            row = col.row(align=True)
            done = max(self.job.step - 1, 0) / self.job.steps if self.job.steps else 0.0
            text = f"Step {self.job.step} of {self.job.steps}" if self.job.steps else "Running"
            row.progress(factor=done, text=text)
            row.operator(f"{self.prefix}.library_cancel", text="", icon="X")
            col.label(text=self.job.line)
            return
        exists = os.path.isfile(os.path.join(self.library_path(), library_job.CATALOG))
        col.operator(f"{self.prefix}.library_export", icon="IMPORT",
                     text="Update Library" if exists else "Create Library")
        if self.library_text:
            col.label(text=self.library_text, icon="ERROR" if self.library_error else "INFO")


def _operators(kit):
    class Check(bpy.types.Operator):
        """Look for a newer release on GitHub"""
        bl_idname = f"{kit.prefix}.update_check"
        bl_label = "Check for Update"
        bl_options = {"INTERNAL"}

        @classmethod
        def poll(cls, context):
            return bool(kit.standalone and kit.repo and bpy.app.online_access and not kit.busy
                        and not kit.installed)

        def execute(self, context):
            kit.check()
            return {"FINISHED"}

    class Install(bpy.types.Operator):
        """Download the new version and replace the add-on's code. Exported libraries stay"""
        bl_idname = f"{kit.prefix}.update_install"
        bl_label = "Update Add-on"
        bl_options = {"INTERNAL"}

        @classmethod
        def poll(cls, context):
            return bool(kit.standalone and kit.release and bpy.app.online_access and not kit.busy
                        and kit.job is None)

        def execute(self, context):
            kit.install()
            return {"FINISHED"}

    class Popup(bpy.types.Operator):
        """A new version is available"""
        bl_idname = f"{kit.prefix}.update_popup"
        bl_label = f"{kit.title} Update"
        bl_options = {"INTERNAL"}

        @classmethod
        def poll(cls, context):
            return kit.release is not None

        def invoke(self, context, event):
            bpy.app.driver_namespace[POPUP] = time.time()
            return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Update Now",
                                                              cancel_default=True)

        def draw(self, context):
            col = self.layout.column(align=True)
            for i, line in enumerate(kit.news() if kit.release else ()):
                col.label(text=line, icon="BLANK1" if i else "IMPORT")
            col.label(text="Later: Preferences > Add-ons", icon="BLANK1")

        def cancel(self, context):
            bpy.app.driver_namespace.pop(POPUP, None)

        def execute(self, context):
            self.cancel(context)
            if not Install.poll(context):
                self.report({"WARNING"}, "Not possible right now, use the add-on preferences")
                return {"CANCELLED"}
            kit.install()
            return {"FINISHED"}

    class Export(bpy.types.Operator):
        """Export the library from your own CS2 installation into the library folder"""
        bl_idname = f"{kit.prefix}.library_export"
        bl_label = "Create / Update Library"
        bl_options = {"INTERNAL"}

        @classmethod
        def poll(cls, context):
            return kit.job is None and not kit.busy

        def invoke(self, context, event):
            kit.cs2_folder(again=True)
            return context.window_manager.invoke_props_dialog(self, width=480, confirm_text="Start")

        def draw(self, context):
            layout = self.layout
            layout.label(text=f"Folder: {kit.library_path()}", icon="FILE_FOLDER")
            kit.draw_cs2(layout)
            col = layout.column(align=True)
            for text, ok in kit.needs():
                if text != "CS2 was not found":    # draw_cs2 says it
                    col.label(text=text, icon="CHECKMARK" if ok else "ERROR")
            col.label(text="Valve's assets: for your own use only", icon="INFO")

        def execute(self, context):
            missing = [text for text, ok in kit.needs() if not ok]
            if missing:
                self.report({"ERROR"}, "; ".join(missing))
                return {"CANCELLED"}
            try:
                kit.start_library()
            except (library_job.LibraryError, OSError) as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            return {"FINISHED"}

    class Cancel(bpy.types.Operator):
        """Stop the export. The library stays as it was"""
        bl_idname = f"{kit.prefix}.library_cancel"
        bl_label = "Cancel Export"
        bl_options = {"INTERNAL"}

        @classmethod
        def poll(cls, context):
            return kit.job is not None

        def execute(self, context):
            kit.job.cancel()
            return {"FINISHED"}

    upper = kit.prefix.replace("_", "").upper()
    for cls, name in ((Check, "update_check"), (Install, "update_install"), (Popup, "update_popup"), (Export, "library_export"),
                      (Cancel, "library_cancel")):
        cls.__name__ = cls.__qualname__ = f"{upper}_OT_{name}"
    return (Check, Install, Popup, Export, Cancel) if kit.script else (Check, Install, Popup)
