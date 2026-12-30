# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 ed3n
"""Update an installed add-on from its public GitHub release.

Only the code is swapped. Protected folders (exported game libraries) are
never read, moved or deleted. No bpy in here."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import tomllib
import urllib.error
import urllib.request
import zipfile

API = "https://api.github.com/repos/{repo}/releases/latest"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "blender-addon-updater"}
MAX_BYTES = 200 * 2 ** 20    # code only, a full build never comes from GitHub


class UpdateError(Exception):
    """Message for the user."""


class NoRelease(UpdateError):
    """The repo has no public release (yet)."""


def parse_version(text):
    """"v1.2.3" -> (1, 2, 3); UpdateError for anything else."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise UpdateError(f"Unexpected version: {text}")
    return tuple(int(n) for n in m.groups())


def is_newer(latest, installed):
    return parse_version(latest) > parse_version(installed)


def _open(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30)


def latest_release(repo, asset):
    """{"version", "url", "digest"} of the newest public release."""
    try:
        with _open(API.format(repo=repo)) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NoRelease("No public release yet") from exc
        if exc.code in (403, 429):
            raise UpdateError("GitHub limit reached, try again later") from exc
        raise UpdateError(f"GitHub answered with error {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise UpdateError(f"GitHub not reachable: {exc}") from exc
    found = next((a for a in data.get("assets", ()) if a.get("name") == asset), None)
    if found is None:
        raise UpdateError(f"Release {data.get('tag_name')} has no {asset}")
    url = found.get("browser_download_url", "")
    if not url.startswith(f"https://github.com/{repo}/releases/download/"):
        raise UpdateError("Unexpected download address")
    parse_version(data["tag_name"])
    return {"version": data["tag_name"].lstrip("v"), "url": url, "digest": found.get("digest") or ""}


def download(release, path):
    digest, size = hashlib.sha256(), 0
    try:
        with _open(release["url"]) as resp, open(path, "wb") as fh:
            while chunk := resp.read(1 << 16):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise UpdateError("Download is larger than expected")
                digest.update(chunk)
                fh.write(chunk)
    except OSError as exc:
        raise UpdateError(f"Download failed: {exc}") from exc
    if release["digest"] and release["digest"] != "sha256:" + digest.hexdigest():
        raise UpdateError("Download is damaged (checksum differs)")


def _under(rel, folders):
    rel = rel.lower()
    return any(rel == f.lower() or rel.startswith(f.lower() + "/") for f in folders)


def check_zip(path, package, version, protected=(), blender=()):
    """Raise UpdateError unless the zip is exactly this package and version
    and runs in this Blender (version tuple)."""
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                parts = name.replace("\\", "/").split("/")
                if parts[0] != package or ".." in parts or ":" in name:
                    raise UpdateError(f"Unexpected file in the zip: {name}")
                if _under("/".join(parts[1:]).rstrip("/"), protected):
                    raise UpdateError(f"The zip contains library files: {name}")
            if zf.testzip():
                raise UpdateError("The zip is damaged")
            manifest = tomllib.loads(zf.read(f"{package}/blender_manifest.toml").decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise UpdateError("Not a valid add-on zip") from exc
    if manifest.get("id") != package or manifest.get("version") != version:
        raise UpdateError("The zip does not match the release")
    needs = parse_version(manifest.get("blender_version_min", "0.0.0"))
    if blender and tuple(blender) < needs:
        raise UpdateError(f"{version} needs Blender {needs[0]}.{needs[1]} or newer")


def _files(root, protected=()):
    """Relative paths of all files under root, protected folders left out."""
    out = []
    for folder, dirs, names in os.walk(root):
        rel = os.path.relpath(folder, root).replace(os.sep, "/")
        prefix = "" if rel == "." else rel + "/"
        dirs[:] = [d for d in dirs if not _under(prefix + d, protected)]
        out += [prefix + n for n in names if not _under(prefix + n, protected)]
    return out


def _copy(src, dst, names):
    for name in names:
        target = os.path.join(dst, name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(os.path.join(src, name), target)


def _remove(root, names):
    for name in names:
        path = os.path.join(root, name)
        if os.path.exists(path):
            os.remove(path)


def swap_code(addon_dir, zip_path, package, protected=()):
    """Replace the code in addon_dir by the (checked) zip; restores the old
    code when anything fails."""
    with tempfile.TemporaryDirectory(prefix="cs_update_") as tmp:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(tmp)
        new_dir, backup = os.path.join(tmp, package), os.path.join(tmp, "_backup")
        new, old = _files(new_dir), _files(addon_dir, protected)
        _copy(addon_dir, backup, old)
        try:
            _remove(addon_dir, old)
            _copy(new_dir, addon_dir, new)
        except OSError as exc:
            _remove(addon_dir, new)
            _copy(backup, addon_dir, old)
            raise UpdateError(f"Update failed, the old version is back: {exc}") from exc


def is_checkout(addon_dir):
    """Running from a git checkout: an update would overwrite the sources."""
    return os.path.exists(os.path.join(os.path.dirname(os.path.realpath(addon_dir)), ".git"))


def install(release, addon_dir, package, protected=(), blender=()):
    if is_checkout(addon_dir):
        raise UpdateError("Runs from a git checkout, update it with git")
    with tempfile.TemporaryDirectory(prefix="cs_download_") as tmp:
        path = os.path.join(tmp, "addon.zip")
        download(release, path)
        check_zip(path, package, release["version"], protected, blender)
        swap_code(addon_dir, path, package, protected)
