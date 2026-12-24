#!/usr/bin/env python3
"""
Assemble a GitHub release from the archives of the six build jobs.

    python3 packaging/release.py                 # check release/, write notes
    python3 packaging/release.py --verify-uploads

Checks that release/ holds exactly one archive per platform, adds a copy
without the version in its name (for stable "latest" download links) and
SHA256SUMS, and writes build/release-notes.md from docs/releases/v<version>.md
plus a download table. CI runs it in the publish job.
"""

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Read the same literal as setuptools without importing the application or its siblings.
VERSION = re.search(r'^__version__ = "(\d+\.\d+\.\d+)"$',
                    (ROOT / "lbgpsdo.py").read_text(encoding="utf-8"), re.MULTILINE)[1]
TAG = "v" + VERSION

TARGETS = \
{
    "windows-x86_64": "Windows x64",
    "windows-arm64":  "Windows Arm64",
    "macos-arm64":    "macOS Apple silicon",
    "macos-x86_64":   "macOS Intel",
    "linux-x86_64":   "Linux x64",
    "linux-arm64":    "Linux Arm64",
}


def archive_name(target, version = VERSION):
    ext = "tar.gz" if target.startswith("linux") else "zip"
    middle = "-%s-" % version if version else "-"
    return "lbgpsdo%s%s.%s" % ( middle, target, ext )


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def prepare(folder, repo):
    expected = { archive_name(t) for t in TARGETS }
    found = { p.name for p in folder.iterdir() }
    if found != expected:
        raise SystemExit("Missing: %s; unexpected: %s" % ( sorted(expected - found), sorted(found - expected) ))
    sums = {}
    for target in TARGETS:
        path = folder / archive_name(target)
        if path.is_symlink() or not path.is_file() or path.stat().st_size < 1000000:
            raise SystemExit("Invalid archive: %s" % path.name)
        alias = folder / archive_name(target, version = None)
        shutil.copyfile(path, alias)
        sums[path.name] = sums[alias.name] = sha256(path)
    ( folder / "SHA256SUMS" ).write_text("".join("%s  %s\n" % ( sums[k], k ) for k in sorted(sums)),
                                         encoding = "ascii", newline = "\n")

    base = "https://github.com/%s" % repo
    url = "%s/releases/download/%s" % ( base, TAG )
    notes = ( ROOT / "docs" / "releases" / ( TAG + ".md" ) ).read_text(encoding = "utf-8").strip()
    rows = [ "| System | Download | Size |", "| --- | --- | --- |" ]
    for target, label in TARGETS.items():
        name = archive_name(target)
        rows.append("| %s | [%s](%s/%s) | %.1f MB |" % ( label, name, url, name, ( folder / name ).stat().st_size / 1e6 ))
    return "\n".join([
        notes, "",
        "## Downloads", "",
        *rows, "",
        "Each archive holds the desktop app (`lbgpsdo-gui`, on macOS `lbgpsdo.app`) and the command line "
        "tools `lbgpsdo` and `lbe142x` (for the LBE-1420, LBE-1421 and LBE-1423). The builds are not "
        "signed and the macOS app is not notarized; see "
        "[the desktop app guide](%s/blob/%s/docs/desktop.md) for the first start on each system." % ( base, TAG ), "",
        "Check a download against [SHA256SUMS](%s/SHA256SUMS) with `shasum -a 256 FILE` or "
        "`Get-FileHash FILE -Algorithm SHA256`. Every archive also exists without the version in its "
        "name, so `%s/releases/latest/download/%s` always gets the newest one." % ( url, base, archive_name("linux-x86_64", None) ),
        "",
    ])


def verify(folder, uploaded):
    expected = { p.name: p.stat().st_size for p in folder.iterdir() }
    got = { a['name']: a['size'] for a in uploaded }
    if got != expected:
        raise SystemExit("The release holds other files than staged: %r vs %r" % ( got, expected ))


def main():
    folder = ROOT / "release"
    build = ROOT / "build"
    build.mkdir(exist_ok = True)
    if sys.argv[1:] == [ "--verify-uploads" ]:
        verify(folder, json.loads(( build / "uploaded.json" ).read_text(encoding = "utf-8"))['assets'])
        return
    repo = os.environ.get("GITHUB_REPOSITORY", "fantuz/lbgpsdo")
    ( build / "release-notes.md" ).write_text(prepare(folder, repo), encoding = "utf-8")
    print(( build / "release-notes.md" ).read_text(encoding = "utf-8"))


if __name__ == '__main__':
    main()
