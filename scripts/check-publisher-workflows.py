#!/usr/bin/env python3
"""Validate the supported queue setting before linting with older actionlint."""
import json
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parent.parent
publisher = root / ".github/workflows/publish-release.yaml"
source = publisher.read_text()
# GitHub added this on 2026-05-07; actionlint 1.7.12 predates it.
# https://github.blog/changelog/2026-05-07-github-actions-concurrency-groups-now-allow-larger-queues/
expected = "concurrency:\n  group: org-package-repositories\n  cancel-in-progress: false\n  queue: max\n"
assert source.count(expected) == 1, "publisher must retain the shared serial queue"
assert source.count("queue:") == 1, "unexpected additional queue setting"


def parsed(path):
    return json.loads(subprocess.run(["yq", "-o=json", ".", str(path)], check=True, capture_output=True, text=True).stdout)


# These jobs hold signing or publishing keys, so they run only on GitHub's own
# runners: a fixed label each, no runner selection and no fallback. Their
# triggers are listed too: a change to a workflow alone publishes nothing.
DISPATCH = object()
keyed = {
    "archlinux.yaml": ({"arch": "ubuntu-24.04"},
                       {"push": {"branches": ["dev"], "paths": ["arch/**"]}, "workflow_dispatch": DISPATCH}),
    "gentoo.yaml": ({"gentoo": "ubuntu-24.04"},
                    {"push": {"branches": ["dev"], "paths": ["gentoo/**"]}, "workflow_dispatch": DISPATCH}),
    "publish-release.yaml": ({"homebrew": "macos-26", "publish": "ubuntu-24.04", "scoop": "ubuntu-24.04"},
                             {"repository_dispatch": {"types": ["publish-release"]}, "workflow_dispatch": DISPATCH}),
}
# A mirror for logs; it neither signs nor publishes.
unlisted_secrets = {"GITHUB_TOKEN", "MCL_S3_ARTIFACTS_ACCESS_KEY_ID", "MCL_S3_ARTIFACTS_SECRET_ACCESS_KEY"}
workflows = sorted(p for p in (root / ".github/workflows").iterdir() if p.suffix in (".yaml", ".yml"))
assert set(keyed) <= {p.name for p in workflows}, "a publishing workflow is missing"
for path in workflows:
    workflow = parsed(path)
    if path.name not in keyed:
        text = json.dumps(workflow)
        # Any use of the secrets context counts, in any spelling.
        named = {name.upper() for name in re.findall(r"\bsecrets\.([\w-]+)", text, re.I)}
        assert named <= unlisted_secrets, f"{path.name} uses {sorted(named - unlisted_secrets)}; list its jobs here"
        assert not re.search(r"\bsecrets\b(?!\.[\w-])", text, re.I), f"{path.name} reads secrets without naming them"
        assert workflow.get("permissions") == {"contents": "read"}, f"{path.name} must have `contents: read` only"
        assert all("permissions" not in job for job in workflow["jobs"].values()), f"{path.name} has a job with its own permissions"
        continue
    labels, triggers = keyed[path.name]
    found = {name: job.get("runs-on", job.get("uses")) for name, job in workflow["jobs"].items()}
    assert found == labels, f"{path.name} must run on GitHub's own runners only, not {found}"
    started = {event: DISPATCH if event == "workflow_dispatch" else how for event, how in workflow["on"].items()}
    assert started == triggers, f"{path.name} must start only as listed here, not on {workflow['on']}"
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            uses = step.get("uses", "")
            assert not uses or re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", uses), f"{path.name} names {uses} without a commit"
with tempfile.TemporaryDirectory(prefix="publisher-lint-") as temporary:
    normalized = Path(temporary) / publisher.name
    normalized.write_text(source.replace("  queue: max\n", "", 1))
    subprocess.run(["actionlint", str(normalized),
                    str(root / ".github/workflows/archlinux.yaml"),
                    str(root / ".github/workflows/gentoo.yaml"),
                    str(root / ".github/workflows/test-package-publisher.yaml"),
                    str(root / ".github/workflows/verify-scoop-bucket.yaml"),
                    str(root / ".github/workflows/verify-tool-scoop.yaml"),
                    str(root / ".github/workflows/verify-tool-homebrew.yaml")], check=True)
