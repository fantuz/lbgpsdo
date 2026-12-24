#!/usr/bin/env python3
"""
Build the desktop app and the standalone CLIs for this computer.

    python -m pip install -r packaging/requirements-build.txt
    python packaging/build.py --smoke-test

Writes dist/lbgpsdo-<version>-<system>-<arch>.zip (Windows, macOS) or
.tar.gz (Linux). With --smoke-test the packaged programs are run before the
archive is made: the window drives a simulated clock, and the CLI writes to
and reads back from a simulated clock. On Linux the window needs a display;
CI runs this script under xvfb-run.
"""

import argparse
import base64
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
from importlib import metadata
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"
VERSION = run_path(str(ROOT / "packaging" / "release.py"))["VERSION"]
SYSTEM = { "win32": "windows", "darwin": "macos" }.get(sys.platform, "linux")
ARCH = { "amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64" }.get(platform.machine().lower(), platform.machine().lower())
NAME = "lbgpsdo-%s-%s-%s" % ( VERSION, SYSTEM, ARCH )
EXE = ".exe" if SYSTEM == "windows" else ""


def run(cmd, **kwargs):
    print("+ " + " ".join(str(c) for c in cmd), flush = True)
    return subprocess.run([ str(c) for c in cmd ], check = True, **kwargs)


def pyinstaller():
    env = dict(os.environ, PYINSTALLER_CONFIG_DIR = str(BUILD / "pyinstaller-cache"))
    run([ sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
          "--distpath", DIST / "pyinstaller", "--workpath", BUILD / "pyinstaller",
          ROOT / "packaging" / "lbgpsdo.spec" ], cwd = ROOT, env = env)


def programs():
    """
    :returns: (bundle to ship, window program, lbgpsdo CLI, lbe142x CLI)
    """

    out = DIST / "pyinstaller"
    clis = ( out / ( "lbgpsdo" + EXE ), out / ( "lbe142x" + EXE ) )
    if SYSTEM == "macos":
        gui = out / "lbgpsdo.app"
        return ( gui, gui / "Contents" / "MacOS" / "lbgpsdo-gui" ) + clis
    return ( out / ( "lbgpsdo-gui" + EXE ), out / ( "lbgpsdo-gui" + EXE ) ) + clis


def smoke_test(gui_exe, cli, lbe):
    work = Path(tempfile.mkdtemp(prefix = "lbgpsdo-build-smoke-"))
    env = dict(os.environ, LBGPSDO_BACKUPS = str(work / "backups"))
    env.pop("LBGPSDO_SIMULATE", None)

    def cli_run(*args, simulate = None, expect = 0):
        e = dict(env)
        if simulate:
            e['LBGPSDO_SIMULATE'] = simulate
        print("+ %slbgpsdo %s" % ( "LBGPSDO_SIMULATE=%s " % simulate if simulate else "", " ".join(args) ), flush = True)
        r = subprocess.run([ str(cli) ] + list(args), env = e, capture_output = True, text = True, timeout = 120)
        if r.returncode != expect:
            sys.stdout.write(r.stdout[-3000:])
            sys.stderr.write(r.stderr[-3000:])
            raise SystemExit("lbgpsdo %s exited with %d, expected %d" % ( " ".join(args), r.returncode, expect ))
        return r.stdout

    if cli_run("--version").split()[-1] != VERSION:
        raise SystemExit("the packaged CLI reports another version")
    plan = json.loads(cli_run("compute", "--f1", "10e6", "--f2", "25e6", "--json"))
    assert plan['valid'] and plan['freq']['fout2']['exact'] == "25000000/1", plan
    # Real hidapi: no clock on a build machine, but the library must load.
    checks = json.loads(_doctor(cli, env))
    hidapi = [ c for c in checks if c['check'] == "hidapi" ]
    if not hidapi or hidapi[0]['status'] != "ok":
        raise SystemExit("hidapi does not load in the packaged CLI: %r" % checks)
    print("hidapi: " + hidapi[0]['detail'])
    # Writes go to a simulated clock only.
    out = json.loads(cli_run("compute", "-I", "-O", "--f1", "10e6", "--f2", "27e6", "--level", "16", "--json",
                             simulate = "ublox7"))
    assert out['written'] and out['verified'], out
    status = json.loads(cli_run("status", "--json", simulate = "ublox7"))
    assert status[0]['status']['pll_lock'] and not status[0]['status']['sat_lock'], status
    gps = json.loads(cli_run("gps", "--poll", "--duration", "1", "--json", simulate = "ublox7"))
    assert gps['summary']['fix_ok'] and gps['summary']['satellites']['used'] == 9, gps['summary']
    # The clock's flag says unlocked, the receiver has a fix: --receiver judges by the fix.
    cli_run("status", "--check", simulate = "ublox7", expect = 3)
    status = json.loads(cli_run("status", "--receiver", "--check", "--json", simulate = "ublox7"))
    assert status[0]['status']['locked'] and status[0]['receiver']['fix_ok'], status
    tests = json.loads(cli_run("selftest", "--json", simulate = "ublox7"))
    checks = { c['check']: c['status'] for c in tests[0]['checks'] }
    assert checks['lock'] == "ok" and checks['reference accuracy'] == "ok", checks
    result = json.loads(cli_run("gps", "--survey", "1", "--interval", "0.5", "--json", simulate = "ublox7"))
    assert result['summary']['samples'] == 3 and result['summary']['fix_percent'] == 100, result['summary']

    # lbe142x: real hidapi through the adapter; no clock on a build machine.
    print("+ lbe142x --version / list --json", flush = True)
    r = subprocess.run([ str(lbe), "--version" ], env = env, capture_output = True, text = True, timeout = 120)
    if r.returncode != 0 or r.stdout.split()[-1] != VERSION:
        raise SystemExit("the packaged lbe142x does not start: %r %r" % ( r.stdout, r.stderr[-2000:] ))
    r = subprocess.run([ str(lbe), "list", "--json" ], env = env, capture_output = True, text = True, timeout = 120)
    if r.returncode != 0 or json.loads(r.stdout) != []:
        raise SystemExit("lbe142x list failed in the packaged build: %r %r" % ( r.stdout, r.stderr[-2000:] ))

    report = work / "gui-smoke.txt"
    cmd = [ str(gui_exe), "--smoke-test", "--require-hidapi", "--smoke-report", str(report) ]
    print("+ " + " ".join(cmd), flush = True)
    r = subprocess.run(cmd, env = env, timeout = 180, capture_output = True, text = True)
    sys.stdout.write(report.read_text(encoding = "utf-8") if report.exists() else r.stdout)
    sys.stderr.write(r.stderr[-3000:])
    if r.returncode != 0:
        raise SystemExit("the desktop app smoke test failed with exit code %d" % r.returncode)


def _doctor(cli, env):
    # doctor exits 0 without a clock attached, 1 when a check fails.
    r = subprocess.run([ str(cli), "doctor", "--json" ], env = env, capture_output = True, text = True, timeout = 120)
    return r.stdout


def sizes(*exes):
    """
    Print the size of each program and its largest parts, to keep an eye on
    the download size.
    """

    for exe in exes:
        print("%s  %.1f MB" % ( exe.name, exe.stat().st_size / 1e6 ))
        if SYSTEM == "macos":
            continue
        try:
            from PyInstaller.archive.readers import CArchiveReader
            toc = CArchiveReader(str(exe)).toc
            # Entries are (offset, compressed size, size, flag, type).
            largest = sorted(( ( entry[1], name ) for name, entry in toc.items() ), reverse = True)[:6]
            for size, name in largest:
                print("    %7.1f MB compressed  %s" % ( size / 1e6, name ))
        except Exception as e:                       # diagnostics only
            print("    (cannot list the parts: %s)" % e)


def licences(target):
    """
    Copy the licences of everything inside the programs.
    """

    target.mkdir(parents = True, exist_ok = True)
    shutil.copyfile(ROOT / "COPYING.md", target / "lbgpsdo-COPYING.md")
    lines = [ "lbgpsdo %s, GNU GPL version 3 or later, source: https://github.com/fantuz/lbgpsdo" % VERSION,
              "Python %s, PSF licence" % platform.python_version() ]
    for parent in ( Path(sys.base_prefix), Path(sysconfig.get_path("stdlib")) ):
        for name in ( "LICENSE.txt", "LICENSE" ):
            if ( parent / name ).is_file():
                shutil.copyfile(parent / name, target / "Python-LICENSE.txt")
                break
        if ( target / "Python-LICENSE.txt" ).exists():
            break
    for package, note in ( ( "hidapi", "cython-hidapi with the hidapi C library" ),
                           ( "pyinstaller", "bootloader, GPL 2 with an exception for bundled programs" ) ):
        try:
            dist = metadata.distribution(package)
        except metadata.PackageNotFoundError:
            continue
        lines.append("%s %s (%s)" % ( package, dist.version, note ))
        for item in dist.files or ():
            if item.name.lower().startswith(( "license", "copying", "licence", "notice" )):
                folder = target / package
                folder.mkdir(exist_ok = True)
                shutil.copyfile(dist.locate_file(item), folder / item.name)
    try:
        import tkinter
        lines.append("Tcl/Tk %s, BSD-style licence (https://www.tcl-lang.org/software/tcltk/license.html)" % tkinter.TkVersion)
    except ImportError:
        pass
    ( target / "VERSIONS.txt" ).write_text("\n".join(lines) + "\n", encoding = "utf-8")


README = """lbgpsdo {version} for {system} ({arch})
========================================

Desktop app and command line tool for Leo Bodnar GPS Reference Clocks
(LBE-1418 family, USB 1dd2:2210, and the Mini, 1dd2:2211). Not made or
endorsed by Leo Bodnar Electronics.

{start}

The command line tool is `lbgpsdo{exe}`; run `lbgpsdo{exe} --help`.
`lbgpsdo{exe} selftest` checks a clock without changing anything, and
`lbgpsdo{exe} gps --survey 600` records the receiver's fix, satellites and
signal levels for ten minutes. `lbe142x{exe}` is the same kind of tool for
the newer LBE-1420, LBE-1421 and LBE-1423.

Try it without hardware: Clock > Simulated clock in the window, or set the
environment variable LBGPSDO_SIMULATE=1 for the command line tool.

For the read-only browser monitor, open clock-monitor.html directly in
a desktop browser. The demos work offline. To read a classic clock or
Mini, close other clock tools and select Connect USB in Chrome or Edge.
If your browser restricts USB access from a local file, use Python 3
in this folder to serve the web directory on this computer only.
  python -m http.server 8000 --bind 127.0.0.1 --directory web
Open http://127.0.0.1:8000/ and choose a demo or use Connect USB in a
WebHID browser. Close other clock tools first. Stop the server with Ctrl+C.

Before every change the window saves the current settings in the backups
folder (File > Open the backups folder) and reads the clock back afterwards.
`lbgpsdo restore -i FILE` and File > Restore settings load those files.

These builds are not signed. Documentation, source and issues:
https://github.com/fantuz/lbgpsdo (tag v{version})
"""

START = {
    'windows': "Start lbgpsdo-gui.exe. Windows SmartScreen may warn that the program is\n"
               "unknown: choose More info > Run anyway. No driver is needed.",
    'macos':   "Move lbgpsdo.app to Applications. The app is not notarized: the first\n"
               "time, Control-click it, choose Open and confirm.",
    'linux':   "Run ./lbgpsdo-gui. On an SDR box, keep its plugdev rule. You do not need\n"
               "to install the bundled rule. Leave live references connected.\n"
               "On a standalone host with a configured usb group, install the rule once\n"
               "during maintenance. It takes effect on future device events.\n"
               "  sudo cp 99-lbgpsdo.rules /etc/udev/rules.d/\n"
               "  sudo udevadm control --reload-rules\n"
               "Built on Ubuntu 22.04: needs glibc 2.35 or newer (Debian 12, Ubuntu 22.04).",
}


def offline_monitor():
    """Bundle the two local modules and CSS for a file:// viewer without a server."""
    web = ROOT / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    css = (web / "monitor.css").read_text(encoding="utf-8")
    clock = (web / "clock.mjs").read_text(encoding="utf-8")
    monitor = (web / "monitor.mjs").read_text(encoding="utf-8")
    # Keep a single inline module so that exports stay scoped and no local
    # file imports are needed. Fail if the entry point changes underneath us.
    dependency = "import {connect, demo} from './clock.mjs'\n"
    if not monitor.startswith(dependency):
        raise ValueError("Unexpected monitor dependencies")
    script = clock + "\n" + monitor.removeprefix(dependency)
    if "</script" in script.lower() or "</style" in css.lower():
        raise ValueError("Cannot embed a closing tag in the offline monitor")

    def digest(source):
        return base64.b64encode(hashlib.sha256(source.encode("utf-8")).digest()).decode("ascii")

    # Permit exactly the two embedded resources. Keep the network, form,
    # object and base URL restrictions of the hosted viewer.
    replacements = {
        "default-src 'self'": (f"default-src 'none'; script-src 'sha256-{digest(script)}'; "
                               f"style-src 'sha256-{digest(css)}'"),
        '<link rel="stylesheet" href="monitor.css">': f"<style>{css}</style>",
        '<script type="module" src="monitor.mjs"></script>': f'<script type="module">{script}</script>',
    }
    for marker, value in replacements.items():
        if html.count(marker) != 1:
            raise ValueError(f"Unexpected monitor template at {marker}")
        html = html.replace(marker, value)
    return html


def stage(gui, *clis):
    folder = DIST / NAME
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents = True)
    if SYSTEM == "macos":
        # Keep the framework symlinks of the bundle.
        run([ "ditto", gui, folder / gui.name ])
    else:
        shutil.copy2(gui, folder / gui.name)
    for cli in clis:
        shutil.copy2(cli, folder / cli.name)
    (folder / "web").mkdir()
    for asset in ("index.html", "clock.mjs", "monitor.mjs", "monitor.css"):
        shutil.copyfile(ROOT / "web" / asset, folder / "web" / asset)
    (folder / "clock-monitor.html").write_text(offline_monitor(), encoding="utf-8", newline="\n")
    if SYSTEM == "linux":
        shutil.copyfile(ROOT / "99-lbgpsdo.rules", folder / "99-lbgpsdo.rules")
    ( folder / "README.txt" ).write_text(README.format(version = VERSION, system = SYSTEM, arch = ARCH, exe = EXE,
                                                       start = START[SYSTEM]), encoding = "utf-8")
    licences(folder / "licences")
    return folder


def archive(folder):
    if SYSTEM == "macos":
        out = DIST / ( NAME + ".zip" )
        run([ "ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", folder, out ])
        return out
    if SYSTEM == "windows":
        return Path(shutil.make_archive(str(DIST / NAME), "zip", root_dir = DIST, base_dir = folder.name))
    out = DIST / ( NAME + ".tar.gz" )
    with tarfile.open(out, "w:gz") as tar:
        tar.add(folder, arcname = folder.name)
    return out


def main():
    parser = argparse.ArgumentParser(description = __doc__.strip().splitlines()[0])
    parser.add_argument('--smoke-test', action = 'store_true', help = "Run the packaged programs before archiving")
    args = parser.parse_args()

    for path in ( DIST / "pyinstaller", BUILD / "pyinstaller" ):
        if path.exists():
            shutil.rmtree(path)
    pyinstaller()
    bundle, gui_exe, cli, lbe = programs()
    sizes(gui_exe, cli, lbe)
    if args.smoke_test:
        smoke_test(gui_exe, cli, lbe)
    out = archive(stage(bundle, cli, lbe))
    print("%s  %.1f MB" % ( out, out.stat().st_size / 1e6 ))


if __name__ == '__main__':
    main()
