"""Build scripts must work with only the standard library on sys.path."""

import subprocess
import sys
from pathlib import Path


def test_isolated_packaging_and_browser_files(tmp_path):
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-I", "-S", "-c", """
import runpy
import sys
from pathlib import Path

release = runpy.run_path("packaging/release.py")
build = runpy.run_path("packaging/build.py")
assert "lbgpsdo" not in sys.modules and "lbgpsdo_hid" not in sys.modules
assert build["VERSION"] == release["VERSION"]
stage = build["stage"]
# Use a single-file fixture on every host, including macOS.
stage.__globals__.update(DIST=Path(sys.argv[1]), SYSTEM="windows")
fake = Path(sys.argv[1]) / "fake.exe"
fake.write_bytes(b"fixture")
folder = stage(fake)
assert "http://127.0.0.1:8000/" in (folder / "README.txt").read_text(encoding="utf-8")
assets = {"index.html", "monitor.css", "clock.mjs", "monitor.mjs"}
assert {p.name for p in (folder / "web").iterdir()} == assets
for name in assets:
    assert (folder / "web" / name).read_bytes() == (Path("web") / name).read_bytes()
""", str(tmp_path)], cwd=root, check=True)
