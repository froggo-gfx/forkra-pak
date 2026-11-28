# -*- mode: python ; coding: utf-8 -*-
import argparse
import os
import pathlib
import shutil
import sys
from importlib.metadata import PackageNotFoundError
from PyInstaller.utils.hooks import collect_all, copy_metadata

# shortcut: macOS and Linux are untested.
if sys.platform != "win32":
    raise SystemExit("Forkra builds only on Windows for now.")

sys.path.insert(0, SPECPATH)
import fontra
from fontrapak import __version__ as appVersion
from scripts.build_desktop import fetch_sdk_if_missing, finish_app

# Arguments after `--`.
parser = argparse.ArgumentParser()
parser.add_argument("--type", choices=["standalone", "browser"], default="standalone")
isBrowser = parser.parse_args().type == "browser"
appName = "Forkra Browser" if isBrowser else "Forkra"

fontraPackage = pathlib.Path(fontra.__file__).resolve().parent
if not (fontraPackage / "client/editor.html").is_file():
    raise SystemExit("No client bundle: run pip install -r requirements.txt")


def buildWindowsVersionResource():
    from PyInstaller.utils.win32.versioninfo import (
        VSVersionInfo,
        FixedFileInfo,
        StringFileInfo,
        StringTable,
        StringStruct,
        VarFileInfo,
        VarStruct,
    )

    major, minor, patch = [int(v) for v in appVersion.split(".")]

    return VSVersionInfo(
        ffi=FixedFileInfo(
            filevers=(major, minor, patch, 0),
            prodvers=(major, minor, patch, 0),
            mask=0x3F,
            flags=0x0,
            OS=0x4,
            fileType=0x1,
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "040904B0",
                        [
                            StringStruct("CompanyName", "Forkra contributors"),
                            StringStruct("FileDescription", appName),
                            StringStruct("FileVersion", appVersion),
                            StringStruct("InternalName", appName),
                            StringStruct(
                                "LegalCopyright", "© Google LLC, Just van Rossum, Forkra contributors"
                            ),
                            StringStruct("OriginalFilename", f"{appName}.exe"),
                            StringStruct("ProductName", appName),
                            StringStruct("ProductVersion", appVersion),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )


datas = []
binaries = []
hiddenimports = []

modules_to_collect_all = [
    "fontra",
    "fontra_compile",
    "fontra_glyphs",
    "fontra_rcjk",
    "cffsubr",
    "openstep_plist",
    "glyphsLib.data",
]
for module_name in modules_to_collect_all:
    tmp_ret = collect_all(module_name)
    datas += tmp_ret[0]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]
    try:
        datas += copy_metadata(module_name)
    except PackageNotFoundError:
        print("no metadata for", module_name)

datas += [("fontrapak/assets", "fontrapak/assets")]

if sys.platform == "win32" and not isBrowser:
    fetch_sdk_if_missing()
    webview2Sdk = pathlib.Path("fontrapak/webview2_sdk")
    datas += [(str(path), "fontrapak/webview2_sdk") for path in webview2Sdk.iterdir()]
    tmp_ret = collect_all("comtypes")
    datas += tmp_ret[0]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]


datas += [("icon/ForkraIcon.ico", "icon")]
datas += [("style/*.qss", "style")]

binaries_to_add = ["sr-aef"]
for binary_name in binaries_to_add:
    binaries.append(
        [
            shutil.which(binary_name)
            or shutil.which(binary_name, path=os.path.dirname(sys.executable)),
            ".",
        ]
    )


# Only reached via fontMath's fallback for a missing _version.py; setuptools_scm pulls in
# setuptools, whose runtime hook costs 0.24 s per process.
EXCLUDED_MODULES = [
    "setuptools_scm",
    "vcs_versioning",
    "setuptools",
    "pkg_resources",
    "_distutils_hack",
    "pytest",
    "_pytest",
]

block_cipher = None


a = Analysis(
    ["ForkraBrowser.py" if isBrowser else "FontraPakMain.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES + (["comtypes"] if isBrowser else []),
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=appName,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch="universal2",
        codesign_identity=None,
        entitlements_file=None,
        icon="icon/ForkraIcon.ico",
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name=appName,
    )
    app = BUNDLE(
        coll,
        name=f"{appName}.app",
        icon="icon/ForkraIcon.icns",
        bundle_identifier="io.github.froggo-gfx.forkra",
        version=fontraVersion,
        info_plist={
            "CFBundleDocumentTypes": [
                dict(
                    CFBundleTypeExtensions=[
                        "ttf",
                        "otf",
                        "woff",
                        "woff2",
                        "ttx",
                        "designspace",
                        "glyphs",
                        "yaml",
                    ],
                    CFBundleTypeRole="Editor",
                ),
                dict(
                    CFBundleTypeExtensions=[
                        "ufo",
                        "glyphspackage",
                        "fontra",
                        "rcjk",
                    ],
                    CFBundleTypeRole="Editor",
                    LSTypeIsPackage=True,
                ),
            ],
        },
    )
elif sys.platform == "win32":
    # One-folder build: too large to unpack on every launch.
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=appName,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon="icon/ForkraIcon.ico",
        version=buildWindowsVersionResource(),
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        name=appName,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name=appName if sys.platform == "win32" else "fontrapak",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon="icon/ForkraIcon.ico",
        version=buildWindowsVersionResource() if sys.platform == "win32" else None,
    )


finish_app(
    pathlib.Path(DISTPATH) / appName,
    fontraPackage,
    "pyinstaller FontraPak.spec -y" + (" -- --type browser" if isBrowser else ""),
)
