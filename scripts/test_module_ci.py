import json
import os
from pathlib import Path
import re
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

from scripts.ci import framework
from scripts.ci.app_policy import get_policy
from scripts.ci.codex_adaptation import repair_paths
from ci import adapter, impad
from module_ci.contract import Context, load_profile, Fault
from module_ci.policy import Run


class ModuleCIIntegrationTests(unittest.TestCase):
    def test_all_applications_use_the_pinned_controller_and_original_app_policy(self):
        workflow = Path(".github/workflows/runtime-validation.yml").read_text()
        self.assertEqual(
            re.findall(
                r"NKU100/LSPosedModuleCI/.github/workflows/compatibility.yml@([a-f0-9]{40})", workflow
            ),
            [framework.REVISION],
        )
        self.assertNotIn("secrets: inherit", workflow)
        self.assertEqual(set(adapter.APPS), {"wechat", "wecom", "qq"})
        for app in adapter.APPS:
            cfg = load_profile(app)
            policy = get_policy(app)
            self.assertEqual(cfg["packageName"], policy.package_name)
            self.assertEqual(cfg["signers"], [policy.signer_sha256])
            self.assertEqual(cfg["repair"]["prompt"], policy.adaptation_prompt)
            self.assertTrue(Path(policy.adaptation_prompt).is_file())
            for key, expected in repair_paths(policy).items():
                self.assertEqual(sorted(cfg["repair"][key]), expected)
            self.assertTrue(cfg["checks"]["allowMissingHistorical"])
            self.assertEqual(cfg["records"]["files"], [f"compatibility/{app}/acceptance-v2.json"])
            self.assertEqual(cfg["evidence"], "replay")

    def test_login_only_comes_from_managed_environment(self):
        from scripts.test_dexkit_gradle_integration import parsed_workflows

        workflows = parsed_workflows()
        needed = {"CODEX_AUTH_WRITE_TOKEN", "CODEX_CHECKPOINT_IDENTITY"}
        for app in adapter.APPS:
            call = workflows["compatibility-" + app + ".yml"]["jobs"]["compatibility"]
            self.assertEqual(set(call["secrets"]), needed)
            from scripts.test_runtime_validation_workflow import _workflow_if

            for key, expression in call["secrets"].items():
                for ref, event, operation, expected in [
                    ("main", "workflow_dispatch", "verify", False),
                    ("topic", "workflow_dispatch", "adapt", False),
                    ("main", "workflow_dispatch", "adapt", True),
                    ("main", "schedule", "", True),
                ]:
                    self.assertEqual(
                        expected,
                        _workflow_if(
                            expression,
                            {
                                "github.ref": "refs/heads/" + ref,
                                "github.event_name": event,
                                "inputs.operation": operation,
                                "secrets." + key: "fixture",
                            },
                        ),
                    )
        shared = workflows["compatibility-app.yml"]
        self.assertEqual(set(shared["true"]["workflow_call"]["secrets"]), needed)
        self.assertEqual(shared["jobs"]["adapt"]["environment"], "codex-managed-auth")
        for job in ["verify", "rules-analysis", "runtime"]:
            self.assertNotIn("secrets", shared["jobs"][job])

    def test_sandbox_uses_an_offline_copy_without_controller_credentials(self):
        with tempfile.TemporaryDirectory() as temp:
            analysis = Path(temp) / "analysis"
            framework.stage_model_tools(analysis)
            home = analysis / "model-home"
            env = dict(HOME=str(home), PATH=os.environ["PATH"], GIT_ALLOW_PROTOCOL="file")
            result = subprocess.run(
                [sys.executable, "-m", "scripts.ci.framework"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            source = Path(result.stdout.strip())
            self.assertTrue(source.is_relative_to(home.resolve()))
            self.assertEqual("", subprocess.check_output(["git", "remote"], cwd=source, text=True))
            self.assertNotEqual(source, framework.directory())

    def test_repair_plan_and_validated_tree_are_required_before_publishing(self):
        from scripts.test_dexkit_gradle_integration import parsed_workflows

        workflows = parsed_workflows()
        outputs = workflows["runtime-validation.yml"]["true"]["workflow_call"]["outputs"]
        self.assertEqual("${{ jobs.validation.outputs.repair_sha }}", outputs["repair_sha"]["value"])
        job = workflows["compatibility-app.yml"]["jobs"]["adapt"]
        steps = job["steps"]
        review = next(step for step in steps if step.get("id") == "review")
        prior = next(step for step in steps if step.get("id") == "static-validation")
        publish = next(step for step in steps if step.get("id") == "publish")
        self.assertLess(steps.index(prior), steps.index(review))
        self.assertLess(steps.index(review), steps.index(publish))
        self.assertEqual("${{ needs.rules-analysis.outputs.repair_sha }}", review["env"]["REPAIR_SHA"])
        self.assertIn("module_ci.review", review["run"])
        self.assertEqual("${{ steps.review.outputs.reviewed_tree }}", publish["env"]["REVIEWED_TREE"])
        self.assertIn("steps.review.outcome == 'success'", publish["if"])
        download = next(
            step for step in steps if step.get("with", {}).get("path") == "${{ runner.temp }}/repair-input"
        )
        self.assertEqual(
            "${{ needs.rules-analysis.outputs.result_artifact }}", download["with"]["artifact-ids"]
        )
        self.assertLess(steps.index(download), steps.index(review))

    def test_reuse_and_build_require_unchanged_static_and_regression_results(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ctx = Context(root, root, load_profile("wecom"))
            static = ctx.write("static-check.json", {"selected": True})
            regression = ctx.write(impad.REGRESSION, {"groups": []})
            report = dict(
                appId="wecom",
                status="PREPARED",
                identity={"versionCode": 1},
                recognitionSha256="a" * 64,
                expectedExecutionSha256="b" * 64,
                staticReport=static["path"],
                staticReportSha256=static["sha256"],
            )
            ctx.write(impad.CANDIDATE, report)
            binding = ctx.write(
                "check.json",
                dict(
                    appId="wecom",
                    identity=report["identity"],
                    static=static,
                    regression=regression,
                    recognition=report["recognitionSha256"],
                    execution=report["expectedExecutionSha256"],
                ),
            )
            data = dict(candidate={}, checkReport=binding, reuseKey="e" * 64)

            def miss(*args):
                ctx.file("reuse-output.txt").write_text("acceptance_reused=false\n")

            with (
                patch.object(impad, "match_candidate"),
                patch.object(impad, "execute", side_effect=miss) as lookup,
                patch.object(impad.subprocess, "run") as launch,
            ):
                self.assertEqual(dict(hit=False), impad.lookup(ctx, data))
                lookup.reset_mock()
                for ref in (regression, static):
                    path = ctx.file(ref["path"])
                    original = path.read_bytes()
                    path.write_bytes(original + b"\n")
                    for operation in (impad.lookup, impad.build):
                        with self.subTest(path=ref["path"], operation=operation.__name__):
                            with self.assertRaisesRegex(ValueError, "check evidence"):
                                operation(ctx, data)
                    path.write_bytes(original)
                for field in ("recognitionSha256", "expectedExecutionSha256", "staticReportSha256"):
                    with self.subTest(field=field), self.assertRaisesRegex(ValueError, "check evidence"):
                        ctx.write(impad.CANDIDATE, dict(report, **{field: "d" * 64}))
                        impad.lookup(ctx, data)
                lookup.assert_not_called()
                launch.assert_not_called()

    def test_runtime_input_carries_one_copy_of_the_signed_application(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ):
            root = Path(temp)
            ctx = Context(root, root, load_profile("wechat"))
            base = ctx.write("apk-inputs/0-input.apk", {"base": "original"})
            bundle = ctx.write("bundle.json", dict(apks=[base]))
            tools = ctx.write("tools.json", dict(files=[]))
            ctx.write(impad.CANDIDATE, {})
            state = dict(candidate=dict(bundle=bundle), build=dict(tools=tools))
            self.assertNotIn("wechat.apk", impad.runtime_files(ctx, state))
            with patch.object(impad, "match_candidate"):
                impad.restore(ctx, state)
                self.assertEqual(base["sha256"], ctx.ref("wechat.apk")["sha256"])
                ctx.file("wechat.apk").unlink()
                ctx.write(base["path"], {"base": "tampered"})
                with self.assertRaisesRegex(ValueError, "changed"):
                    impad.restore(ctx, state)

    def test_business_observations_cannot_replace_manager_checks(self):
        for app in ["wechat", "wecom", "qq"]:
            smoke = {"appId": app, "moduleApkSha256": "a" * 64, "apkSha256": "b" * 64}
            if app == "qq":
                values = smoke
            else:
                values = smoke["managerStates"] = {}
            for phase, key, enabled in [("off", "disabled", False), ("on", "enabled", True)]:
                values[key] = dict(moduleEnabled=enabled, scopeVerified=True)
                self.assertIs(impad.control(smoke, phase)["enabled"], enabled)
                for replacement in [
                    dict(scopeVerified=False),
                    dict(moduleEnabled=not enabled),
                    dict(moduleEnabled=None),
                ]:
                    with patch.dict(values[key], replacement), self.assertRaises(Fault):
                        impad.control(smoke, phase)

    def test_only_files_in_the_business_evidence_layout_are_transferred(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            ctx = Context(folder, folder, load_profile("qq"))
            for path in [
                "tooling/app-launch-steps.jsonl",
                "tooling/tooling-report.json",
                "tooling/cache.apk",
                "evidence/smoke-report.json",
                "apps/qq/report.json",
                "apk-inputs/base.apk",
                "module/app-debug.apk",
                "assets/magisk.apk",
                "report.json",
                "boot.txt",
            ]:
                ctx.write(path, {})
            names = impad.evidence_files(ctx)
            self.assertEqual(
                set(names),
                {
                    "tooling/app-launch-steps.jsonl",
                    "tooling/tooling-report.json",
                    "apps",
                    "evidence",
                    "report.json",
                    "boot.txt",
                },
            )

    def test_no_repair_when_history_fails_or_evidence_is_unavailable(self):
        from module_ci.policy import repair_allowed

        run = Run("adapt", "schedule", "refs/heads/main", "NKU100/ImPad", "NKU100", "NKU100")
        for app in adapter.APPS:
            profile = load_profile(app)
            self.assertTrue(repair_allowed(run, profile, "incompatible"))
            for verdict in ("verified", "unavailable", "rejected", "invalid"):
                self.assertFalse(repair_allowed(run, profile, verdict))

    def test_artifact_name_and_checkpoint_are_validated_before_use(self):
        with patch.dict(os.environ, {"APP_ID": "qq", "MODULE_ARTIFACT": "", "MODULE_RUN_ID": "123"}):
            self.assertEqual(adapter.module_artifact(), "impad-qq-adapted-module")
            with patch.dict(os.environ, {"MODULE_ARTIFACT": "bad\ninput=x"}), self.assertRaises(ValueError):
                adapter.module_artifact()

    def test_host_policy_is_checked_before_build_and_includes_splits(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ctx = Context(root, root, load_profile("wechat"))
            refs = [ctx.write(f"apk-inputs/{i}.apk", {"n": i}) for i in (1, 2)]
            identity = dict(
                packageName="com.tencent.mm",
                versionCode=100,
                apkFiles=[
                    dict(role=role, sha256=ref["sha256"]) for ref, role in zip(refs, ("base", "split"))
                ],
            )
            measured = dict(identity=identity, signerSha256=ctx.profile["signers"][0], versionName="1.0.0")
            result = dict(
                appId="wechat",
                identity=dict(
                    packageName="com.tencent.mm",
                    versionCode=100,
                    versionName="1.0.0",
                    signerSha256=measured["signerSha256"],
                    abi="arm64-v8a",
                    apkSha256=refs[0]["sha256"],
                ),
                apkFiles=identity["apkFiles"],
            )
            impad.match_candidate(ctx, measured, result)
            with self.assertRaises(ValueError):
                impad.match_candidate(ctx, measured, dict(result, apkFiles=result["apkFiles"][:1]))

    def test_real_static_rejection_and_patch_review_use_the_same_candidate(self):
        from scripts.test_candidate_selection import CandidateSelectionTest
        from scripts.ci.candidate_selection import _candidate_from_static
        from module_ci import command
        from module_ci.flow import Pipeline

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            base = root / "checkout"
            subprocess.run(["git", "init", "-q", "-b", "owner/fixture", base], check=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "commit",
                    "-qm",
                    "Base",
                    "--allow-empty",
                ],
                cwd=base,
                check=True,
            )
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=base, text=True).strip()
            env = dict(
                PATH=os.environ["PATH"],
                HOME=str(root),
                APP_ID="wecom",
                OPERATION="adapt",
                PYTHONPATH=str(framework.directory()),
                MODULE_CI_ROOT=str(framework.directory()),
                GITHUB_REPOSITORY="owner/fixture",
                GITHUB_REF="refs/heads/main",
                GITHUB_SHA=head,
                GITHUB_ACTOR="owner",
                GITHUB_TRIGGERING_ACTOR="owner",
                GITHUB_EVENT_NAME="schedule",
                GITHUB_RUN_ID="5",
                GITHUB_RUN_ATTEMPT="1",
                FRAMEWORK_SHA=framework.REVISION,
            )
            ctx = Context(root, root, load_profile("wecom"))
            apk = ctx.write("base.apk", ["synthetic-input"])
            static = CandidateSelectionTest._semantic_report("wecom", root / "base.apk", "NO_MATCH")
            candidate = _candidate_from_static(
                "wecom",
                "https://dldir1.qq.com/wework/work_weixin/pinned.apk",
                root / "base.apk",
                apk["sha256"],
                root,
                root / "static-check.json",
                static,
            )
            ctx.write(impad.CANDIDATE, candidate)
            identity = candidate["identity"]
            measured = dict(
                identity=dict(
                    packageName=identity["packageName"],
                    versionCode=identity["versionCode"],
                    apkFiles=[dict(role="base", sha256=apk["sha256"])],
                ),
                versionName=identity["versionName"],
                abi="arm64-v8a",
                signerSha256=identity["signerSha256"],
                bundle=ctx.write("bundle.json", dict(apks=[apk])),
            )
            proof = ctx.write(
                "check.json",
                dict(
                    identity=identity,
                    static=ctx.ref(candidate["staticReport"]),
                    regression=ctx.write(impad.REGRESSION, {}),
                ),
            )
            state = dict(
                origin="fresh",
                phase="check",
                reason="NO_MATCH",
                verdict="incompatible",
                proof=proof,
                candidate=measured,
                check=dict(candidate="incompatible", regression="passed", report=proof),
            )
            with patch.dict(os.environ, env, clear=True), patch.object(command, "ARTIFACT", root / "archive"):
                os.environ["STATE_SHA"] = command.handoff(ctx, "state.json", state)["sha256"]
                self.assertTrue(
                    command.judge(Pipeline(ctx, impad, command.admission(ctx.profile)), root / "outputs")
                )
            values = dict(row.split("=", 1) for row in (root / "outputs").read_text().splitlines())
            self.assertEqual("true", values["eligible"])
            plan = root / "archive/result/repair"
            binding = json.loads((plan / "repair-context.json").read_text())
            name = ctx.profile["repair"]["directories"][0] + "/Fixture.kt"
            diff = root / "proposed.patch"
            diff.write_text(
                f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1 @@\n+class Fixture\n"
            )
            selected = CandidateSelectionTest._semantic_report("wecom", root / "base.apk")
            after = dict(
                candidate,
                status="STATIC_VERIFIED_PENDING_RUNTIME",
                validatedBaseCommit=head,
                validatedPatchSha256=ctx.ref(diff.name)["sha256"],
                blockers=[],
                expectedPlan=selected["selection"]["plan"],
                expectedExecutionSha256=selected["selection"]["executionSha256"],
                v2SnapshotSha256=binding["acceptanceSha"],
                acceptanceSnapshotSha256=binding["acceptanceSha"],
            )
            ctx.write("post-check.json", after)
            cmd = [
                sys.executable,
                "-m",
                "module_ci.review",
                "--plan",
                plan,
                "--checkout",
                base,
                "--patch",
                diff,
                "--report",
                root / "post-check.json",
            ]
            env.update(GITHUB_OUTPUT=str(root / "review-output"), REPAIR_SHA=values["repair_sha"])
            result = subprocess.run(cmd, env=env, capture_output=True, text=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertRegex((root / "review-output").read_text(), r"^reviewed_tree=[0-9a-f]{40}\n$")
            diff.write_text(diff.read_text().replace("class Fixture", "class Changed"))
            rejected = subprocess.run(cmd, env=env, capture_output=True, text=True)
            self.assertNotEqual(0, rejected.returncode)
            self.assertIn("PATCH_IDENTITY_MISMATCH", rejected.stderr)
