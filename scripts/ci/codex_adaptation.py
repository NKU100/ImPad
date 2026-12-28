"""Trusted controller for one Codex adaptation continuation and static validation."""

import argparse
import hashlib
import json
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import shlex

from scripts.ci.app_policy import get_policy, policy_for_report
from scripts.ci.discover_latest_wechat import append_github_output
from scripts.ci.download_url import validate_download_url
from scripts.ci.static_regression import (cached_historical_apk, ensure_apk,
    record_apk_inputs)
from scripts.ci.grouped_static_regression import (badge_regression_rows,
    regression_baseline_binding, regression_selection, run_group, run_grouped_regression,
    verify_grouped_regression)
from scripts.ci.semantic_regression_baseline import load_verified_regression_pool
from scripts.ci.apk_inputs import resolve_apk_inputs


MODEL = "gpt-6-luna"
REASONING = "xhigh"


def codex_cli_version(model):
    # The older CLI lists Astra but its first turn can fail with model_not_found.
    return "0.180.0-alpha.5.1" if model == "gpt-6.3-astra" else "0.162.0-alpha.17.2"


def model_settings():
    model = os.environ.get("IMPAD_CODEX_MODEL", "").strip() or MODEL
    effort = os.environ.get("IMPAD_CODEX_EFFORT", "").strip() or REASONING
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*", model):
        raise ValueError("Invalid Codex model ID")
    if effort not in {"none", "minimal", "low", "medium", "high", "xhigh"}:
        raise ValueError("Invalid Codex reasoning effort")
    return model, effort


def candidate_input_digest(report):
    base = report['identity']['apkSha256'].lower()
    if 'apkFiles' not in report:
        return base
    files = report['apkFiles']
    if not isinstance(files, list) or not files:
        raise ValueError('Candidate APK input list is empty')
    hashes = []
    for index, row in enumerate(files):
        if (not isinstance(row, dict) or row.get('role') != ('base' if index == 0 else 'split')
                or not isinstance(row.get('sha256'), str)
                or not re.fullmatch('[a-fA-F0-9]{64}', row['sha256'])):
            raise ValueError('Invalid candidate APK input')
        hashes.append(row['sha256'].lower())
    if hashes[0] != base:
        raise ValueError('Candidate base APK differs from its identity')
    # Keep existing single-APK issue markers and branch names stable.
    if len(hashes) == 1:
        return base
    return hashlib.sha256(b'impad-apk-set-v1\0' + b''.join(map(bytes.fromhex, hashes))).hexdigest()


def candidate_key(report):
    policy = policy_for_report(report)
    identity = report["identity"]
    code, digest = identity["versionCode"], identity["apkSha256"]
    if type(code) is not int or code <= 0 or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest, re.IGNORECASE):
        raise ValueError("Candidate version code or SHA-256 is invalid")
    if identity.get("abi") not in policy.supported_abis:
        raise ValueError("Candidate ABI is not registered for this app")
    return f"{policy.app_id}-{identity['packageName']}-{identity['abi']}-{code}-{candidate_input_digest(report)}"


def eligible_candidate(report, records, app_id=None):
    policy = policy_for_report(report, app_id)
    if report.get('status') != 'INCOMPATIBLE':
        return False
    from scripts.ci.semantic_protocol import validate_catalog, validate_snapshot
    if report.get('schemaVersion') != 2:
        raise ValueError('Adaptation requires a semantic schema-2 candidate')
    catalog = report.get('ruleCatalog')
    validate_catalog(catalog, policy.app_id)
    validate_snapshot(report.get('snapshot'))
    recognition = report.get('recognition')
    expected_recognition = {'appId': policy.app_id,
        'evaluatedRecognizerIds': recognition.get('evaluatedRecognizerIds') if isinstance(recognition, dict) else None,
        'ruleCatalogSha256': catalog['ruleCatalogSha256']}
    recognition_sha = hashlib.sha256(json.dumps(
        expected_recognition, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    failure = report.get('runtimeFailure')
    diagnostic = report.get('diagnostic')
    static_failure = (isinstance(diagnostic, dict) and 'runtimeFailure' not in report
                      and diagnostic.get('selection') in ('NO_MATCH', 'CONFLICT', 'INCOMPLETE',
                                                          'UNSUPPORTED_INPUT', 'EVALUATION_ERROR'))
    runtime_failure = (isinstance(failure, dict) and 'diagnostic' not in report
                       and failure.get('outcome') == 'RUNTIME_INCOMPATIBLE'
                       and isinstance(failure.get('evidence'), list) and failure['evidence'])
    if (recognition != expected_recognition or recognition_sha != report.get('recognitionSha256')
            or report.get('ruleCatalogSha256') != catalog['ruleCatalogSha256']
            or not (static_failure or runtime_failure)):
        raise ValueError('Candidate semantic recognition identity is invalid')
    candidate_key(report)
    identity = report['identity']
    validate_download_url(report.get('sourceUrl', ''))
    if (identity.get('packageName') != policy.package_name
            or identity.get('abi') not in policy.supported_abis
            or identity.get('signerSha256', '').lower() != policy.signer_sha256):
        raise ValueError('Candidate identity does not match the trusted app policy')
    if not isinstance(records, (list, tuple)):
        raise ValueError('Adaptation requires the validated acceptance record snapshot')
    candidate_inputs = report.get('apkFiles')
    candidate_hashes = ([row.get('sha256', '').lower() for row in candidate_inputs]
                        if isinstance(candidate_inputs, list) and candidate_inputs else
                        [identity['apkSha256'].lower()])
    existing = []
    for row in records:
        if not isinstance(row, dict):
            continue
        case_identity = row.get('identity', {})
        case_files = row.get('apkFiles')
        hashes = ([item.get('sha256', '').lower() for item in case_files]
                  if isinstance(case_files, list) and case_files else
                  [case_identity.get('apkSha256', '').lower()])
        existing.append((case_identity.get('apkSha256', '').lower(), hashes))
    if (identity['apkSha256'].lower(), candidate_hashes) in existing:
        return False
    return True


def validate_paths(paths, app_id="wechat"):
    policy = get_policy(app_id)
    app_test_prefix = policy.app_source_prefix.replace("/src/main/kotlin/", "/src/test/kotlin/", 1)
    shared_test_prefixes = [app_test_prefix]
    for source in policy.shared_source_paths:
        if source.startswith("compat-core/src/main/kotlin/"):
            shared_test_prefixes.append(source.split("/src/main/kotlin/", 1)[0] + "/src/test/kotlin/")
    rule_main_prefix = f"compat-rules/src/main/kotlin/io/github/nku100/impad/rules/{policy.app_id}/"
    rule_test_prefix = f"compat-rules/src/test/kotlin/io/github/nku100/impad/rules/{policy.app_id}/"
    shared_catalog = 'compat-rules/src/main/kotlin/io/github/nku100/impad/rules/RuleCatalog.kt'
    allowed_exact = set(policy.shared_source_paths) | {shared_catalog}
    allowed_prefixes = (policy.app_source_prefix, *shared_test_prefixes)
    allowed_prefixes += (rule_main_prefix, rule_test_prefix)
    for path in paths:
        if (path not in allowed_exact
                and not path.startswith(allowed_prefixes)):
            raise ValueError(f"Agent edit is outside the allowed adaptation paths: {path}")


def _worktree_tree(worktree, base):
    with tempfile.TemporaryDirectory(prefix='impad-proposed-tree-') as temporary:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temporary) / 'index'))
        subprocess.run(['git', 'read-tree', base], cwd=worktree, env=env, check=True)
        subprocess.run(['git', 'add', '-A'], cwd=worktree, env=env, check=True)
        return git(worktree, 'write-tree', env=env)


def _load_semantic_catalog(app_id, repository):
    from scripts.ci.semantic_protocol import validate_catalog
    repository = Path(repository).resolve()
    with tempfile.TemporaryDirectory(prefix='impad-semantic-catalog-') as temporary:
        report = Path(temporary) / 'catalog.json'
        arguments = shlex.join(['catalog', '--app-id', app_id, '--report', str(report)])
        subprocess.run(['./gradlew', '--no-daemon', ':compat-checker:run', '--args=' + arguments],
            cwd=repository, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True, timeout=300)
        catalog = json.loads(report.read_text())
    validate_catalog(catalog, app_id)
    return catalog


def _rules_acceptance(repository, app_id):
    pool = load_verified_regression_pool(repository, app_id)
    pool.assert_unchanged()
    if not pool.cases:
        raise ValueError(f'Rule adaptation requires existing accepted-v2 records for {app_id}')
    catalog = _load_semantic_catalog(app_id, repository)
    pool.assert_unchanged()
    return catalog, pool


def validate_candidate_binding(report, artifact_root, expected_catalog=None):
    """Verify the stage handoff before claiming an issue, without requiring the Android SDK."""
    from scripts.ci.candidate_selection import recognition_identity
    from scripts.ci.semantic_protocol import validate_check_report
    artifact_root = Path(artifact_root).resolve()
    relative = Path(report.get('staticReport', ''))
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise ValueError('Candidate static report path is malformed')
    static_path = (artifact_root / relative).resolve()
    static_path.relative_to(artifact_root)
    if (not static_path.is_file()
            or sha256(static_path) != report.get('staticReportSha256')):
        raise ValueError('Incompatible static report changed after candidate analysis')
    static = json.loads(static_path.read_text())
    validate_check_report(static, expected_app_id=report['appId'], expected_identity=report['identity'])
    recognition, digest = recognition_identity(static)
    selection = static['selection']
    replay = None
    if selection['status'] == 'SELECTED':
        from scripts.ci.runtime_task import read_runtime_handoff
        if (report.get('expectedPlan') != selection['plan']
                or report.get('expectedExecutionSha256') != selection['executionSha256']):
            raise ValueError('Runtime rejection does not match the selected static plan')
        replay = read_runtime_handoff(report, static, artifact_root)
    elif ('runtimeFailure' in report or not isinstance(report.get('diagnostic'), dict)
          or report['diagnostic'].get('selection') != selection['status']):
        raise ValueError('Candidate failure differs from the static selection')
    if (report.get('ruleCatalog') != static['ruleCatalog']
            or report.get('snapshot') != static['snapshot']
            or report.get('ruleCatalogSha256') != static['ruleCatalog']['ruleCatalogSha256']
            or report.get('recognition') != recognition
            or report.get('recognitionSha256') != digest
            or (expected_catalog is not None and static['ruleCatalog'] != expected_catalog)):
        raise ValueError('Candidate and static semantic identities differ')
    candidate_inputs = report.get('apkFiles')
    if (not isinstance(candidate_inputs, list) or len(candidate_inputs) != len(static['inputHashes'])
            or [(row.get('path'), row.get('sha256', '').lower()) for row in candidate_inputs]
            != [(row['path'], row['sha256'].lower()) for row in static['inputHashes']]):
        raise ValueError('Candidate APK inputs differ from the static report inputs')
    return static_path, static, replay


def _validate_candidate_static(report, artifact_root, expected_catalog=None):
    static_path, static, replay = validate_candidate_binding(report, artifact_root, expected_catalog)
    if replay is not None:
        from scripts.ci.runtime_task import verify_runtime_rejection
        verify_runtime_rejection(*replay)
    return static_path, static


def _protected_v2_paths(repository, pool):
    table_path = Path('compatibility') / pool.app_id / 'acceptance-v2.json'
    table = json.loads((Path(repository) / table_path).read_bytes())
    paths = {table_path.as_posix()}
    for record in table['records']:
        archive = record['evidenceArchive']
        paths.add(archive['manifestPath'])
        paths.update(item['path'] for item in archive['files'])
    return paths


def _validate_v2_tree(repository, base, proposed_tree, pool):
    pool.assert_unchanged()
    for path in _protected_v2_paths(repository, pool):
        source_bytes = (Path(repository) / path).read_bytes()
        for revision in (base, proposed_tree):
            subprocess.run(['git', 'cat-file', '-e', f'{revision}:{path}'], cwd=repository,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)
        original = subprocess.check_output(['git', 'show', f'{base}:{path}'], cwd=repository)
        proposed = subprocess.check_output(['git', 'show', f'{proposed_tree}:{path}'], cwd=repository)
        if original != source_bytes or proposed != source_bytes:
            raise ValueError(f'Accepted-v2 table or evidence archive changed: {path}')
    table = Path(repository) / 'compatibility' / pool.app_id / 'acceptance-v2.json'
    if hashlib.sha256(table.read_bytes()).hexdigest() != pool.v2_sha256:
        raise ValueError('Accepted-v2 table differs from the verified regression pool')


def _stage_regression_apks(pool, cache, apk_dir):
    selection = regression_selection(pool)
    staged_cases = {}

    def record_for(case):
        return {'identity': case['identity'],
                'source': dict(case['source'], apkFiles=case['apkFiles'])}

    def stage_sample(case, apk):
        identity = case['identity']
        inputs = record_apk_inputs(record_for(case), cache, apk)
        staged_base = apk_dir / f"{identity['versionCode']}-{identity['apkSha256'].lower()}.apk"
        shutil.copyfile(apk, staged_base)
        shutil.copyfile(apk, apk_dir / f"{identity['apkSha256'].lower()}.apk")
        for split in inputs[1:]:
            shutil.copyfile(split, apk_dir / split.name)
        staged_cases[case['recordId']] = (identity['versionName'],
            str(staged_base.relative_to(apk_dir.parent.parent)), identity['apkSha256'].lower())
        return {'inputSha256': [sha256(path) for path in inputs]}

    def fetch(case):
        return ensure_apk(record_for(case), cache, pool.app_id)

    apks = []
    for group in selection['selectedGroups']:
        staged = run_group(group,
            lambda case: cached_historical_apk(record_for(case), cache, pool.app_id),
            fetch, stage_sample)
        if staged['status'] == 'PASSED':
            apks.append(staged_cases[staged['recordId']])
        elif staged['status'] == 'SKIPPED':
            print(f"Skipping unavailable regression group {group['groupId']}", file=sys.stderr)
        else:
            raise ValueError(f"Could not stage regression group {group['groupId']}")
    return selection, apks


def copy_runtime_failure(report, artifact_root, analysis):
    failure = report.get('runtimeFailure')
    if failure is None:
        return
    if failure.get('outcome') != 'RUNTIME_INCOMPATIBLE' or not failure.get('evidence'):
        raise ValueError('Runtime failure export is incomplete')
    artifact_root = Path(artifact_root).resolve()
    for item in failure['evidence']:
        relative = Path(item['path'])
        if (relative.is_absolute() or '..' in relative.parts
                or not re.fullmatch(r'[a-f0-9]{64}', str(item.get('sha256', '')))):
            raise ValueError('Runtime failure evidence reference is malformed')
        source = (artifact_root / relative).resolve()
        source.relative_to(artifact_root)
        if not source.is_file() or sha256(source) != item['sha256']:
            raise ValueError('Runtime failure evidence changed before adaptation')
        destination = Path(analysis) / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def prepare_rules(repository, report_path, candidate_apk, directory):
    report = json.loads(Path(report_path).read_text())
    policy = policy_for_report(report)
    if sha256(candidate_apk) != report['identity']['apkSha256'].lower():
        raise ValueError('Candidate APK does not match the exact incompatible report')
    source_url = report.get('sourceUrl', '')
    validate_download_url(source_url)
    catalog, pool = _rules_acceptance(repository, policy.app_id)
    records = list(pool.cases)
    if not eligible_candidate(report, records, policy.app_id):
        raise ValueError('Candidate is not an incompatible semantic adaptation input')
    if report.get('acceptanceSnapshotSha256') not in (None, pool.v2_sha256):
        raise ValueError('Candidate report was analyzed against a different acceptance snapshot')
    artifact_root = Path(report_path).resolve().parent
    static_path, static_document = _validate_candidate_static(report, artifact_root, expected_catalog=catalog)
    inputs = resolve_apk_inputs(report, artifact_root)

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    worktree = directory / 'checkout'
    base = git(repository, 'rev-parse', 'HEAD')
    subprocess.run(['git', 'clone', '--quiet', '--no-local', '--no-checkout',
                    str(Path(repository).resolve()), str(worktree)], check=True)
    subprocess.run(['git', 'remote', 'remove', 'origin'], cwd=worktree, check=True)
    subprocess.run(['git', 'checkout', '--quiet', '--detach', base], cwd=worktree, check=True)
    agent_base = git(worktree, 'rev-parse', 'HEAD')

    apk_dir = worktree / 'work/apks'
    apk_dir.mkdir(parents=True)
    digest = report['identity']['apkSha256'].lower()
    candidate_filename = f'candidate-{digest}.apk'
    shutil.copyfile(candidate_apk, apk_dir / candidate_filename)
    apks = [(report['identity']['versionName'], f'work/apks/{candidate_filename}', digest)]
    cache = Path(repository) / '.cache' / f'{policy.app_id}-apks'
    selection = regression_selection(pool)
    regression_binding = regression_baseline_binding(pool)
    _selection, historical_apks = _stage_regression_apks(pool, cache, apk_dir)
    apks.extend(historical_apks)
    pool.assert_unchanged()

    analysis = worktree / 'work/analysis'
    analysis.mkdir(parents=True)
    (analysis / 'candidate-report.json').write_text(json.dumps(report, indent=2) + '\n')
    copy_runtime_failure(report, artifact_root, analysis)
    staged_static = analysis / report['staticReport']
    staged_static.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(static_path, staged_static)
    if sha256(staged_static) != report['staticReportSha256']:
        raise ValueError('Incompatible static report changed during staging')
    for item, source in zip(report['apkFiles'], inputs):
        destination = analysis / item['path']
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        if sha256(destination) != item['sha256'].lower():
            raise ValueError('Candidate APK changed during staging')
    pool.assert_unchanged()
    state = {
        'appId': policy.app_id,
        'worktree': str(worktree), 'base': base, 'agent_base': agent_base,
        'report': report, 'static': static_document,
        'acceptanceSnapshotSha256': pool.v2_sha256,
        'v2SnapshotSha256': pool.v2_sha256,
        'regressionBaseline': regression_binding,
        'regressionRecordIds': [group['groupId'] for group in selection['selectedGroups']],
        'apks': apks,
        'existing_tests': {str(path.relative_to(worktree)): sha256(path)
                           for module in ('app', 'compat-core', 'compat-rules', 'compat-checker')
                           for path in (worktree / module / 'src/test').rglob('*') if path.is_file()},
    }
    (directory / 'state.json').write_text(json.dumps(state, indent=2))
    (directory / 'candidate-report.json').write_text(json.dumps(report, indent=2) + '\n')


def run_bounded(command, cwd, env, log, timeout=None):
    with log.open("w") as output:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            result = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise TimeoutError(f"Command exceeded its {timeout}-second execution limit") from None
        except BaseException:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            raise
    if result:
        raise RuntimeError(f"Command failed with exit code {result}; raw output is retained only on the runner")


def gradle_command(app_id, runtime_assets=None):
    command = ["./gradlew", "--offline", "--no-daemon",
               ":app:testDebugUnitTest", ":app:testReleaseUnitTest",
               ":compat-core:test", ":compat-rules:test",
               ":compat-checker:test", ":app:verifyModuleMetadata", ":app:assembleDebug"]
    if app_id == 'wecom':
        command[3:3] = ['--no-parallel', '--max-workers=2']
    if runtime_assets is not None:
        command.insert(3, f'-PruntimeLocalAssets={Path(runtime_assets).as_posix()}')
    return command


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_existing_tests(worktree, existing_tests):
    for path, digest in existing_tests.items():
        if not (worktree / path).is_file() or sha256(worktree / path) != digest:
            raise ValueError("Existing regression tests must remain unchanged")


def git(cwd, *arguments, env=None):
    return subprocess.check_output(["git", *arguments], cwd=cwd, env=env).decode().strip()


def patch_tree(checkout, base, patch_path):
    """Reconstruct a checkpoint tree without changing the checkout or its index."""
    with tempfile.TemporaryDirectory() as temporary:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temporary) / 'index'))
        subprocess.run(['git', 'read-tree', base], cwd=checkout, env=env, check=True)
        if Path(patch_path).stat().st_size:
            subprocess.run(['git', 'apply', '--cached', str(Path(patch_path).resolve())],
                           cwd=checkout, env=env, check=True, stderr=subprocess.PIPE)
        return subprocess.check_output(['git', 'write-tree'], cwd=checkout, env=env).decode().strip()


def prepare(repository, report_path, candidate_apk, directory):
    return prepare_rules(repository, report_path, candidate_apk, directory)


def run_model(directory, prompt_path):
    from scripts.ci.codex_goal import run_model_goal
    run_model_goal(directory, prompt_path)


def unverified_report(report):
    result = {key: value for key, value in report.items()
              if key not in {'validatedPatchSha256', 'validatedBaseCommit'}}
    if report.get('status') not in {'INCOMPATIBLE', 'ROUTING_REVIEW_REQUIRED'}:
        result['status'] = 'NEEDS_HOOK_REVIEW'
    return result


def _validate_rules(directory, state, policy, worktree):
    from scripts.ci.candidate_selection import (
        prepare_candidate_from_adaptation_report, prepare_module, recognition_identity,
        write_local_runtime_assets,
    )
    from scripts.ci.redroid_prepare_apps import write_candidate

    base = state.get('agent_base', state['base'])
    if git(worktree, 'rev-parse', 'HEAD') != base:
        raise ValueError('Agent must leave adaptation changes uncommitted')
    tracked = git(worktree, 'diff', '--name-only', base).splitlines()
    new_files = git(worktree, 'ls-files', '--others', '--exclude-standard').splitlines()
    paths = tracked + new_files
    validate_paths(paths, policy.app_id)
    if any((worktree / path).is_symlink() for path in paths):
        raise ValueError('Adaptation files must not be symbolic links')
    validate_existing_tests(worktree, state['existing_tests'])
    _catalog, pool = _rules_acceptance(worktree, policy.app_id)
    binding = regression_baseline_binding(pool)
    if (pool.v2_sha256 != state['v2SnapshotSha256']
            or binding != state['regressionBaseline']):
        raise ValueError('Grouped v2 regression baseline changed during adaptation')
    pool.assert_unchanged()

    proposed_tree = _worktree_tree(worktree, base)
    _validate_v2_tree(worktree, base, proposed_tree, pool)

    candidate_report = dict(state['report'])
    if candidate_report.get('status') != 'INCOMPATIBLE':
        raise ValueError('Model adaptation must start from a shared-checker incompatible candidate')
    identity = candidate_report['identity']
    candidate_digest = identity['apkSha256'].lower()
    candidate_apk = worktree / 'work/apks' / f'candidate-{candidate_digest}.apk'
    if not candidate_apk.is_file() or sha256(candidate_apk) != candidate_digest:
        raise ValueError('Exact candidate APK changed during the model adaptation')

    runtime_root = worktree / 'work/runtime-smoke'
    runtime_root.mkdir(parents=True, exist_ok=True)
    staged_apk = runtime_root / f'{policy.app_id}-{candidate_digest}.apk'
    shutil.copyfile(candidate_apk, staged_apk)
    analysis_root = worktree / 'work/analysis'
    exact_inputs = resolve_apk_inputs(candidate_report, analysis_root) if candidate_report.get('apkFiles') else []
    for item, path in zip(candidate_report.get('apkFiles', []), exact_inputs):
        destination = runtime_root / item['path']
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    pending = dict(candidate_report, status='STATIC_VERIFIED_PENDING_RUNTIME')
    adaptation_report = runtime_root / 'adaptation-report.json'
    adaptation_report.write_text(json.dumps(pending, indent=2) + '\n')
    prepared = prepare_candidate_from_adaptation_report(
        policy.app_id, adaptation_report, runtime_root, repository=worktree)
    static_path = runtime_root / prepared['staticReport']
    static = json.loads(static_path.read_text())
    from scripts.ci.semantic_protocol import validate_check_report
    validate_check_report(static, expected_app_id=policy.app_id, expected_identity=identity)
    selection = static.get('selection', {})
    recognition, recognition_sha = recognition_identity(static)
    if selection.get('status') != 'SELECTED':
        raise ValueError('Adapted candidate did not produce one selected complete semantic plan')
    if (prepared.get('expectedPlan') != selection.get('plan')
            or prepared.get('expectedExecutionSha256') != selection.get('executionSha256')
            or prepared.get('ruleCatalog') != static.get('ruleCatalog')
            or prepared.get('snapshot') != static.get('snapshot')
            or prepared.get('recognition') != recognition
            or prepared.get('recognitionSha256') != recognition_sha):
        raise ValueError('Prepared candidate differs from the checker complete semantic plan')

    regression_root = runtime_root / 'regression'
    grouped_report = run_grouped_regression(
        pool, regression_root, worktree / 'work/apks', worktree)
    try:
        verified = verify_grouped_regression(
            pool, regression_root / 'results.json', static['executionIdentity'])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError(f'REGRESSION_FAILED: grouped v2 report did not verify: {error}') from error
    badge_rows = badge_regression_rows(verified)
    if (grouped_report != verified or badge_rows is None
            or any(row.get('status') == 'FAILED' for row in badge_rows)):
        raise ValueError('REGRESSION_FAILED: one or more selected v2 behavior groups failed')
    pool.assert_unchanged()
    _validate_v2_tree(worktree, base, _worktree_tree(worktree, base), pool)

    write_local_runtime_assets(prepared, policy.app_id, runtime_root)
    run_bounded(gradle_command(policy.app_id, runtime_root.relative_to(worktree)),
                worktree, dict(os.environ), directory / 'build.log', timeout=600)
    module_apk = worktree / 'app/build/outputs/apk/debug/app-debug.apk'
    prepared['module'] = prepare_module(module_apk, static, worktree)
    prepared['status'] = 'PREPARED'
    write_candidate(prepared, runtime_root)
    candidate_report_path = runtime_root / 'candidate-report.json'
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=runtime_root,
                                     prefix='.candidate-report-', suffix='.tmp', delete=False) as temporary:
        temporary.write(json.dumps(prepared, indent=2) + '\n')
        temporary_report_path = Path(temporary.name)
    temporary_report_path.replace(candidate_report_path)
    (worktree / 'work/analysis/candidate-report.json').write_text(
        json.dumps(prepared, indent=2) + '\n')

    if not (worktree / 'work/analysis/adaptation-summary.json').is_file():
        raise ValueError('Adaptation summary is missing from the isolated model checkout')
    from scripts.ci.adaptation_summary import read_summary
    plan = prepared['expectedPlan']
    report = {
        'schemaVersion': 2,
        'appId': policy.app_id,
        'status': 'STATIC_VERIFIED_PENDING_RUNTIME',
        'identity': identity,
        'sourceUrl': candidate_report['sourceUrl'],
        'apkFiles': prepared['apkFiles'],
        'expectedPlan': plan,
        'expectedExecutionSha256': prepared['expectedExecutionSha256'],
        'ruleCatalog': prepared['ruleCatalog'],
        'snapshot': prepared['snapshot'],
        'recognition': prepared['recognition'],
        'recognitionSha256': prepared['recognitionSha256'],
        'ruleCatalogSha256': prepared['ruleCatalogSha256'],
        'acceptanceSnapshotSha256': state['acceptanceSnapshotSha256'],
        'v2SnapshotSha256': state['v2SnapshotSha256'],
        'regressionRecordIds': state['regressionRecordIds'],
        'regressionBaseline': state['regressionBaseline'],
        'checkedVersions': list(dict.fromkeys(version for version, _, _ in state['apks'])),
        'blockers': [],
        'hooks': [{'hookId': hook['role'], 'status': 'UNIQUE_MATCH',
                   'selectedDescriptor': hook['descriptor'],
                   'candidateDescriptors': [hook['descriptor']]}
                  for hook in plan['hooks']],
        'adaptationSummary': read_summary(worktree / 'work/analysis/adaptation-summary.json'),
        'validatedPatchSha256': '',
        'validatedBaseCommit': base,
    }
    if candidate_report.get('sourceArchiveSha256'):
        report['sourceArchiveSha256'] = candidate_report['sourceArchiveSha256']
    for path in new_files:
        subprocess.run(['git', 'add', '--', path], cwd=worktree, check=True)
    subprocess.run(['git', 'diff', '--check', base], cwd=worktree, check=True)
    with (directory / 'adaptation.patch').open('wb') as patch:
        subprocess.run(['git', 'diff', '--binary', '--full-index', base], cwd=worktree,
                       stdout=patch, check=True)
    report['validatedPatchSha256'] = sha256(directory / 'adaptation.patch')
    report['validatedBaseCommit'] = base
    (directory / 'candidate-report.json').write_text(json.dumps(report, indent=2) + '\n')


def validate(directory):
    state = json.loads((directory / "state.json").read_text())
    (directory / "candidate-report.json").write_text(json.dumps(unverified_report(state['report']), indent=2) + '\n')
    policy = get_policy(state.get("appId"))
    worktree = Path(state["worktree"])
    _validate_rules(directory, state, policy, worktree)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["eligibility", "prepare", "model", "validate"])
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--apk", type=Path)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--prompt", type=Path)
    args = parser.parse_args()
    if args.stage == "eligibility":
        report = json.loads(args.report.read_text())
        policy = get_policy(args.app_id)
        _catalog, pool = _rules_acceptance(args.repository.resolve(), policy.app_id)
        _validate_candidate_static(report, args.report.resolve().parent)
        eligible = eligible_candidate(report, pool.cases, policy.app_id)
        append_github_output(Path(os.environ["GITHUB_OUTPUT"]), {
            "adaptation_eligible": str(eligible).lower(),
            "routing_review_required": "false",
        })
        print("Codex adaptation eligible:", eligible)
    elif args.stage == "prepare":
        prepare(args.repository.resolve(), args.report, args.apk.resolve(), args.directory.resolve())
    elif args.stage == "model":
        run_model(args.directory.resolve(), args.prompt)
    else:
        validate(args.directory.resolve())


if __name__ == "__main__":
    main()
