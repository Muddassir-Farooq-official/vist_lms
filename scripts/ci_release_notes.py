"""CI (pull requests): a change people will notice must come with a new version at the top of app/releases.json.

    python3 scripts/ci_release_notes.py <base commit>        (the pull request's title is read from $TITLE)

Without a new version number no institute shows "A new version is here", administrators are not told their portal was
updated, and the owner console shows every institute on the same version with no release notes (docs/releases.md).
"[no release]" in the title skips the check for a change nobody will notice.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

VISIBLE = re.compile(r"^(app|static|templates)/")
NOT_COUNTED = re.compile(r"^app/(releases\.json|manual/)")


def _key(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def main(base: str) -> int:
    title = os.environ.get("TITLE", "")
    if "[no release]" in title.lower():
        print("Skipped: the title says [no release].")
        return 0
    changed = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True, check=True).stdout.split()
    visible = [f for f in changed if VISIBLE.match(f) and not NOT_COUNTED.match(f)]
    if not visible:
        print("No change to app/, static/ or templates/: no release notes needed.")
        return 0
    try:
        before = json.loads(subprocess.run(["git", "show", f"{base}:app/releases.json"], capture_output=True, text=True, check=True).stdout)[0]["version"]
    except (subprocess.CalledProcessError, ValueError, IndexError, KeyError):
        before = "0.0.0"
    with open("app/releases.json", encoding="utf-8") as f:
        now = json.load(f)[0]["version"]
    if _key(now) > _key(before):
        print(f"Release notes: version {before} -> {now}.")
        return 0
    print(f"::error::This pull request changes what people see ({len(visible)} file(s), e.g. {visible[0]}) but the version is still "
          f"{before}. Add a new entry at the TOP of app/releases.json (and the same version in app/manual/manual.json): "
          "fixes only -> x.y.Z+1, something new -> x.Y+1.0 (docs/releases.md). Without it no institute shows the update. "
          "For a change nobody will notice, put [no release] in the pull request's title.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
