"""Behavior contracts for task-level assignment; records are invented inline."""
import datetime as dt
import importlib.machinery
import importlib.util
import json
from pathlib import Path

import pytest

SALT = '00' * 32
POLICY = dict(id='test-policy', salt_hex=SALT, activation_at='2026-11-30T00:00:00Z',
              projects=['demo'], routes=[('codex', 'example-model')])
NOW = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
ARGS = ['demo-000001', '--harness', 'codex', '--model', 'example-model']
NOTE = 'effort: test-policy — unit demo-000001 — assigned medium'


@pytest.fixture
def mod():
    path = Path(__file__).with_name('review-effort')
    assert path.exists(), 'assignment helper must exist'
    loader = importlib.machinery.SourceFileLoader('review_effort', str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Records:
    def __init__(self, notes=(), *, task_id='demo-000001', aliases=None):
        self.task = dict(id=task_id, status='doing', notes=list(notes))
        self.aliases = aliases or {}
        self.others = {}
        self.writes = []
        self.reads = 0

    def resolve(self, ids):
        self.reads += 1
        return {x: dict(input=x, status='resolved', id=self.aliases.get(x, x),
                        prefix=self.aliases.get(x, x).split('-')[0]) for x in ids}

    def show(self, task_id):
        self.reads += 1
        if task_id == self.task['id']:
            return self.task
        if task_id in self.others:
            return self.others[task_id]
        raise KeyError('unavailable move record')

    def note(self, task_id, text):
        assert task_id == self.task['id']
        self.writes.append(text)
        self.task['notes'].append(dict(at='2026-12-01T00:00:00Z', text=text))


def note(text, at='2026-11-29T23:59:59Z'):
    return dict(text=text, at=at)


def call(mod, capsys, records, *, policy=POLICY, args=ARGS):
    code = mod.main(args, tasks=records, policy=policy, now=NOW)
    out = capsys.readouterr()
    return code, json.loads(out.out) if out.out else None, out.err


@pytest.mark.parametrize('unit,expected', [('demo-000000', 'high'), ('demo-000001', 'medium')])
def test_literal_hash_vectors(mod, unit, expected):
    # Independent compact payload digests begin 6d and 78 respectively.
    assert mod.arm_of('test-policy', SALT, unit) == expected


def test_first_repeat_retry_reopen_write_once(mod, capsys):
    r = Records()
    code, out, _ = call(mod, capsys, r)
    assert code == 0
    assert out == dict(status='assigned', policy='test-policy', unit='demo-000001',
                       assigned='medium', recorded=True, reason=None)
    r.task['status'] = 'done'
    assert call(mod, capsys, r)[1]['assigned'] == 'medium'
    r.task['status'] = 'doing'
    assert call(mod, capsys, r)[1]['assigned'] == 'medium'
    assert r.writes == [NOTE]


@pytest.mark.parametrize('text', ['review: spec round 1 — reviewer: human',
                                 'review: spec round 1 — builder',
                                 'review: impl round 2 — reviewer: codex'])
def test_any_prior_review_excludes(mod, capsys, text):
    r = Records([note(text)])
    code, out, _ = call(mod, capsys, r)
    assert code == 0 and out['status'] == 'excluded' and out['assigned'] is None
    assert r.writes == []


@pytest.mark.parametrize('text,at,status', [
    ('review: spec', '2026-11-30T00:00:00Z', 'assigned'),
    ('review: impl', '2026-11-30T01:00:00Z', 'assigned'),
    ('prose review: spec', 'invalid', 'assigned'),
    ('review: spec', '2026-11-30T00:30:00+01:00', 'excluded'),
    ('review: spec', '2026-11-29T23:30:00-01:00', 'assigned'),
])
def test_cutoff_instants_and_anchoring(mod, capsys, text, at, status):
    assert call(mod, capsys, Records([note(text, at)]))[1]['status'] == status


@pytest.mark.parametrize('at', ['invalid', '2026-11-29', '2026-11-29T00:00:00', None])
def test_bad_relevant_time_is_error(mod, capsys, at):
    r = Records([note('review: spec', at)])
    assert call(mod, capsys, r)[0] == 2
    assert r.writes == []


def test_late_historical_review_preserves_assignment(mod, capsys):
    r = Records()
    call(mod, capsys, r)
    r.task['notes'].append(note('review: spec builder'))
    code, out, _ = call(mod, capsys, r)
    assert code == 0 and out['status'] == 'excluded' and out['recorded'] is True
    assert r.writes == [NOTE] and r.task['notes'][0]['text'] == NOTE


@pytest.mark.parametrize('change,status', [
    ({'activation_at': None}, 'inactive'),
    ({'activation_at': '2027-01-01T00:00:00Z'}, 'inactive'),
    ({'projects': []}, 'unsupported'), ({'routes': []}, 'unsupported'),
])
def test_policy_and_route_prevent_writes(mod, capsys, change, status):
    r = Records()
    assert call(mod, capsys, r, policy={**POLICY, **change})[1]['status'] == status
    assert r.writes == []


def test_production_waits_until_activation_and_compute_is_pure(mod, capsys):
    r = Records()
    before = dt.datetime(2026, 11, 29, 23, 59, 59, tzinfo=dt.timezone.utc)
    assert mod.main(ARGS, tasks=r, policy=mod.POLICY, now=before) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'inactive'
    assert r.writes == []
    r = Records()
    code, out, _ = call(mod, capsys, r, args=['compute', 'demo-000001'])
    assert code == 0 and out['assigned'] == 'medium' and out['recorded'] is False
    assert r.reads == 0 and r.writes == []


def test_production_enrolls_at_approved_activation(mod, capsys):
    r = Records(task_id='flows-000001')
    boundary = dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc)
    args = ['flows-000001', '--harness', 'codex', '--model', 'gpt-6.1-sol']
    assert mod.main(args, tasks=r, policy=mod.POLICY, now=boundary) == 0
    out = json.loads(capsys.readouterr().out)
    assert out['status'] == 'assigned' and out['recorded'] is True
    assert out['assigned'] in {'medium', 'high'}
    assert len(r.writes) == 1


def test_matching_duplicates_reuse(mod, capsys):
    r = Records([note(NOTE), note(NOTE)])
    assert call(mod, capsys, r)[1]['assigned'] == 'medium'
    assert r.writes == []


@pytest.mark.parametrize('text', [NOTE.replace('medium', 'high'),
                                NOTE.replace('000001', '000002'),
                                'effort: test-policy — broken',
                                NOTE.replace('test-policy', 'other-policy')])
def test_contradictory_or_malformed_notes_fail(mod, capsys, text):
    r = Records([note(NOTE), note(text)])
    assert call(mod, capsys, r)[0] == 2
    assert not r.writes


@pytest.mark.parametrize('current', ['new-000001'])
def test_rename_retains_noted_unit(mod, capsys, current):
    r = Records([note(NOTE)], task_id=current, aliases={'demo-000001': current})
    policy = {**POLICY, 'projects': [current.split('-')[0]]}
    code, out, _ = call(mod, capsys, r, policy=policy, args=[current, *ARGS[1:]])
    assert code == 0 and out['unit'] == 'demo-000001' and out['assigned'] == 'medium'
    assert not r.writes


def test_first_assignment_after_prefix_rename_uses_frozen_project(mod, capsys):
    r = Records(task_id='new-000001', aliases={'demo': 'new', 'demo-000001': 'new-000001'})
    code, out, _ = call(mod, capsys, r, args=['new-000001', *ARGS[1:]])
    assert code == 0 and out['unit'] == 'demo-000001' and out['assigned'] == 'medium'


@pytest.mark.parametrize('mutation', ['unresolved', 'wrong-unit', 'missing-history', 'bad-history', 'moved-without-note'])
def test_uncertain_identity_or_history_is_error(mod, capsys, mutation):
    r = Records([note(NOTE)])
    if mutation == 'unresolved':
        r.resolve = lambda ids: {x: dict(status='unregistered') for x in ids}
    elif mutation == 'wrong-unit':
        r.task['notes'] = [note(NOTE.replace('000001', '000002'))]
    elif mutation == 'missing-history':
        r.task['notes'] = None
    elif mutation == 'bad-history':
        r.task['notes'] = [dict(at='2026-11-29T00:00:00Z')]
    else:
        r.task['notes'] = []
        r.task['moved_from'] = 'other-aaaaaa'
    assert call(mod, capsys, r)[0] == 2
    assert not r.writes


def test_tasks_missing_and_failure_exit_codes(mod, capsys):
    r = Records()
    r.show = lambda _: (_ for _ in ()).throw(mod.MissingTask('missing'))
    assert call(mod, capsys, r)[0] == 1
    r.show = lambda _: (_ for _ in ()).throw(mod.EffortError('unavailable'))
    assert call(mod, capsys, r)[0] == 2


def test_invalid_id_never_calls_tasks(mod, capsys):
    r = Records()
    assert call(mod, capsys, r, args=['-bad', *ARGS[1:]])[0] == 2
    assert r.reads == 0


def test_helper_is_runnable():
    assert Path(__file__).with_name('review-effort').is_file(), 'missing assignment command'


@pytest.mark.parametrize('channel', ['stdout', 'stderr'])
@pytest.mark.parametrize('payload,rc,expected', [
    ({'error': {'kind': 'task_not_found', 'detail': 'missing'}}, 1, 1),
    ({'error': {'kind': 'claimed', 'detail': 'held'}}, 1, 2),
    ({'task': {}, 'warnings': ['commit_failed: fixture Git error']}, 0, 2),
])
def test_real_tasks_adapter_error_envelopes(mod, capsys, monkeypatch, payload, rc, expected, channel):
    from types import SimpleNamespace
    def run(argv, **kwargs):
        assert argv[0] == 'tasks' and argv[-1] == '--json'
        if argv[1] == 'resolve':
            data = {'results': [{'input': 'demo-000001', 'status': 'resolved',
                                 'id': 'demo-000001'}], 'warnings': []}
            return SimpleNamespace(returncode=0, stdout=json.dumps(data))
        assert argv[1:3] == ['show', 'demo-000001']
        return SimpleNamespace(returncode=rc, stdout=json.dumps(payload) if channel == 'stdout' else '',
                               stderr=json.dumps(payload) if channel == 'stderr' else '')
    monkeypatch.setattr(mod.subprocess, 'run', run)
    assert mod.main(ARGS, policy=POLICY, now=NOW) == expected
    assert capsys.readouterr().out == ''


SCOPE_HOLD = 'demo-000001 stays held from scope by open decision(s): 3d39dba5-7098-446d-b42a-1f32aeb27c17'


@pytest.mark.parametrize('operation,response,diagnostic,exit_code', [
    ('resolve', FileNotFoundError('tasks executable missing'), 'could not launch', 2),
    ('show', TimeoutError(), 'timed out', 2),
    ('show', 'not JSON', 'invalid JSON', 2),
    ('note', {'error': {'kind': 'claimed', 'detail': 'held by another session'}},
     'claimed: held by another session', 2),
    ('note', {'warnings': ['commit_failed: hook rejected the commit']}, 'commit_failed:', 2),
    ('note', {'warnings': [SCOPE_HOLD, 'commit_deferred: staged changes']}, 'commit_deferred:', 2),
    ('note', {'warnings': ['commit_unavailable: missing Git']}, 'commit_unavailable:', 2),
    ('note', {'warnings': [SCOPE_HOLD]}, SCOPE_HOLD, 0),
])
def test_tasks_adapter_diagnostics(mod, capsys, monkeypatch, operation, response, diagnostic, exit_code):
    from subprocess import TimeoutExpired
    from types import SimpleNamespace

    def run(argv, **kwargs):
        command, target = argv[1:3]
        if command == operation:
            if isinstance(response, TimeoutError):
                raise TimeoutExpired(argv, kwargs['timeout'])
            if isinstance(response, OSError):
                raise response
            if isinstance(response, str):
                return SimpleNamespace(returncode=0, stdout=response)
            if 'error' in response:
                return SimpleNamespace(returncode=1, stdout='', stderr=json.dumps(response))
            return SimpleNamespace(returncode=0, stdout=json.dumps(response))
        if command == 'resolve':
            return SimpleNamespace(returncode=0, stdout=json.dumps({'results': [
                {'input': target, 'status': 'resolved',
                 'id' if '-' in target else 'prefix': target},
            ]}))
        assert command == 'show'
        return SimpleNamespace(returncode=0, stdout=json.dumps({
            'task': {'id': target, 'status': 'doing'},
        }))

    monkeypatch.setattr(mod.subprocess, 'run', run)
    assert mod.main(ARGS, policy=POLICY, now=NOW) == exit_code
    output = capsys.readouterr()
    assert f'tasks {operation}' in output.err
    assert diagnostic in output.err
    if exit_code == 0:
        assert json.loads(output.out) == dict(status='assigned', policy='test-policy',
                                             unit='demo-000001', assigned='medium',
                                             recorded=True, reason=None)
        assert 'before retrying' not in output.err
        return
    assert output.out == ''
    if operation == 'note':
        assert 'tasks show demo-000001' in output.err
        assert 'before retrying' in output.err
    else:
        assert f'run tasks {operation}' in output.err


def test_subprocess_cli_unassigned_and_compute(tmp_path):
    import os
    import subprocess
    import sys
    home = tmp_path / 'home'
    home.mkdir()
    commands = tmp_path / 'bin'
    commands.mkdir()
    fake = commands / 'tasks'
    fake.write_text(f'#!{sys.executable}\n' + '''import json, sys
if sys.argv[1] == 'resolve':
 print(json.dumps({'results':[{'input':sys.argv[2], 'id':sys.argv[2], 'status':'resolved'}]}))
elif sys.argv[1] == 'show':
 print(json.dumps({'task': {'id':sys.argv[2], 'status':'doing'}}))
else:
 raise SystemExit('unexpected write')
''')
    fake.chmod(0o755)
    env = {'PATH': str(commands) + os.pathsep + os.defpath, 'HOME': str(home),
           'XDG_CONFIG_HOME': str(home / 'config'), 'XDG_STATE_HOME': str(home / 'state'),
           'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
    script = Path(__file__).with_name('review-effort')
    for args, statuses in [(ARGS, {'inactive', 'unsupported'}),
                           (['compute', 'demo-000001'], {'assigned'})]:
        result = subprocess.run([sys.executable, str(script), *args], env=env,
                                capture_output=True, text=True, timeout=5)
        assert result.returncode == 0, result.stderr
        out = json.loads(result.stdout)
        assert out['status'] in statuses and out['recorded'] is False


@pytest.mark.parametrize('hops', [1, 2])
@pytest.mark.parametrize('use_original', [False, True])
def test_realistic_move_chain_preserves_original_arm(mod, capsys, hops, use_original):
    r = Records([note(NOTE)], task_id='other-abcdef')
    r.task['moved_from'] = 'middle-111111' if hops == 2 else 'demo-000001'
    r.others['demo-000001'] = dict(id='demo-000001', status='moved',
        moved_to='middle-111111' if hops == 2 else 'other-abcdef')
    if hops == 2:
        r.others['middle-111111'] = dict(id='middle-111111', status='moved',
            moved_from='demo-000001', moved_to='other-abcdef')
    policy = {**POLICY, 'projects': ['other']}
    args = ['demo-000001' if use_original else 'other-abcdef', *ARGS[1:]]
    code, out, _ = call(mod, capsys, r, policy=policy, args=args)
    assert code == 0 and out['unit'] == 'demo-000001' and out['assigned'] == 'medium'
    assert call(mod, capsys, r, policy=policy, args=args)[1]['assigned'] == 'medium'
    assert not r.writes


@pytest.mark.parametrize('destination', ['demo-000001', 'absent-000001', None])
def test_move_cycle_missing_or_incomplete_link_fails(mod, capsys, destination):
    r = Records([note(NOTE)], task_id='other-abcdef')
    r.others['demo-000001'] = dict(id='demo-000001', status='moved', moved_to=destination)
    code, out, _ = call(mod, capsys, r, policy={**POLICY, 'projects':['other']},
                         args=['other-abcdef', *ARGS[1:]])
    assert code == 2 and out is None and not r.writes


def test_missing_original_move_record_is_identity_error(mod, capsys):
    r = Records([note(NOTE)], task_id='other-abcdef')
    show = r.show
    def missing_original(task_id):
        if task_id == 'demo-000001':
            raise mod.MissingTask('missing predecessor')
        return show(task_id)
    r.show = missing_original
    code, out, _ = call(mod, capsys, r, policy={**POLICY, 'projects':['other']},
                         args=['other-abcdef', *ARGS[1:]])
    assert code == 2 and out is None and not r.writes
