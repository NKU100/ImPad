"""Run ImPad's application and tooling probes in a shared disposable ReDroid."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import time

from scripts.ci.framework import shared

redroid = shared("redroid")
SERIAL, CONTAINER, MAGISK = redroid.SERIAL, redroid.CONTAINER, redroid.MAGISK
checked_digest = redroid.checked_digest


def unavailable(output, app_inputs, reason):
    from scripts.ci.redroid_app_smoke import pipeline_report

    candidate_path = app_inputs / "candidate-report.json"
    report_path = output / "evidence/smoke-report.json"
    module = app_inputs / "module/app-debug.apk"
    if candidate_path.is_file() and module.is_file() and not report_path.exists():
        candidate = json.loads(candidate_path.read_text())
        module_hash = hashlib.sha256(module.read_bytes()).hexdigest()
        result = pipeline_report(
            dict(status="ACCEPTANCE_UNAVAILABLE", reason=reason, moduleApkSha256=module_hash), candidate
        )
        report_path.parent.mkdir(exist_ok=True)
        report_path.write_text(json.dumps(result, indent=2) + "\n")


def collect(probe, app_inputs):
    from scripts.ci.redroid_app_smoke import AppSmoke
    from scripts.ci.runtime_tooling_probe import probe as test_tooling

    probe.report.update(
        stage="APPLICATION_ACCEPTANCE",
        status="APPLICATION_ACCEPTANCE_FAILED",
        acceptanceKind="THREE_APP_RUNTIME_REGRESSION",
    )
    try:
        AppSmoke(app_inputs, probe).execute()
        inputs = json.loads((app_inputs / "inputs.json").read_text())
        test_tooling(probe.output / "tooling", next(iter(inputs)))
        probe.report["status"] = "APPLICATION_ACCEPTANCE_VERIFIED"
    except Exception as error:
        probe.report["reason"] = f"{type(error).__name__}: {error}"
        unavailable(probe.output, app_inputs, probe.report["reason"])
    summary = f"ReDroid: **{probe.report['status']}** at {probe.report['stage']}.\n\n"
    summary += (
        probe.report.get("reason", "")
        + "\n\nFramework boot does not establish application hook or request acceptance.\n"
    )
    (probe.output / "summary.md").write_text(summary)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as report:
            report.write(summary)
    return probe.report["status"] == "APPLICATION_ACCEPTANCE_VERIFIED"


class Probe(redroid.Probe):
    def __init__(self, output):
        if os.getenv("IMPAD_ADB_BINARY"):
            os.environ["MODULE_CI_ADB"] = os.environ["IMPAD_ADB_BINARY"]
        super().__init__(output)

    def execute(self, app_inputs=None):
        if app_inputs is None:
            return super().execute()
        try:
            with self.session():
                return collect(self, app_inputs)
        except Exception as error:
            unavailable(self.output, app_inputs, str(error))
            return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--app-inputs", type=Path)
    args = parser.parse_args()
    raise SystemExit(0 if Probe(args.output).execute(args.app_inputs) else 1)


if __name__ == "__main__":
    main()
