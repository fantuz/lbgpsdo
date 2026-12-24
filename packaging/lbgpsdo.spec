# PyInstaller specification for the desktop app and the two standalone CLIs
# (lbgpsdo, and lbe142x for the LBE-1420/1421/1423).
# packaging/build.py runs it; see docs/desktop.md.

import sys
from pathlib import Path
from runpy import run_path

root = Path(SPECPATH).parent
version = run_path(str(root / "packaging" / "release.py"))["VERSION"]
assets = root / "assets"

# lbgpsdo_hid imports hid (and hidraw on Linux) inside a function and the
# simulated clock only when asked for, so name them explicitly.
hidden = [ "hid", "lbgpsdo_sim" ]
if sys.platform.startswith("linux"):
    hidden.append("hidraw")

# Not needed by either program; keeps the downloads small.
common_excludes = [ "unittest", "pydoc", "doctest", "lib2to3", "pytest", "setuptools", "pkg_resources" ]

gui = Analysis(
    [ str(root / "lbgpsdo_gui.py") ],
    pathex = [ str(root) ],
    hiddenimports = hidden,
    datas = [ ( str(assets / "icon.png"), "assets" ) ],
    excludes = common_excludes,
)
cli = Analysis(
    [ str(root / "lbgpsdo.py") ],
    pathex = [ str(root) ],
    hiddenimports = hidden,
    excludes = common_excludes + [ "tkinter", "_tkinter" ],
)
# lbe142x also uses the classic tool's clock identity and write checks.
lbe = Analysis(
    [ str(root / "lbe142x.py") ],
    pathex = [ str(root) ],
    hiddenimports = hidden + [ "lbgpsdo" ],
    excludes = common_excludes + [ "tkinter", "_tkinter" ],
)

icon = str(assets / ( "icon.ico" if sys.platform == "win32" else "icon.icns" ))

# The Python of the build machines carries debug symbols; strip them on Linux
# (halves the download). macOS keeps them, stripping would break signatures.
strip = sys.platform.startswith("linux")

if sys.platform == "darwin":
    # A macOS app is a folder (onedir) inside an .app bundle.
    exe = EXE(PYZ(gui.pure), gui.scripts, [], name = "lbgpsdo-gui", console = False,
              exclude_binaries = True, upx = False, icon = icon)
    coll = COLLECT(exe, gui.binaries, gui.datas, name = "lbgpsdo-gui", upx = False)
    app = BUNDLE(
        coll,
        name = "lbgpsdo.app",
        icon = icon,
        bundle_identifier = "io.github.fantuz.lbgpsdo",
        version = version,
        info_plist = {
            "CFBundleName": "lbgpsdo",
            "CFBundleDisplayName": "lbgpsdo",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "NSHighResolutionCapable": True,
            # The window polls the clock every two seconds; App Nap would
            # stretch those timers while the window is in the background.
            "NSAppSleepDisabled": True,
            "NSHumanReadableCopyright": "GNU GPL version 3 or later",
        },
    )
else:
    # One self-contained file per program on Windows and Linux.
    EXE(PYZ(gui.pure), gui.scripts, gui.binaries, gui.datas, [], name = "lbgpsdo-gui",
        console = False, upx = False, strip = strip, icon = icon if sys.platform == "win32" else None)

EXE(PYZ(cli.pure), cli.scripts, cli.binaries, cli.datas, [], name = "lbgpsdo",
    console = True, upx = False, strip = strip, icon = icon if sys.platform == "win32" else None)
EXE(PYZ(lbe.pure), lbe.scripts, lbe.binaries, lbe.datas, [], name = "lbe142x",
    console = True, upx = False, strip = strip, icon = icon if sys.platform == "win32" else None)
