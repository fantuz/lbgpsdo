"""Promote the six desktop archives of a successful master push without rebuilding."""

import argparse
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

import release

MAX_SIZE = 128 * 1024 * 1024  # Per CI artifact, including its outer ZIP.
JOBS = {"Build " + target for target in release.TARGETS} | {
    "Tests (Python 3.10)",
    "Tests (Python 3.12)",
    "Tests (Python 3.13)",
    "CI gate",
}


def validate_run(run, jobs, repo):
    if not (
        run["name"] == "CI"
        and run["path"] == ".github/workflows/ci.yml"
        and run["event"] == "push"
        and run["head_branch"] == "master"
        and run["repository"]["full_name"] == repo
        and (run.get("head_repository") or {}).get("full_name") == repo
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and re.fullmatch("[0-9a-f]{40}", run["head_sha"])
    ):
        raise ValueError("Expected a successful CI push to this repository's master branch")
    passed = {j["name"] for j in jobs if j["status"] == "completed" and j["conclusion"] == "success"}
    if JOBS - passed:
        raise ValueError(f"Missing successful jobs: {sorted(JOBS - passed)}")
    return run["head_sha"]


def validate_artifacts(items, run_id, sha):
    expected = {"build-" + target for target in release.TARGETS}
    if len(items) != len(expected) or {a["name"] for a in items} != expected:
        raise ValueError("Expected exactly one build artifact for each of the six targets")
    for item in items:
        source = item["workflow_run"]
        if not (
            isinstance(item["id"], int)
            and item["id"] > 0
            and not item["expired"]
            and source["id"] == run_id
            and source["head_sha"] == sha
            and 0 < item["size_in_bytes"] <= MAX_SIZE
            and re.fullmatch("sha256:[0-9a-f]{64}", item.get("digest") or "")
        ):
            raise ValueError(f"Invalid or expired artifact: {item['name']}")


def unpack(blob, artifact, folder):
    # The Actions digest covers the transport ZIP, not the archive inside it.
    if (
        len(blob) != artifact["size_in_bytes"]
        or "sha256:" + hashlib.sha256(blob).hexdigest() != artifact["digest"]
    ):
        raise ValueError(f"Artifact digest or size mismatch: {artifact['name']}")
    name = release.archive_name(artifact["name"].removeprefix("build-"))
    with zipfile.ZipFile(io.BytesIO(blob)) as bundle:
        if bundle.namelist() != [name]:
            raise ValueError(f"Expected only {name} in the artifact")
        entry = bundle.getinfo(name)
        if stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG) or entry.file_size > MAX_SIZE:
            raise ValueError(f"Unexpected file type or size: {name}")
        (folder / name).write_bytes(bundle.read(entry))


def gh(*args):
    return subprocess.check_output(["gh", *args], timeout=180)


def api(repo, route):
    return json.loads(gh("api", f"repos/{repo}/{route}"))


def check_target(repo, sha):
    # A workflow change can land after the release was tagged. Only allow an
    # older build when the existing tag pins its exact commit on master.
    head = api(repo, "git/ref/heads/master")["object"]["sha"]
    if head != os.environ["GITHUB_SHA"]:
        raise ValueError("Master advanced. Start a new dispatch.")
    tag = release.TAG
    refs = api(repo, f"git/matching-refs/tags/{tag}")
    exists = any(ref["ref"] == "refs/tags/" + tag for ref in refs)
    if exists:
        if api(repo, f"commits/tags/{tag}")["sha"] != sha:
            raise ValueError("The existing tag points to a different commit")
    elif sha != head:
        raise ValueError("An untagged release must use the current master commit")
    subprocess.run(["git", "merge-base", "--is-ancestor", sha, head], check=True)
    # Only execute the trusted publisher at HEAD. Read release metadata from
    # the source commit as data and refuse to mix versions or notes.
    for cli in ("lbgpsdo.py", "lbe142x.py"):
        data = subprocess.check_output(["git", "show", f"{sha}:{cli}"], text=True)
        if f'__version__ = "{release.VERSION}"' not in data.splitlines():
            raise ValueError(f"Version mismatch in {cli}")
    note = f"docs/releases/{tag}.md"
    if subprocess.check_output(["git", "show", f"{sha}:{note}"]) != Path(note).read_bytes():
        raise ValueError("The release notes have changed since the build")


def check_draft(draft, sha, notes):
    if not (
        draft["draft"]
        and not draft["prerelease"]
        and draft["tag_name"] == release.TAG
        and draft["target_commitish"] == sha
        and (draft.get("body") or "").replace("\r\n", "\n").strip() == notes.strip()
    ):
        raise ValueError("Existing release is public or the draft target or notes differ")


def verified_names(assets, expected):
    seen = set()
    for asset in assets:
        name = asset["name"]
        if (
            name in seen
            or name not in expected
            or asset["state"] != "uploaded"
            or (asset["size"], asset.get("digest")) != expected[name]
        ):
            raise ValueError(f"Unexpected, duplicate or mismatched release asset: {name}")
        seen.add(name)
    return seen


def promote(repo, sha, folder, notes, publish):
    tag = release.TAG
    expected = {p.name: (p.stat().st_size, "sha256:" + release.sha256(p)) for p in folder.iterdir()}
    drafts = [r for r in api(repo, "releases?per_page=100") if r["tag_name"] == tag]
    present = set()
    if drafts:
        (draft,) = drafts
        check_draft(draft, sha, notes)
        present = verified_names(draft["assets"], expected)
    print(f"Verified {tag} at {sha}. {len(present)} of {len(expected)} assets already uploaded.")
    if not publish:
        return
    check_target(repo, sha)
    if not drafts:
        draft = json.loads(
            gh(
                "api",
                f"repos/{repo}/releases",
                "-f",
                f"tag_name={tag}",
                "-f",
                f"target_commitish={sha}",
                "-F",
                "draft=true",
                "-f",
                f"name=lbgpsdo {tag}",
                "-f",
                f"body={notes}",
            )
        )
        check_draft(draft, sha, notes)

    route = f"releases/{draft['id']}"
    # A draft or an upload can take a few seconds to appear in GitHub's APIs.
    for attempt in range(6):
        if attempt:
            time.sleep(5)
        current = api(repo, route)
        check_draft(current, sha, notes)
        uploaded = verified_names(current["assets"], expected)
        if uploaded == set(expected):
            break
        if attempt == 0:
            paths = [str(folder / name) for name in sorted(set(expected) - uploaded)]
            gh("release", "upload", tag, *paths, "--repo", repo)
    else:
        raise ValueError("Incomplete upload. The release remains a draft.")
    check_target(repo, sha)
    result = json.loads(
        gh("api", "--method", "PATCH", f"repos/{repo}/{route}", "-F", "draft=false", "-f", "make_latest=true")
    )
    print(result["html_url"])


def source_commit(repo, run_id):
    route = f"actions/runs/{run_id}"
    run = api(repo, route)
    # A successful rerun may retain artifacts from the original attempt.
    jobs = api(repo, route + "/jobs?filter=latest&per_page=100")["jobs"]
    return validate_run(run, jobs, repo)


def prepare_archives(repo, run_id, sha, folder):
    route = f"actions/runs/{run_id}"
    items = api(repo, route + "/artifacts?per_page=100")["artifacts"]
    validate_artifacts(items, run_id, sha)
    for item in items:
        blob = gh("api", f"repos/{repo}/actions/artifacts/{item['id']}/zip")
        unpack(blob, item, folder)
        print(f"Verified {item['name']} ({item['digest']})")
    return release.prepare(folder, repo)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.run_id <= 0 or os.environ["GITHUB_REF"] != "refs/heads/master":
        parser.error("Use a positive run ID and dispatch from master")
    repo = os.environ["GITHUB_REPOSITORY"]
    sha = source_commit(repo, args.run_id)
    check_target(repo, sha)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        notes = prepare_archives(repo, args.run_id, sha, folder)
        promote(repo, sha, folder, notes, args.publish)


if __name__ == "__main__":
    main()
