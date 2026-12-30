#!/usr/bin/env python3
"""Restore only the missing optional runtime resources from the exact upstream 0.3.31 release.
Do not replace the newly built app executable, existing DLLs, signatures or settings.
The upstream release is fetched by CI, never committed to this repository.
"""
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path, PurePosixPath

SHA = "ef0e22d08af3a2d11727ac6c492fc15bf927467ee806b36224d6d8c3c3e1c1bc"
PREFIX = "Payload/Madeira.app/"
MANIFEST = "release-supplement-r2.json"
PINS = {"wine": "4ec486a8f78b8f86c10a611867a9d7b7bd704731",
        "FEX": "2c82c74e2aa7f773ef5177b7a227ad0e747c7138",
        "dxmt": "2f3a076ed1b2fc7b9bc30dbc0cc499fa8c08641a"}
DIRS = ("obelisk-guestfiles/", "Frameworks/ObeliskCore.framework/",
        "Frameworks/DXMTNative.framework/", "arm64ec-windows/extra-modules/",
        "openal/", "opencl/", "vulkan/aarch64-windows/")
FILES = {"gl/libMetalCLCompiler.dylib", "gl/libMetalCL.dylib", "gl/libMetalCL.version",
         "gl/libwinemetalgl.dylib", "gl/libwinemetalgl.version",
         "gl/libvulkan_metalvulkan.dylib", "gl/libvulkan_metalvulkan.version",
         "gl/libvulkan_kosmickrisp-26.2.4.dylib",
         "d3d12/libmetalirconverter-4.0.3.dylib",
         "x86_64-vcruntime/mfc140.dll", "x86_64-vcruntime/mfc140u.dll",
         "arm64ec-windows/dbgcore-optin.dll", "i386-windows/kerberos.dll"}
REQUIRED = FILES | {"Frameworks/ObeliskCore.framework/ObeliskCore",
    "Frameworks/DXMTNative.framework/DXMTNative", "obelisk-guestfiles/runtime-id.txt",
    "obelisk-guestfiles/wine/bin/wine", "openal/i386-windows/OpenAL32.dll",
    "openal/arm64ec-windows/OpenAL32.dll", "opencl/arm64ec-windows/opencl.dll",
    "opencl/arm64ec-windows/metalcl.dll", "vulkan/aarch64-windows/winevulkan.dll",
    "vulkan/aarch64-windows/vulkan-1.dll"}

def selected(path):
    return (path in FILES or path.startswith(DIRS)) and "/_CodeSignature/" not in path

def sources(archive):
    seen = {}
    for entry in archive.infolist():
        if entry.is_dir() or not entry.filename.startswith(PREFIX):
            continue
        p = entry.filename[len(PREFIX):]
        if not selected(p):
            continue
        posix = PurePosixPath(p)
        if posix.is_absolute() or p != str(posix) or ".." in posix.parts or "\\" in p or p in seen:
            raise ValueError("unsafe or duplicated path")
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise ValueError("unexpected symlink")
        if not entry.file_size:
            # Some Wine data files are empty by design.
            pass
        seen[p] = entry
    if not REQUIRED <= seen.keys():
        raise ValueError("upstream archive lacks required optional resources: " + str(sorted(REQUIRED - seen.keys())))
    if sum(p.startswith("arm64ec-windows/extra-modules/") for p in seen) != 279:
        raise ValueError("unexpected extra-module inventory")
    if sum(p.startswith("obelisk-guestfiles/") for p in seen) != 958:
        raise ValueError("unexpected Obelisk inventory")
    return seen

def stage(source, app):
    for folder, sha in PINS.items():
        actual = subprocess.check_output(["git", "rev-parse", f"HEAD:{folder}"], text=True).strip()
        if actual != sha:
            raise ValueError("upstream runtime pin changed: " + folder)
    with source.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
            raise ValueError("unexpected upstream IPA SHA-256")
    added = []
    with zipfile.ZipFile(source) as archive:
        seen = sources(archive)
        for p, entry in seen.items():
            dest = app / p
            if dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as src, dest.open("xb") as target:
                shutil.copyfileobj(src, target)
            os.chmod(dest, (entry.external_attr >> 16) & 0o777 or 0o644)
            added.append(p)
    # All native code is re-signed before the app; this does not alter the Wine DLLs.
    for p in added:
        if p.endswith(".dylib") and not p.startswith("obelisk-guestfiles/"):
            subprocess.run(["codesign", "--force", "--sign", "-", str(app / p)], check=True)
    for name in ["ObeliskCore", "DXMTNative"]:
        subprocess.run(["codesign", "--force", "--sign", "-", str(app / "Frameworks" / (name + ".framework"))], check=True)
    (app / MANIFEST).write_text(json.dumps({"source_sha256": SHA, "paths": sorted(seen),
        "added": sorted(added)}, indent=2) + "\n")
    print(f"Restored {len(added)} optional upstream runtime files, existing files unchanged")

def verify(ipa):
    with zipfile.ZipFile(ipa) as z:
        manifest = json.loads(z.read(PREFIX + MANIFEST))
        paths = set(manifest["paths"])
        present = set(z.namelist())
        if manifest["source_sha256"] != SHA or not REQUIRED <= paths or not all(selected(p) for p in paths):
            raise ValueError("invalid release supplement manifest")
        if any(PREFIX + p not in present for p in paths):
            raise ValueError("missing release supplement files")
        if sum(p.startswith("arm64ec-windows/extra-modules/") for p in paths) != 279:
            raise ValueError("extra-module inventory incomplete")
        if sum(p.startswith("obelisk-guestfiles/") for p in paths) != 958:
            raise ValueError("Obelisk inventory incomplete")
        print(f"Verified {len(paths)} optional release runtime paths")

if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("action", choices=["inspect", "stage", "verify"])
    a.add_argument("source", type=Path)
    a.add_argument("app", type=Path, nargs="?")
    v = a.parse_args()
    if v.action == "inspect":
        with zipfile.ZipFile(v.source) as z:
            print(f"Upstream optional paths: {len(sources(z))}")
    elif v.action == "stage":
        stage(v.source, v.app)
    else:
        verify(v.source)
