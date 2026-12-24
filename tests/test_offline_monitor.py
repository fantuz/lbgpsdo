"""Check the standalone browser monitor without requesting a USB device."""

import base64
import hashlib
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

import pytest


@pytest.fixture
def monitor():
    build = Path(__file__).resolve().parents[1] / "packaging" / "build.py"
    return runpy.run_path(str(build))["offline_monitor"]()


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.policy = {}
        self.blocks = {}
        self.block = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        assert not attrs.keys() & {"src", "srcset", "href", "style"}
        assert not any(name.startswith("on") for name in attrs)
        if tag == "meta" and attrs.get("http-equiv", "").lower() == "content-security-policy":
            assert not self.policy
            for part in attrs["content"].split(";"):
                if part.strip():
                    name, *values = part.split()
                    assert name not in self.policy
                    self.policy[name] = values
        if tag in ("script", "style"):
            assert self.policy and tag not in self.blocks
            self.block = tag
            self.blocks[tag] = ""

    def handle_data(self, data):
        if self.block:
            self.blocks[self.block] += data

    def handle_endtag(self, tag):
        if tag == self.block:
            self.block = None


def test_monitor_is_self_contained_and_read_only(monitor):
    page = Page()
    page.feed(monitor)
    page.close()
    assert set(page.blocks) == {"script", "style"}
    for tag, text in page.blocks.items():
        digest = base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")
        assert page.policy[tag + "-src"] == ["'sha256-" + digest + "'"]
    for directive in ("default-src", "connect-src", "object-src", "base-uri", "form-action"):
        assert page.policy[directive] == ["'none'"]
    assert "unsafe-inline" not in monitor and "unsafe-eval" not in monitor
    assert not re.search(r"@import|url\s*\(", page.blocks["style"], re.I)
    script = page.blocks["script"]
    assert "receiveFeatureReport" in script
    assert not re.search(r"\b(import|sendReport|sendFeatureReport|eval|fetch)\b", script)


def test_monitor_demo_opens_from_disk(monitor, tmp_path):
    chrome = shutil.which("google-chrome")
    if sys.platform != "linux" or not chrome or os.getuid() == 0:
        pytest.skip("Requires desktop Chrome on Linux with its sandbox")
    path = tmp_path / "clock-monitor.html"
    path.write_text(monitor, encoding="utf-8")
    result = subprocess.run(
        [chrome, "--headless", "--disable-background-networking", "--no-first-run",
         "--user-data-dir=" + str(tmp_path / "profile"), "--dump-dom", path.as_uri()],
        capture_output=True, encoding="utf-8", timeout=30, check=True,
    )
    assert 'id="source">Simulation<' in result.stdout
    assert 'id="f1">10.000000<' in result.stdout
    assert 'id="f2">25.000000<' in result.stdout
