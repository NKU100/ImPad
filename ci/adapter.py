"""ImPad application registry and bounded artifact selectors."""

import os
from pathlib import Path
import re
import subprocess
import sys

from scripts.ci.app_policy import get_policy
from scripts.ci.framework import shared
from ci import impad

APPS = {name: impad for name in ("wechat", "wecom", "qq")}


def module_artifact():
    policy = get_policy(os.environ["APP_ID"])
    name = os.getenv("MODULE_ARTIFACT") or f"{policy.artifact_prefix}-{policy.app_id}-adapted-module"
    if not re.fullmatch("[A-Za-z0-9_.-]{1,160}", name) or not re.fullmatch(
        "[1-9][0-9]*", os.getenv("MODULE_RUN_ID", "")
    ):
        raise ValueError("Invalid module artifact or producer run")
    return name


def select_checkpoint():
    root = Path(os.environ["RUNNER_TEMP"])
    source = root / "pinned-adaptation"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.ci.codex_task",
            "select-report",
            "--app-id",
            os.environ["APP_ID"],
            "--report",
            source / "candidate-report.json",
            "--candidate-key",
            os.environ["CHECKPOINT_KEY"],
            "--directory",
            source,
            "--output-report",
            root / "pinned-report.json",
        ],
        check=True,
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["select-checkpoint"]:
        select_checkpoint()
    elif sys.argv[1:] == ["module-artifact"]:
        shared("command").output(os.environ["GITHUB_OUTPUT"], name=module_artifact())
    else:
        shared("contract").serve(APPS)
