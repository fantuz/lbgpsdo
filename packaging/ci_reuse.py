"""Verify tagged packages for release-tooling-only CI. No upload or publication."""

import os
import subprocess
import tempfile
from pathlib import Path

import promote
import release

WORKFLOW = ".github/workflows/ci.yml"
DELIVERY_FILES = {
    WORKFLOW,
    ".github/workflows/publish.yml",
    "docs/desktop.md",
    "packaging/ci_reuse.py",
    "packaging/promote.py",
    "tests/test_promote.py",
}


def git(*args):
    return subprocess.check_output(["git", *args], text=True)


def recipe(config):
    jobs = config.pop("jobs")
    build = jobs["build"]
    # Only job scheduling can differ. Compare the complete matrix, step
    # definitions, runner images, build environment and workflow defaults.
    build.pop("needs", None)
    build.pop("if", None)
    return config, build


def eligible(sha, base):
    if subprocess.run(["git", "merge-base", "--is-ancestor", sha, base], check=False).returncode:
        return False
    files = set(git("diff", "--name-only", "--no-renames", "-z", sha, "HEAD").rstrip("\0").split("\0"))
    if not files <= DELIVERY_FILES:
        return False
    if WORKFLOW not in files:
        return True
    # Use Ubuntu's system YAML reader. Without it we run the native builds.
    import yaml

    before = yaml.safe_load(git("show", f"{sha}:{WORKFLOW}"))
    after = yaml.safe_load(Path(WORKFLOW).read_text())
    return recipe(before) == recipe(after)


def verify(repo, base):
    sha = git("rev-parse", "--verify", "--quiet", f"refs/tags/{release.TAG}^{{commit}}").strip()
    if not eligible(sha, base):
        return
    route = f"actions/workflows/ci.yml/runs?event=push&branch=master&status=success&head_sha={sha}&per_page=1"
    runs = promote.api(repo, route)["workflow_runs"]
    if not runs:
        return
    run_id = runs[0]["id"]
    if promote.source_commit(repo, run_id) != sha:
        raise ValueError("The master run does not match the release tag")
    with tempfile.TemporaryDirectory() as temp:
        promote.prepare_archives(repo, run_id, sha, Path(temp))
    print(f"Verified all native packages for {release.TAG} from master run {run_id}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        print("verified=true", file=out)


if __name__ == "__main__":
    try:
        verify(os.environ["GITHUB_REPOSITORY"], os.environ["BASE_SHA"])
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Cannot reuse tagged packages ({exc}). Running the full native matrix.")
