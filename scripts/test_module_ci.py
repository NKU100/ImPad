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
