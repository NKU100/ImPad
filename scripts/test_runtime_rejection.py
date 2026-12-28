import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.ci import runtime_task
from scripts import test_wechat_raw_runtime
from scripts.ci import codex_adaptation
from scripts.test_dexkit_gradle_integration import parsed_workflows
from scripts.test_runtime_validation_workflow import _workflow_if


class RuntimeRejectionTest(unittest.TestCase):
    def setUp(self):
        self.capture = test_wechat_raw_runtime.WeChatRawRuntimeReplayTest()
        self.capture.setUp()
        self.addCleanup(self.capture.tearDown)
        self.smoke = self.capture.smoke
        self.smoke['status'] = 'RUNTIME_REJECTED'
        self.smoke['reason'] = 'Module-on login page has no tablet entry'

    def reject(self):
        return runtime_task.verify_runtime_rejection(
            self.smoke, self.capture.root, self.capture.candidate, self.capture.module)

    def remove_tablet_entry(self):
        path = self.capture.app_root / 'module-on-login.xml'
        path.write_text((self.capture.app_root / 'module-off-login.xml').read_text())
        self.capture._refresh(path)
        # A missing entry means the producer never reaches the QR captures.
        self.smoke['evidence'] = [row for row in self.smoke['evidence']
                                  if 'tablet-qr-' not in row['path']]

    def test_confirmed_missing_entry_is_replayed_without_a_success_summary(self):
        self.remove_tablet_entry()
        self.smoke.pop('baselineEvidence', None)
        self.smoke.pop('enabled', None)
        files = self.reject()
        self.assertIn('apps/wechat/module-on-login.xml', files)

    def export_selected_candidate(self):
        # Reuse a real SELECTED report, with a synthetic missing-entry capture.
        root = self.capture.root
        table = Path(__file__).resolve().parents[1] / 'compatibility/wechat/acceptance-v2.json'
        record = json.loads(table.read_text())['records'][-1]
        static = record['staticReport']
        path = root / 'static-check.json'
        path.write_text(json.dumps(static))
        candidate = dict(
            schemaVersion=2, appId='wechat', status='PREPARED', identity=record['identity'],
            apkFiles=record['apkFiles'], sourceUrl=record['source']['url'], module=record['module'],
            ruleCatalog=static['ruleCatalog'], ruleCatalogSha256=static['ruleCatalog']['ruleCatalogSha256'],
            snapshot=static['snapshot'], recognition=record['recognition'],
            recognitionSha256=record['recognitionSha256'], expectedPlan=record['completePlan'],
            expectedExecutionSha256=record['executionSha256'], staticReport=path.name,
            staticReportSha256=codex_adaptation.sha256(path))
        self.capture.candidate = candidate
        self.capture.module = candidate['module']
        self.smoke = self.capture.smoke = self.capture._write_valid_capture()
        self.remove_tablet_entry()
        installed = self.capture.app_root / 'installed-identities.json'
        identities = json.loads(installed.read_text())
        identities['app']['baseApkSha256'] = candidate['identity']['apkSha256']
        identities['module']['baseApkSha256'] = candidate['module']['sha256']
        installed.write_text(json.dumps(identities))
        self.capture._refresh(installed)
        module = candidate['module']
        self.smoke.update(status='RUNTIME_REJECTED', installedIdentities=identities,
                          appId='wechat', packageName=candidate['identity']['packageName'],
                          abi=candidate['identity']['abi'], apkSha256=candidate['identity']['apkSha256'],
                          moduleApkSha256=module['sha256'], moduleSourceTreeSha256=module['sourceTreeSha256'],
                          ruleCatalogSha256=module['ruleCatalogSha256'], recognitionSha256=module['recognitionSha256'],
                          dependencyLockSha256=module['dependencyLockSha256'])
        self.reject()
        report = dict(schemaVersion=2, outcome='RUNTIME_INCOMPATIBLE', failedStage='runtime',
                      diagnostics=['Missing entry'], candidate=candidate, static=static,
                      module=candidate['module'], runtime=self.smoke)
        candidate_path = root / 'candidate-report.json'
        candidate_path.write_text(json.dumps(candidate))
        verdict = root / 'runtime-candidate-report.json'
        runtime_task.write_validation_report(report, verdict)
        self.assertTrue(runtime_task.export_runtime_adaptation(verdict, candidate_path, root, 'adapt'))
        return json.loads(candidate_path.read_text())

    def test_confirmed_runtime_rejection_reaches_adaptation_with_selected_static_plan(self):
        candidate = self.export_selected_candidate()
        self.assertTrue(codex_adaptation.eligible_candidate(candidate, [], 'wechat'))
        self.assertFalse(codex_adaptation.eligible_candidate(candidate, [candidate], 'wechat'))
        _, static = codex_adaptation._validate_candidate_static(candidate, self.capture.root)
        self.assertEqual('SELECTED', static['selection']['status'])
        self.assertEqual(candidate['expectedPlan'], static['selection']['plan'])

    def test_shared_repair_plan_replays_raw_runtime_evidence_and_refuses_known_input(self):
        from types import SimpleNamespace
        from ci import impad
        from module_ci.contract import Context, load_profile
        candidate = self.export_selected_candidate()
        root = self.capture.root
        ctx = Context(root, root, load_profile('wechat'))
        identity = candidate['identity']
        measured = dict(identity=dict(packageName=identity['packageName'], versionCode=identity['versionCode'],
                        apkFiles=[dict(role=item['role'], sha256=item['sha256']) for item in candidate['apkFiles']]),
                        signerSha256=identity['signerSha256'], versionName=identity['versionName'])
        check = ctx.write('check.json', dict(identity=identity, static=ctx.ref(candidate['staticReport']),
                                             regression=ctx.write(impad.REGRESSION, {})))
        data = dict(candidate=measured, checkReport=check, phase='judge', proof=ctx.ref(impad.VERDICT))
        self.assertEqual({'eligible': False, 'reason':'ALREADY_ACCEPTED'}, impad.planRepair(ctx, data))
        pool = SimpleNamespace(cases=[], v2_sha256='f'*64)
        with patch('scripts.ci.semantic_regression_baseline.load_verified_regression_pool', return_value=pool), \
             patch.dict(os.environ, GITHUB_SHA='c'*40):
            new = impad.planRepair(ctx, data)
            self.assertTrue(new['eligible'])
            self.assertEqual('judge', ctx.read(new['context'])['phase'])
            (self.capture.app_root/'module-on-login.xml').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                impad.planRepair(ctx, data)

    def test_tampered_handoff_is_rejected_before_claiming_an_issue(self):
        from scripts.ci import codex_task
        candidate = self.export_selected_candidate()
        root = self.capture.root
        (root / candidate['runtimeFailure']['evidence'][-1]['path']).write_bytes(b'changed')
        args = ['codex_task', 'claim', '--app-id', 'wechat', '--report', str(root / 'candidate-report.json'),
                '--directory', str(root / 'task')]
        with patch.dict(os.environ, GITHUB_REPOSITORY='owner/repo', GITHUB_RUN_ID='1'), \
             patch('sys.argv', args), patch.object(codex_task, 'candidate_records', return_value=[]), \
             patch.object(codex_task, 'claim') as claim:
            with self.assertRaisesRegex(ValueError, 'evidence changed'):
                codex_task.main()
            claim.assert_not_called()

    def test_selected_plan_requires_matching_runtime_verdict_and_unchanged_raw_evidence(self):
        candidate = self.export_selected_candidate()
        root = self.capture.root
        without_failure = dict(candidate, diagnostic={'selection': 'SELECTED'})
        del without_failure['runtimeFailure']
        for invalid in (without_failure, dict(candidate, diagnostic={'selection': 'NO_MATCH'})):
            with self.assertRaises(ValueError):
                codex_adaptation.eligible_candidate(invalid, [], 'wechat')
        for invalid in (without_failure, dict(candidate, expectedPlan={}),
                        dict(candidate, expectedExecutionSha256='0' * 64),
                        dict(candidate, runtimeFailure={'outcome': 'RUNTIME_INCOMPATIBLE', 'evidence': []})):
            with self.assertRaises(ValueError):
                codex_adaptation._validate_candidate_static(invalid, root)
        verdict = root / 'runtime-candidate-report.json'
        original = json.loads(verdict.read_text())
        for changed in (dict(original, outcome='UNAVAILABLE'), dict(original, candidate={}),
                        dict(original, runtime=dict(self.smoke, apkSha256='0' * 64)),
                        dict(original, module=dict(original['module'], sourceTreeSha256='0' * 64)),
                        dict(original, runtime=dict(self.smoke, status='RUNTIME_SMOKE_VERIFIED'))):
            verdict.write_text(json.dumps(changed))
            candidate['runtimeFailure']['evidence'][0]['sha256'] = codex_adaptation.sha256(verdict)
            with self.assertRaises(ValueError):
                codex_adaptation._validate_candidate_static(candidate, root)
        verdict.write_text(json.dumps(original))
        candidate['runtimeFailure']['evidence'][0]['sha256'] = codex_adaptation.sha256(verdict)
        (self.capture.app_root / 'module-on-login.xml').write_text('changed')
        with self.assertRaises(ValueError):
            codex_adaptation._validate_candidate_static(candidate, root)

    def test_rejection_claim_with_passing_raw_behavior_cannot_trigger_adaptation(self):
        with self.assertRaises(ValueError):
            self.reject()

    def test_environment_and_tampered_evidence_cannot_trigger_adaptation(self):
        for fault in ('hash', 'scope', 'installed', 'wrong_activity', 'missing_hook', 'missing_file'):
            with self.subTest(fault=fault):
                self.capture.smoke = self.capture._write_valid_capture()
                self.smoke = self.capture.smoke
                self.smoke['status'] = 'RUNTIME_REJECTED'
                self.remove_tablet_entry()
                if fault == 'missing_file':
                    self.smoke['evidence'] = self.smoke['evidence'][1:]
                else:
                    name = {'hash': 'module-on-login.xml', 'scope': 'manager-state-enabled.json',
                            'installed': 'installed-identities.json',
                            'wrong_activity': 'module-on-login-activity.txt',
                            'missing_hook': 'logcat.txt'}[fault]
                    path = self.capture.app_root / name
                    if fault == 'scope':
                        raw = json.loads(path.read_text()); raw['scopeRows'] = []
                        path.write_text(json.dumps(raw))
                    elif fault == 'installed':
                        raw = json.loads(path.read_text()); raw['module']['baseApkSha256'] = 'f' * 64
                        path.write_text(json.dumps(raw))
                    else:
                        path.write_text('invalid evidence')
                    if fault != 'hash':
                        self.capture._refresh(path)
                with self.assertRaises(ValueError):
                    self.reject()

    def test_runtime_result_exports_exact_failure_inputs_only_for_adapt(self):
        self.remove_tablet_entry()
        directory = self.capture.root
        candidate = dict(self.capture.candidate, status='PREPARED')
        candidate_path = directory / 'candidate-report.json'
        candidate_path.write_text(json.dumps(candidate))
        report_path = directory / 'runtime-candidate-report.json'
        report = {'outcome': 'RUNTIME_INCOMPATIBLE', 'candidate': candidate,
                  'diagnostics': ['Raw captures prove the entry is missing'],
                  'runtime': self.smoke}
        report_path.write_text(json.dumps(report))
        # In production the evidence lives under the downloaded runtime artifact.
        for operation, wanted in [('verify', False), ('adapt', True)]:
            with self.subTest(operation=operation):
                candidate_path.write_text(json.dumps(candidate))
                ready = runtime_task.export_runtime_adaptation(
                    report_path, candidate_path, directory, operation)
                self.assertIs(ready, wanted)
                actual = json.loads(candidate_path.read_text())
                self.assertEqual('INCOMPATIBLE' if wanted else 'PREPARED', actual['status'])
                if wanted:
                    self.assertTrue(actual['runtimeFailure']['evidence'])
                    copied = directory / 'agent-analysis'
                    codex_adaptation.copy_runtime_failure(actual, directory, copied)
                    self.assertTrue((copied / 'runtime-candidate-report.json').is_file())
                    self.assertTrue((copied / 'apps/wechat/module-on-login.xml').is_file())
        for outcome in ('ERROR', 'UNAVAILABLE', 'REGRESSION_FAILED', 'CANCELLED', 'VERIFIED'):
            report['outcome'] = outcome
            report_path.write_text(json.dumps(report))
            self.assertFalse(runtime_task.export_runtime_adaptation(
                report_path, candidate_path, directory, 'adapt'))

    def test_dynamic_failure_routes_to_adaptation_but_other_failures_do_not(self):
        workflows = parsed_workflows()
        workflow = workflows['compatibility-app.yml']
        from module_ci.policy import Run, repair_allowed
        from module_ci.contract import load_profile
        profile = load_profile('wechat')
        expression = workflow['jobs']['adapt']['if'].replace('!cancelled()', 'True')
        for outcome, expected in [('RUNTIME_INCOMPATIBLE', True), ('ERROR', False),
                                  ('UNAVAILABLE', False), ('REGRESSION_FAILED', False),
                                  ('CANCELLED', False), ('VERIFIED', False)]:
            for operation in ('adapt', 'verify'):
                with self.subTest(outcome=outcome, operation=operation):
                    run = Run(operation, 'schedule', 'refs/heads/main', 'NKU100/ImPad', 'NKU100', 'NKU100')
                    eligible = repair_allowed(run, profile, 'incompatible' if expected else outcome.lower())
                    context = {'needs.rules-analysis.outputs.eligible': str(eligible).lower(),
                               'github.ref': 'refs/heads/main', 'inputs.operation': operation,
                               'needs.prepare.result': 'success',
                               'needs.rules-analysis.result': 'success',
                               'needs.rules-analysis.outputs.candidate_status': 'PREPARED',
                               'needs.rules-analysis.outputs.validation_outcome': outcome,
                               'needs.prepare.outputs.pending_adaptation': 'false'}
                    self.assertEqual(expected and operation == 'adapt', _workflow_if(expression, context))
                    context['needs.rules-analysis.outputs.eligible'] = 'false'
                    self.assertFalse(_workflow_if(expression, context))
        context.update({'inputs.operation': 'adapt', 'needs.rules-analysis.outputs.eligible': 'true',
                        'needs.rules-analysis.result': 'failure',
                        'needs.rules-analysis.outputs.candidate_status': 'INCOMPATIBLE'})
        self.assertFalse(_workflow_if(expression, context))

    def test_runtime_failure_copy_rejects_tampering_and_path_escape(self):
        self.remove_tablet_entry()
        path = self.capture.app_root / 'module-on-login.xml'
        relative = path.relative_to(self.capture.root).as_posix()
        import hashlib
        report = {'runtimeFailure': {'outcome': 'RUNTIME_INCOMPATIBLE', 'evidence': [
            {'path': relative, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]}}
        path.write_text('changed')
        with self.assertRaises(ValueError):
            codex_adaptation.copy_runtime_failure(report, self.capture.root, self.capture.root / 'analysis')
        report['runtimeFailure']['evidence'][0]['path'] = '../outside'
        with self.assertRaises(ValueError):
            codex_adaptation.copy_runtime_failure(report, self.capture.root, self.capture.root / 'analysis')


if __name__ == '__main__':
    unittest.main()
