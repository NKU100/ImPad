"""Exercise the pinned controller with ImPad profiles and the caller's actual inputs."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from ci import impad
from module_ci.contract import Context, load_profile
from module_ci.flow import Pipeline
from module_ci.policy import Run
from scripts.test_dexkit_gradle_integration import parsed_workflows
from scripts.test_runtime_validation_workflow import _workflow_if


class AcceptanceReuseWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.workflows = parsed_workflows(include_framework=True)
        self.workflow = self.workflows['compatibility.yml']
        self.run_info = Run('adapt', 'schedule', 'refs/heads/main', 'NKU100/ImPad', 'NKU100', 'NKU100')
        self.profile = load_profile('wechat')

    def test_only_scheduled_official_checks_can_reuse_acceptance(self):
        for app in ('wechat', 'wecom', 'qq'):
            profile = load_profile(app)
            self.assertTrue(self.run_info.reusable(profile))
            for field, value in [('event', 'workflow_dispatch'), ('ref', 'refs/heads/topic'),
                                 ('actor', 'contributor'), ('rerunner', 'contributor'),
                                 ('operation', 'verify'), ('url', 'https://example.com/app.apk'),
                                 ('module_run_id', '123'), ('module_artifact', 'upload'),
                                 ('mode', 'artifact'), ('mode', 'checkpoint'), ('pending', True)]:
                with self.subTest(app=app, field=field):
                    self.assertFalse(replace(self.run_info, **{field: value}).reusable(profile))

    def test_reuse_skips_build_runtime_and_pure_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ctx = Context(root, root, self.profile)
            apk = ctx.write('base.apk', ['fixture'])
            candidate = dict(identity=dict(packageName=self.profile['packageName'], versionCode=7,
                                           apkFiles=[dict(role='base', sha256=apk['sha256'])]),
                             signerSha256=self.profile['signers'][0], versionName='7', abi='arm64-v8a',
                             bundle=ctx.write('bundle.json', dict(apks=[apk])))
            adapter = Mock()
            adapter.check.return_value = dict(candidate='matched', regression='passed', checkKey='b'*64,
                                               reason='MATCHED', report=ctx.write('check.json', {}))
            adapter.lookup.return_value = dict(hit=True, recordId='previous', proof=ctx.write('proof.json', {}))
            adapter.build.return_value = dict(module=ctx.write('module.apk', []), tools=ctx.write('tools.json', {}))
            for pending, expected in [(False, ['check', 'lookup']), (True, ['check', 'build'])]:
                adapter.reset_mock()
                flow = Pipeline(ctx, adapter, replace(self.run_info, pending=pending))
                state = flow.prepare(candidate, 'validation')
                self.assertEqual(expected, [call[0] for call in adapter.mock_calls])
                self.assertEqual('fresh' if pending else 'reused', state['origin'])
                self.assertEqual(pending, 'build' in state)
            adapter.reset_mock()
            adapter.check.return_value.update(regression='failed')
            self.assertEqual('rejected', Pipeline(ctx, adapter, self.run_info).prepare(candidate, 'key')['verdict'])
            adapter.lookup.assert_not_called()
            adapter.build.assert_not_called()

    def test_reused_success_is_exported_without_fake_runtime_report(self):
        wrapper = self.workflows['runtime-validation.yml']['true']['workflow_call']['outputs']
        self.assertEqual('${{ jobs.validation.outputs.acceptance_reused }}', wrapper['acceptance_reused']['value'])
        self.assertEqual('${{ jobs.prepare.outputs.acceptance_reused }}',
                         self.workflow['true']['workflow_call']['outputs']['acceptance_reused']['value'])
        self.assertEqual({'validation_outcome': 'VERIFIED'}, impad.outcome(None, dict(origin='reused')))
        self.assertIsNone(self.run_info.mutation(self.profile, 'verified', 'reused'))

    def test_schedule_and_manual_routing_use_actual_workflow_conditions(self):
        jobs = self.workflow['jobs']
        smoke = jobs['smoke']['if']
        evidence = next(step for step in jobs['result']['steps']
                        if 'runtime-smoke' in step.get('with', {}).get('name', ''))
        for active in [False, True]:
            context = {'needs.prepare.outputs.runtime': str(active).lower()}
            self.assertEqual(active, _workflow_if(smoke, context))
            self.assertEqual(active, _workflow_if(evidence['if'], context))
        self.assertEqual("!cancelled() && needs.prepare.result == 'success'", jobs['result']['if'])

    def test_pending_adaptation_disables_reuse_and_preserves_runtime_artifacts(self):
        call = self.workflows['compatibility-app.yml']['jobs']['rules-analysis']
        wrapper = self.workflows['runtime-validation.yml']['jobs']['validation']
        self.assertEqual('${{ inputs.pending_adaptation }}', wrapper['with']['pending_adaptation'])
        for pending, expected in [('true', False), ('false', True), ('', True)]:
            has_task = _workflow_if(call['with']['pending_adaptation'],
                                    {'needs.prepare.outputs.pending_adaptation': pending})
            self.assertEqual(expected, replace(self.run_info, pending=has_task).reusable(self.profile))
