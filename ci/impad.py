"""Bridge ImPad's signed APK snapshots and semantic evidence to the shared pipeline."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from scripts.ci.framework import shared
from scripts.ci import candidate_selection as selection, compatibility_badge as badge
from scripts.ci.app_policy import get_policy
from scripts.ci.acceptance_reuse import runtime_validation_sha256
from scripts.ci.build_badge import gradle_failure_outcome
from scripts.ci.stage_runtime_module import stage_module
from scripts.ci.static_regression import run_grouped_cli

contract = shared("contract")
Fault = contract.Fault
MODULE = "module/app-debug.apk"
CANDIDATE = "candidate-report.json"
REGRESSION = "regression/results.json"
SMOKE = "evidence/smoke-report.json"
VERDICT = "runtime-candidate-report.json"


def read(ctx, name):
    return contract.loads(ctx.file(name).read_text())


def execute(tool, *args):
    subprocess.run([sys.executable, "-m", "scripts.ci." + tool, *args], check=True)


def validation_inputs(ctx):
    return dict(
        runtime=runtime_validation_sha256(Path.cwd()), sources=selection.source_tree_sha256(Path.cwd())
    )


def bundle(ctx, paths, url, archive):
    refs = []
    for index, source in enumerate(paths):
        digest = contract.digest(source)
        name = f"apk-inputs/{index}-{digest}.apk"
        staged = ctx.file(name)
        staged.parent.mkdir(parents=True, exist_ok=True)
        if staged.resolve() != source.resolve():
            shutil.copyfile(source, staged)
        if contract.digest(staged) != digest:
            raise ValueError("Signed application input changed while staging")
        refs.append(dict(path=name, sha256=digest))
    return ctx.write("bundle.json", dict(apks=refs, url=url, archive=archive))


def resolve(ctx, data):
    app = ctx.profile["appId"]
    os.environ["QQ_APK_EDGE_FALLBACK"] = "1"
    if data["source"] == "explicit":
        url = data["url"]
    else:
        result = ctx.file("discovery.txt")
        result.unlink(missing_ok=True)
        execute(
            "discover_latest_wechat",
            "--app-id",
            app,
            "--github-output",
            result,
            "--report",
            os.getenv("GITHUB_STEP_SUMMARY") or ctx.file("discovery.md"),
        )
        url = dict(line.split("=", 1) for line in result.read_text().splitlines())["source_url"]
    paths, archive = selection.download_inputs(
        app, url, ctx.outputs, allow_external=data["source"] == "explicit"
    )
    return dict(url=url, sourcePolicy=bundle(ctx, paths, url, archive))


def replay(ctx, mode):
    os.environ["QQ_APK_EDGE_FALLBACK"] = "1"
    args = ["--app-id", ctx.profile["appId"], "--directory", ctx.outputs]
    if mode == "checkpoint":
        args += [
            "--checkpoint-report",
            Path(os.environ["RUNNER_TEMP"]) / "pinned-report.json",
            "--checkpoint-key",
            os.environ["CHECKPOINT_KEY"],
        ]
    elif mode == "artifact":
        args += ["--adaptation-report", ctx.file(CANDIDATE)]
    else:
        raise ValueError("Unexpected candidate mode")
    execute("candidate_selection", *args)
    candidate = read(ctx, CANDIDATE)
    ctx.rechecked = True
    return bundle(
        ctx,
        [ctx.file(row["path"]) for row in candidate["apkFiles"]],
        candidate["sourceUrl"],
        candidate.get("sourceArchiveSha256"),
    )


def match_candidate(ctx, measured, report):
    app = ctx.profile["appId"]
    identity = measured["identity"]
    expected = dict(
        packageName=identity["packageName"],
        versionName=measured["versionName"],
        versionCode=identity["versionCode"],
        abi="arm64-v8a",
        apkSha256=identity["apkFiles"][0]["sha256"],
        signerSha256=measured["signerSha256"],
    )
    files = [dict(role=item["role"], sha256=item["sha256"]) for item in report["apkFiles"]]
    if (
        report["appId"] != app
        or report["identity"] != expected
        or files != identity["apkFiles"]
        or expected["signerSha256"] != get_policy(app).signer_sha256
    ):
        raise ValueError("Shared measurements and ImPad static snapshot differ")


def check(ctx, data):
    app = ctx.profile["appId"]
    measured = data["candidate"]
    source = ctx.read(measured["bundle"])
    if getattr(ctx, "rechecked", False):
        candidate = read(ctx, CANDIDATE)
    else:
        inputs = [ctx.verify(item).resolve() for item in source["apks"]]
        candidate = selection.check_inputs(app, source["url"], ctx.outputs, inputs, source["archive"])
        shutil.copy2(inputs[0], ctx.file(f"{app}-{candidate['identity']['apkSha256']}.apk"))
        ctx.file(CANDIDATE).write_text(json.dumps(candidate, indent=2) + "\n")
        selection.write_local_runtime_assets(candidate, app, ctx.outputs)
    match_candidate(ctx, measured, candidate)
    regression = run_grouped_cli([app], ctx.file("regression"), None)
    if regression != badge.classify_regression(read(ctx, REGRESSION)) and regression != "FAILED":
        raise ValueError("Regression results disagree with the grouped report")
    disposition = {"PREPARED": "matched", "INCOMPATIBLE": "incompatible"}[candidate["status"]]
    reason = candidate.get("diagnostic", {}).get("selection", "SELECTED")
    proof = check_evidence(ctx, candidate)
    return dict(
        candidate=disposition,
        regression=regression.lower(),
        reason=reason,
        checkKey=contract.fingerprint([proof["recognition"], proof["execution"]]),
        report=ctx.write("check.json", proof),
    )


def check_evidence(ctx, candidate):
    return dict(
        appId=candidate["appId"],
        identity=candidate["identity"],
        static=ctx.ref(candidate["staticReport"]),
        regression=ctx.ref(REGRESSION),
        recognition=candidate["recognitionSha256"],
        execution=candidate.get("expectedExecutionSha256"),
    )


def verify_check(ctx, data):
    candidate = read(ctx, CANDIDATE)
    match_candidate(ctx, data["candidate"], candidate)
    proof = ctx.read(data["checkReport"])
    if (
        candidate["status"] != "PREPARED"
        or proof != check_evidence(ctx, candidate)
        or candidate["staticReportSha256"] != proof["static"]["sha256"]
    ):
        raise ValueError("Candidate or check evidence changed after static validation")


def lookup(ctx, data):
    verify_check(ctx, data)
    output = ctx.file("reuse-output.txt")
    output.unlink(missing_ok=True)
    execute(
        "acceptance_reuse",
        "--directory",
        ctx.outputs,
        "--github-output",
        output,
        "--report",
        os.getenv("GITHUB_STEP_SUMMARY") or ctx.file("reuse-summary.md"),
    )
    result = dict(line.split("=", 1) for line in output.read_text().splitlines())
    if result["acceptance_reused"] != "true":
        return dict(hit=False)
    proof = dict(
        recordId=result["record_id"],
        reuseKey=data["reuseKey"],
        validation=runtime_validation_sha256(Path.cwd()),
        check=data["checkReport"],
    )
    return dict(hit=True, recordId=proof["recordId"], proof=ctx.write("reuse.json", proof))


def build(ctx, data):
    verify_check(ctx, data)
    if os.getenv("MODULE_RUN_ID"):
        stage_module(ctx.file("module"))
    else:
        Path("work/build-badge").mkdir(parents=True, exist_ok=True)
        Path("work/build-badge/gradle-failures.json").unlink(missing_ok=True)
        subprocess.run(
            [
                "./gradlew",
                "--no-daemon",
                "--init-script",
                "scripts/ci/gradle_failure_evidence.init.gradle",
                "-PruntimeLocalAssets=" + str(ctx.outputs),
                ":app:assembleDebug",
                ":app:verifyModuleMetadata",
            ],
            check=True,
        )
        ctx.file("module").mkdir(exist_ok=True)
        shutil.copyfile("app/build/outputs/apk/debug/app-debug.apk", ctx.file(MODULE))
    execute("redroid_prepare_apps", "--root", ctx.outputs, "--candidate", ctx.file(CANDIDATE))
    verify_check(ctx, data)
    files = [
        CANDIDATE,
        "module-identity.json",
        "inputs.json",
        "ui-hierarchy.jar",
        "static-check.json",
        REGRESSION,
    ]
    files += [f.relative_to(ctx.outputs).as_posix() for f in ctx.file("qq-probe").rglob("*") if f.is_file()]
    return dict(module=ctx.ref(MODULE), tools=ctx.write("tools.json", {"files": [ctx.ref(f) for f in files]}))


def report_files(ctx, state):
    return [CANDIDATE, "static-check.json", "regression", "apk-inputs"]


def runtime_files(ctx, state):
    return [
        *report_files(ctx, state),
        "tools.json",
        "inputs.json",
        "module-identity.json",
        "qq-probe",
        "ui-hierarchy.jar",
    ]


def restore(ctx, state):
    os.environ.update(IMPAD_ADB_BINARY="/usr/bin/adb", QQ_APK_EDGE_FALLBACK="1")
    for item in ctx.read(state["build"]["tools"])["files"]:
        ctx.verify(item)
    match_candidate(ctx, state["candidate"], read(ctx, CANDIDATE))
    # AppSmoke also expects the legacy flat name. Transfer the base once and restore it locally.
    base = ctx.verify(ctx.read(state["candidate"]["bundle"])["apks"][0])
    os.link(base, ctx.file(ctx.profile["appId"] + ".apk"))


def control(smoke, phase):
    # The original ImPad collector keeps both captures in one session so the evidence
    # can be independently replayed, including QQ process ownership and request timing.
    row = smoke if smoke["appId"] == "qq" else smoke["managerStates"]
    observed = row["enabled" if phase == "on" else "disabled"]
    if observed.get("moduleEnabled") is not (phase == "on") or observed.get("scopeVerified") is not True:
        raise Fault("unavailable", "UNCONFIRMED_MANAGER_STATE")
    return dict(enabled=observed["moduleEnabled"], scopeVerified=observed["scopeVerified"])


class Captures:
    def __init__(self, smoke):
        self.smoke = smoke

    def ensure(self, phase):
        return control(self.smoke, phase)


@contextmanager
def open_device(ctx, environment, state):
    from scripts.ci.redroid_environment_probe import collect

    collect(environment, ctx.inputs)
    smoke = read(ctx, SMOKE)
    if (
        smoke["status"] not in ("RUNTIME_SMOKE_VERIFIED", "RUNTIME_REJECTED")
        or smoke["appId"] != ctx.profile["appId"]
        or smoke["moduleApkSha256"] != state["build"]["module"]["sha256"]
        or smoke["apkSha256"] != state["candidate"]["identity"]["apkFiles"][0]["sha256"]
    ):
        raise Fault("unavailable", "APPLICATION_EVIDENCE_UNAVAILABLE")
    yield Captures(smoke)


def probe(ctx, data):
    phase = data["phase"]
    report = dict(phase=phase, smoke=ctx.ref(SMOKE), control=control(ctx.device.smoke, phase))
    return dict(observations=ctx.write("im-" + phase + ".json", report))


def evidence_files(ctx):
    if ctx.file("probe-failure.json").is_file() and not ctx.file(SMOKE).exists():
        from scripts.ci.redroid_environment_probe import unavailable

        unavailable(ctx.outputs, ctx.inputs, read(ctx, "probe-failure.json")["reason"])
    files = [
        "evidence",
        "apps",
        "report.json",
        "app-reports.json",
        "summary.md",
        "memory-samples.json",
        "tooling/tooling-report.json",
        "tooling/app-launch-steps.jsonl",
    ]
    return [name for name in files if ctx.file(name).exists()] + sorted(
        p.name for p in ctx.outputs.glob("*.txt")
    )


def judge(ctx, data):
    from scripts.ci import runtime_task
    from scripts.ci.redroid_prepare_apps import validate_prepared_candidate

    app = ctx.profile["appId"]
    candidate = read(ctx, CANDIDATE)
    match_candidate(ctx, data["candidate"], candidate)
    check = ctx.read(data["checkReport"])
    validate_prepared_candidate(candidate, ctx.inputs, ctx.read(check["static"]))
    if ctx.verify(check["regression"]) != ctx.file(REGRESSION):
        raise ValueError("Unexpected grouped regression path")
    smoke = read(ctx, SMOKE)
    for phase, key in [("off", "baseline"), ("on", "enabled")]:
        if ctx.read(data[key]) != dict(phase=phase, smoke=ctx.ref(SMOKE), control=control(smoke, phase)):
            raise ValueError("Raw observations changed after capture")
    conclusion = (
        "success" if read(ctx, "report.json")["status"] == "APPLICATION_ACCEPTANCE_VERIFIED" else "failure"
    )
    acceptance = Path("compatibility") / app / "acceptance-v2.json"
    if not acceptance.is_file():
        raise ValueError("Missing ImPad acceptance table")
    result = runtime_task.verify_validation_files(
        ctx.file(CANDIDATE),
        ctx.file(MODULE),
        ctx.file(REGRESSION),
        ctx.file(SMOKE),
        ctx.inputs,
        conclusion,
        Path.cwd(),
        acceptance,
    )
    runtime_task.write_validation_report(result, ctx.file(VERDICT))
    outcome = result["outcome"]
    verdict = {
        "VERIFIED": "verified",
        "RUNTIME_VERIFIED": "verified",
        "RUNTIME_INCOMPATIBLE": "incompatible",
        "REGRESSION_FAILED": "rejected",
    }.get(outcome, "unavailable")
    return dict(verdict=verdict, reason=outcome, proof=ctx.ref(VERDICT))


def planRepair(ctx, data):
    from scripts.ci import codex_adaptation
    from scripts.ci.semantic_regression_baseline import load_verified_regression_pool

    app = ctx.profile["appId"]
    report = read(ctx, CANDIDATE)
    match_candidate(ctx, data["candidate"], report)
    checked = ctx.read(data["checkReport"])
    runtime = data["phase"] == "judge"
    if (
        checked["identity"] != report["identity"]
        or checked["static"] != ctx.ref(report["staticReport"])
        or checked["regression"] != ctx.ref(REGRESSION)
        or runtime != ("runtimeFailure" in report)
        or data["proof"] != (ctx.ref(VERDICT) if runtime else data["checkReport"])
    ):
        raise ValueError("The failed candidate is not bound to this check")
    codex_adaptation._validate_candidate_static(report, ctx.inputs)
    pool = load_verified_regression_pool(Path.cwd(), app)
    if not codex_adaptation.eligible_candidate(report, pool.cases, app):
        return dict(eligible=False, reason="ALREADY_ACCEPTED")
    binding = dict(
        candidateKey=codex_adaptation.candidate_key(report),
        acceptanceSha=pool.v2_sha256,
        base=os.environ["GITHUB_SHA"],
        phase=data["phase"],
        proof=data["proof"],
    )
    return dict(eligible=True, context=ctx.write("repair-context.json", binding))


def reviewPatch(ctx, data):
    from scripts.ci.codex_adaptation import candidate_key
    from scripts.ci.semantic_protocol import validate_catalog, validate_snapshot, validate_complete_plan

    plan = ctx.read(data["context"])
    report = ctx.read(data["checkReport"])
    match_candidate(ctx, data["candidate"], report)
    validate_catalog(report["ruleCatalog"], ctx.profile["appId"])
    validate_snapshot(
        report["snapshot"], [dict(path=r["path"], sha256=r["sha256"]) for r in report["apkFiles"]]
    )
    execution = validate_complete_plan(report["expectedPlan"], report["ruleCatalog"], report["snapshot"])
    passed = (
        report["schemaVersion"] == 2
        and report["status"] == "STATIC_VERIFIED_PENDING_RUNTIME"
        and report.get("blockers") == []
        and report["expectedExecutionSha256"] == execution
        and report["ruleCatalogSha256"] == report["ruleCatalog"]["ruleCatalogSha256"]
        and candidate_key(report) == plan["candidateKey"]
        and report["validatedPatchSha256"] == data["diff"]["sha256"]
        and report["validatedBaseCommit"] == plan["base"] == os.environ["GITHUB_SHA"]
        and report["acceptanceSnapshotSha256"] == report["v2SnapshotSha256"] == plan["acceptanceSha"]
    )
    proof = dict(
        passed=passed, candidateKey=plan["candidateKey"], diff=data["diff"], check=data["checkReport"]
    )
    return dict(
        passed=passed,
        reason="PATCH_VERIFIED" if passed else "PATCH_IDENTITY_MISMATCH",
        report=ctx.write("patch-review.json", proof),
    )


def record(ctx, data):
    # The caller replays raw evidence and writes the immutable v2 archive on unchanged main.
    if data["action"] != "register" or ctx.read(data["proof"])["outcome"] != "VERIFIED":
        raise ValueError("Unexpected ImPad registration request")
    return dict(changes=[])


def preparation(ctx):
    candidate = read(ctx, CANDIDATE) if ctx.file(CANDIDATE).is_file() else {}
    regression = read(ctx, REGRESSION) if ctx.file(REGRESSION).is_file() else {}
    summary = badge.runtime_summary(candidate, None, regression)
    status = candidate.get("status", "UNAVAILABLE")
    if status == "PREPARED":
        summary.update(candidateStatus=status, outcome="PENDING_RUNTIME")
    if summary["regressionOutcome"] == "FAILED":
        summary["outcome"] = "REGRESSION_FAILED"
    return dict(
        badge_candidate_status=summary["candidateStatus"],
        badge_outcome=summary["outcome"],
        badge_check_outcome=summary["checkOutcome"],
        badge_build_outcome=summary["buildOutcome"],
        badge_regression_outcome=summary["regressionOutcome"],
        badge_runtime_environment="UNKNOWN",
    )


def metadata(ctx, state):
    fields = preparation(ctx)
    if "build" in state or state["origin"] == "reused":
        fields.update(badge_build_outcome="PASSED")
    if state["origin"] == "reused":
        fields.update(badge_outcome="VERIFIED")
    return dict(artifact_prefix=get_policy(ctx.profile["appId"]).artifact_prefix, **fields)


def prepare_error(ctx):
    fields = preparation(ctx)
    path = Path("work/build-badge/gradle-failures.json")
    if path.is_file():
        gradle = gradle_failure_outcome(json.loads(path.read_text()))
        if gradle == "build_failure":
            fields["badge_build_outcome"] = "FAILED"
        if gradle == "check_failure":
            fields["badge_check_outcome"] = "FAILED"
    if ctx.file(CANDIDATE).exists():
        identity = read(ctx, CANDIDATE).get("identity", {})
        name, code, digest = (
            identity.get("versionName"),
            identity.get("versionCode"),
            identity.get("apkSha256"),
        )
        if (
            isinstance(name, str)
            and badge.VERSION_PATTERN.fullmatch(name)
            and type(code) is int
            and code > 0
            and isinstance(digest, str)
            and badge.APK_SHA_PATTERN.fullmatch(digest)
        ):
            fields.update(version_name=name, version_code=code, candidate_sha=digest)
    return fields


def outcome(ctx, state):
    from scripts.ci import runtime_task

    if state["origin"] == "reused":
        return dict(validation_outcome="VERIFIED")
    if state["phase"] != "judge":
        return dict(
            validation_outcome="INCOMPATIBLE" if state["verdict"] == "incompatible" else "UNAVAILABLE"
        )
    candidate = read(ctx, CANDIDATE)
    report = read(ctx, VERDICT)
    result = badge.runtime_summary(candidate, report, read(ctx, REGRESSION))
    fields = dict(
        validation_outcome=report["outcome"],
        badge_candidate_status=result["candidateStatus"],
        badge_outcome=result["outcome"],
        badge_regression_outcome=result["regressionOutcome"],
        badge_build_outcome=result["buildOutcome"],
        badge_check_outcome=result["checkOutcome"],
        badge_runtime_environment=result["runtimeEnvironment"],
    )
    if runtime_task.export_runtime_adaptation(
        ctx.file(VERDICT), ctx.file(CANDIDATE), ctx.inputs, os.getenv("OPERATION")
    ):
        command = shared("command")
        command.transfer(
            ctx,
            command.ARTIFACT / "adaptation",
            [*report_files(ctx, state), MODULE, VERDICT, "evidence", "apps"],
        )
        fields.update(adaptation_artifact="runtime-adaptation-input-" + ctx.profile["appId"])
    return fields
