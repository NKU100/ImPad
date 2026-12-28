"""Exercise the managed Codex account using only a disposable local challenge."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from scripts.ci.codex_goal import AppServer, authentication_refresh_log_summary, run_goal
from scripts.ci.codex_session_checkpoint import restore_session, save_session


MODEL = 'gpt-6.3-astra'
EFFORT = 'xhigh'


class ProbeServer(AppServer):
    calls = 0
    command_ok = False
    response_ok = False
    rerouted = False

    def read(self):
        event = super().read()
        if event.get('method') == 'model/rerouted':
            self.rerouted = True
        if event.get('method') == 'item/completed':
            item = event['params']['item']
            if item['type'] == 'commandExecution' and item.get('exitCode') == 0:
                self.command_ok = True
            if item['type'] == 'agentMessage' and item.get('text', '').strip():
                self.response_ok = True
        return event

    def request(self, method, params):
        if method == 'turn/start':
            self.calls += 1
            if self.calls > 2 or (params.get('model'), params.get('effort')) != (MODEL, EFFORT):
                raise RuntimeError('unexpected turn')
        result = super().request(method, params)
        if method in ('thread/start', 'thread/resume'):
            if (result.get('model'), result.get('reasoningEffort')) != (MODEL, EFFORT):
                raise RuntimeError('unexpected model settings')
            print(f'{method} confirmed {MODEL} {EFFORT}', flush=True)
        return result


def run_phase(root, thread=None):
    checkout = root / 'checkout'
    marker = secrets.token_hex(16) + '\n'
    (checkout / 'challenge.txt').write_text(marker)
    answer = checkout / 'result.txt'
    answer.unlink(missing_ok=True)

    def verify(_):
        if answer.is_symlink() or not answer.is_file() or answer.read_text() != marker:
            raise ValueError('Wrong result. Copy the current challenge again.')

    env = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG', 'CODEX_HOME') if key in os.environ}
    client = ProbeServer(root, env)
    try:
        account = client.request('account/read', {'refreshToken': True}).get('account') or {}
        if account.get('type') != 'chatgpt':
            raise RuntimeError('missing managed login')
        print('Managed ChatGPT authentication confirmed', flush=True)
        status = run_goal(
            client, root, 'This is an isolated synthetic test. Use the shell tool for the copy.',
            {'nativeThreadId': thread} if thread else None,
            verifier=verify, checkpoint=lambda *_: None,
            objective_override='Run "cp challenge.txt result.txt && cmp challenge.txt result.txt" in the current '
                               'directory. A new challenge replaces the previous one each time. Do nothing else, '
                               'mark this Goal complete and reply DONE.',
        )
        print(f'Turn requests={client.calls} agent response={client.response_ok} '
              f'shell success={client.command_ok} rerouted={client.rerouted}', flush=True)
        if status != 'verified':
            raise RuntimeError((root / 'goal-diagnostics.json').read_text())
        if client.rerouted or not client.response_ok or not client.command_ok or not client.calls:
            raise RuntimeError('missing direct model response or command')
        if thread and client.thread_id != thread:
            raise RuntimeError('unexpected thread')
        print('Goal verified with a model response, shell execution and exact file match', flush=True)
        return client.thread_id
    except Exception:
        refresh = authentication_refresh_log_summary(root / 'app-server.stderr.log')
        if refresh['outcome'] == 'failure_recorded':
            print('Managed refresh failure', refresh['reason'], refresh['httpStatus'], flush=True)
        raise
    finally:
        client.close()


def main():
    os.environ.update(IMPAD_CODEX_MODEL=MODEL, IMPAD_CODEX_EFFORT=EFFORT)
    home = Path(os.environ['CODEX_HOME'])
    with tempfile.TemporaryDirectory(dir=os.environ['RUNNER_TEMP']) as tmp:
        root = Path(tmp)
        key = root / 'identity'
        help_text = subprocess.run(['age-keygen', '--help'], capture_output=True, text=True)
        flags = ['-pq=false'] if '-pq=false' in help_text.stdout + help_text.stderr else []
        subprocess.run(['age-keygen', *flags, '-o', key], capture_output=True, check=True)
        recipient = subprocess.check_output(['age-keygen', '-y', key], text=True).strip()
        os.environ['CODEX_TRACE_RECIPIENT'] = recipient
        (root / 'state.json').write_text('{}')
        work = root / 'checkout/work'
        (work / 'analysis').mkdir(parents=True)
        (work / 'apks').mkdir()
        fixture = b'ImPad synthetic Goal fixture'
        digest = hashlib.sha256(fixture).hexdigest()
        (work / 'apks' / f'candidate-{digest}.apk').write_bytes(fixture)
        (work / 'analysis/candidate-report.json').write_text(json.dumps({'identity': {'apkSha256': digest}}))
        thread = run_phase(root)
        if not save_session(root, home, recipient, key.read_text()):
            raise RuntimeError('missing native session')
        # Retain the refreshed login in place. Resume only from the encrypted checkpoint.
        prior = root / 'prior'
        prior.mkdir()
        for path in home.iterdir():
            if path.name != 'auth.json':
                path.rename(prior / path.name)
        restore_session(root, home, key.read_text(), recipient)
        print('Encrypted native checkpoint restored into clean session storage', flush=True)
        run_phase(root, thread)
        print('VERIFIED: Astra xhigh new and resumed Goals on the same thread', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Never forward account data, tool output or an untrusted error to the public log.
        codes = ('model_not_in_accessible_catalog', 'model_not_found', 'unsupported_value',
                 'unsupported_model', 'model_not_supported', 'not supported when using Codex',
                 'not supported with your current plan', 'insufficient_quota', 'usage_limit_reached',
                 'rate_limit_exceeded', 'refresh_token_expired', 'refresh_token_invalidated',
                 'refresh_token_reused', 'invalid_grant', 'unexpected model settings',
                 'missing managed login', 'Sandbox preflight failed', 'unexpected turn',
                 'missing direct model response or command', 'unexpected thread')
        reason = next((code for code in codes if code in str(error)), 'probe failed')
        print(f'Astra xhigh: {reason}', file=sys.stderr)
        sys.exit(1)
