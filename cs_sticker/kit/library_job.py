# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Run an export script (export_cs2_*.py) in the background.

The scripts clear their --out folder, so they never get the user's folder:
they write to <library>_new, and only a finished export moves into the
library. Failed or cancelled runs leave the library untouched. No bpy."""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading

CATALOG = "catalog.json"
MARKER = "_export_running"    # marks a staging folder as ours
EXPORTED = "_exported.txt"    # files of the last export, everything else belongs to the user
S2V_NAMES = ("Source2Viewer-CLI.exe", "Source2Viewer-CLI")
STEP = re.compile(r"^(\d+)/(\d+)\s+(.*)")


class LibraryError(Exception):
    """Message for the user."""


def python_exe():
    """Blender's own Python (sys.executable is Blender itself)."""
    names = ("python.exe",) if os.name == "nt" else (f"python3.{sys.version_info[1]}", "python3")
    for name in names:
        path = os.path.join(sys.prefix, "bin", name)
        if os.path.isfile(path):
            return path
    raise LibraryError("Blender's Python was not found")


def check_target(path):
    """The folder must be new, empty or already a library."""
    if not path:
        raise LibraryError("Set a library folder first")
    if not os.path.isabs(path) or os.path.dirname(path) == path:
        raise LibraryError("Choose a folder, not a whole drive")
    if os.path.isdir(path) and os.listdir(path) and not os.path.isfile(os.path.join(path, CATALOG)):
        raise LibraryError("The folder holds other files, choose an empty one")


class Job:
    def __init__(self, script, target, args=()):
        self.target = os.path.normpath(target)
        check_target(self.target)
        self.staging = self.target + "_new"
        self.script, self.args = script, list(args)
        self.line, self.step, self.steps = "Starting ...", 0, 0
        self.tail = []
        self.proc = None
        self.cancelled = False

    def start(self):
        if os.path.exists(self.target + "_old"):
            raise LibraryError(f"Remove or rename this folder first: {self.target}_old")
        if os.path.exists(self.staging):
            # Only a folder this class made is cleared.
            if not os.path.isfile(os.path.join(self.staging, MARKER)):
                raise LibraryError(f"Remove or rename this folder first: {self.staging}")
            shutil.rmtree(self.staging)
        os.makedirs(self.staging)
        open(os.path.join(self.staging, MARKER), "w").close()
        cmd = [python_exe(), "-u", self.script, "--out", self.staging, *self.args]
        for name in S2V_NAMES:
            tool = os.path.join(self.target, "_tools", name)
            if os.path.isfile(tool):
                cmd += ["--s2v", tool]
                break
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                     env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **flags)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        with self.proc.stdout as out:
            for line in out:
                line = line.strip()
                if not line:
                    continue
                self.tail = (self.tail + [line])[-20:]
                self.line = line
                if m := STEP.match(line):
                    self.step, self.steps = int(m[1]), int(m[2])

    @property
    def running(self):
        return self.proc is not None and (self.proc.poll() is None or self._reader.is_alive())

    def cancel(self):
        """Stop the script and the Source2Viewer it started."""
        self.cancelled = True
        if self.proc is None or self.proc.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(self.proc.pid, signal.SIGTERM)
        self.proc.wait(timeout=10)

    def finish(self):
        """After the process ended: take over the export, or raise LibraryError."""
        try:
            if self.cancelled:
                raise LibraryError("Cancelled, the library is unchanged")
            if self.proc.returncode != 0:
                raise LibraryError(self.tail[-1] if self.tail else f"Export failed ({self.proc.returncode})")
            try:
                with open(os.path.join(self.staging, CATALOG), encoding="utf-8") as fh:
                    json.load(fh)
            except (OSError, ValueError) as exc:
                raise LibraryError("The export wrote no valid catalog") from exc
        except LibraryError:
            shutil.rmtree(self.staging, ignore_errors=True)
            raise
        take_over(self.staging, self.target)    # on failure the finished export stays in staging
        shutil.rmtree(self.staging, ignore_errors=True)


def _files(folder):
    """Relative paths of all files below folder."""
    return [os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/")
            for root, _dirs, names in os.walk(folder) for name in names]


def _keep_own_files(old, target):
    """Bring files the user added to exported folders (e.g. own patches) back.
    Without a list of the last export every file missing in the new one counts."""
    try:
        with open(os.path.join(old, EXPORTED), encoding="utf-8") as fh:
            exported = set(fh.read().splitlines())
    except OSError:
        exported = set()
    for name in _files(old):
        dst = os.path.join(target, name)
        if name not in exported and not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(os.path.join(old, name), dst)


def take_over(staging, target):
    """Move the exported entries into target. Replaced entries are kept
    aside until all moves worked; the user's other files stay."""
    old = target + "_old"
    if os.path.exists(old):
        raise LibraryError(f"Remove or rename this folder first: {old}")
    names = _files(staging)
    with open(os.path.join(staging, EXPORTED), "w", encoding="utf-8") as fh:
        fh.write("\n".join(names))
    os.makedirs(target, exist_ok=True)
    os.makedirs(old)
    moved = []
    try:
        for name in os.listdir(staging):
            if name == MARKER:
                continue
            dst = os.path.join(target, name)
            had = os.path.exists(dst)
            if had:
                os.rename(dst, os.path.join(old, name))
            moved.append((name, had))
            os.rename(os.path.join(staging, name), dst)
    except OSError as exc:
        for name, had in reversed(moved):
            dst = os.path.join(target, name)
            if os.path.exists(dst):
                os.rename(dst, os.path.join(staging, name))
            if had:
                os.rename(os.path.join(old, name), dst)
        os.rmdir(old)
        raise LibraryError(f"Library is in use, the new export waits in {staging}: {exc}") from exc
    try:
        _keep_own_files(old, target)
    except OSError as exc:
        raise LibraryError(f"Library updated, but your own files are still in {old}: {exc}") from exc
    shutil.rmtree(old, ignore_errors=True)
