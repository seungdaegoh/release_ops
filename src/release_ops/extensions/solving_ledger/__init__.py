"""Solving ledger: the vocabulary and rules of a problem-solving audit trail, on top of the core `AuditLedger`.

Problems are opened, hypotheses ranked, a candidate chosen, tried and measured; the ledger keeps every step in a
hash chain. This plug-in adds to the generic ledger (release_ops.ledger.audit_ledger): the event types and roles, the rules
per type (hypotheses span two rungs and include a measurement, a decision needs a comparison of the same cycle and
criteria set before the action, an outcome names its action, ...), the `gate` (when to stop after cycles without
improvement), `render` (markdown views) and the CLI `release-ops solving add|verify|show|render|gate`.

Settings: run_task.max_consecutive_no_improvement_cycles (initial limit, default 3) and run_task.max_no_improvement_cycles
(maximum, default = initial). Ledger folder: <state>/solving. A host can add reference resolvers
(`registry` attribute `solving_ref_resolvers`: callables `(ledger, rel) -> Path | None`) for refs that live outside the root. Refs missing from the tree are confirmed from Git history (same sha256) unless
setting `solving.git_archive` is false; a host can replace the archive with `registry.solving_ref_archive` (object with has(path, sha256)).
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from release_ops.ledger.audit_ledger import AuditLedger, LedgerError, is_superseded
from release_ops.ledger.audit_ledger import file_sha256  # noqa: F401  (re-exported for callers)

API_VERSION = 1

TYPES = ('problem_opened', 'contract_sent', 'contract_reply', 'hypotheses', 'experiment_planned',
         'experiment_result', 'proposal', 'comparison', 'decision', 'action', 'outcome', 'lesson',
         'escalated', 'closed')
ROLES = ('director', 'target', 'solving_evaluation', 'alt_to', 'sub_to', 'peer', 'leader')
INDEPENDENT_ROLES = ('alt_to', 'sub_to', 'peer')
RUNGS = ('R1', 'R2', 'R3', 'R4', 'R5')
CRITERIA_KEYS = ('success', 'regression', 'stop', 'restore')
PROPOSAL_FIELDS = ('methodology', 'rung', 'change_location', 'predicted_effect', 'confidence',
                   'cost', 'risk', 'verification', 'refutation')


class SolvingSchema:
    stream_key = 'problem_id'
    stream_prefix = 'P'
    open_stream_type = 'problem_opened'
    closing_type = 'closed'
    after_close_types = ('lesson',)
    types = TYPES
    roles = ROLES

    def __init__(self, ref_resolvers=()):
        self.ref_resolvers = list(ref_resolvers)

    def resolve_ref(self, ledger, rel):
        full = ledger.root / rel
        if full.exists():
            return full
        for resolve in self.ref_resolvers:
            found = resolve(ledger, rel)
            if found is not None:
                return found
        return full

    def check(self, e, prior, ledger):
        """The rules of one event given the events before it. Returns a list of problems."""
        bad = []
        by_seq = {p['seq']: p for p in prior}
        same = [p for p in prior if p['problem_id'] == e['problem_id']]
        b = e['body']
        kind = e['type']
        if kind == 'hypotheses':
            items = b.get('items')
            if not isinstance(items, list) or len(items) < 3:
                bad.append('hypotheses needs at least 3 items')
            else:
                rungs = {i.get('rung') for i in items if isinstance(i, dict)}
                if not rungs <= set(RUNGS) or len(rungs) < 2:
                    bad.append('hypotheses must span at least 2 rungs from %s' % (RUNGS,))
                if not any(isinstance(i, dict) and i.get('kind') == 'measurement' for i in items):
                    bad.append('hypotheses must include one of kind "measurement" (the measurement may be wrong)')
            if not isinstance(b.get('cycle'), int):
                bad.append('hypotheses needs an integer cycle')
        elif kind == 'proposal':
            missing = [k for k in PROPOSAL_FIELDS if not b.get(k)]
            if missing:
                bad.append('proposal is missing %s' % missing)
            if b.get('rung') not in RUNGS:
                bad.append('proposal rung must be one of %s' % (RUNGS,))
            if not isinstance(b.get('cycle'), int):
                bad.append('proposal needs an integer cycle')
            if e['role'] in INDEPENDENT_ROLES:
                saw = b.get('saw_seqs')
                if not isinstance(saw, list):
                    bad.append('an independent proposal must state saw_seqs (may be empty)')
                else:
                    others = {p['seq'] for p in same if p['type'] == 'proposal' and p['body'].get('cycle') == b.get('cycle')}
                    if others & set(saw):
                        bad.append('independent proposal saw other proposals of the same cycle')
        elif kind == 'comparison':
            cands = b.get('candidates')
            ids = {c.get('id') for c in cands if isinstance(c, dict)} if isinstance(cands, list) else set()
            if not isinstance(cands, list) or len(cands) < 3 or not {'do_nothing', 'stop'} <= ids:
                bad.append('comparison needs at least 3 candidates including ids "do_nothing" and "stop"')
            if not isinstance(b.get('cycle'), int):
                bad.append('comparison needs an integer cycle')
        elif kind == 'decision':
            crit = b.get('criteria')
            if not isinstance(crit, dict) or any(not crit.get(k) for k in CRITERIA_KEYS):
                bad.append('decision criteria must set %s before action' % (CRITERIA_KEYS,))
            for k in ('cycle', 'hypothesis', 'rung', 'methodology', 'selected', 'rejected', 'prediction'):
                if b.get(k) in (None, '', []) and not (k == 'rejected' and b.get(k) == []):
                    bad.append('decision needs %s' % k)
            if b.get('rung') not in RUNGS:
                bad.append('decision rung must be one of %s' % (RUNGS,))
            if not any(p['type'] == 'comparison' and p['body'].get('cycle') == b.get('cycle') for p in same):
                bad.append('decision needs an earlier comparison event of the same cycle')
            sig = (b.get('hypothesis'), b.get('rung'), b.get('methodology'))
            for p in same:
                if p['type'] == 'decision' and not is_superseded(p, prior) and \
                        (p['body'].get('hypothesis'), p['body'].get('rung'), p['body'].get('methodology')) == sig:
                    bad.append('a cycle must change hypothesis, rung or methodology (same as seq %d)' % p['seq'])
        elif kind == 'action':
            d = by_seq.get(b.get('decision_seq'))
            if d is None or d['type'] != 'decision' or d['problem_id'] != e['problem_id']:
                bad.append('action needs decision_seq naming an earlier decision of the same problem')
        elif kind == 'outcome':
            a = by_seq.get(b.get('action_seq'))
            if a is None or a['type'] != 'action' or a['problem_id'] != e['problem_id']:
                bad.append('outcome needs action_seq naming an earlier action of the same problem')
            for k in ('predicted', 'actual', 'gap'):
                if b.get(k) in (None, ''):
                    bad.append('outcome needs %s' % k)
        elif kind in ('contract_sent', 'contract_reply'):
            if not b.get('contract_version'):
                bad.append('%s needs contract_version' % kind)
        return bad

    def verify_stream(self, pid, same, events):
        errors, warnings = [], []
        closed = any(e['type'] == 'closed' and not is_superseded(e, events) for e in same)
        done = {e['body'].get('action_seq') for e in same if e['type'] == 'outcome'}
        for a in same:
            if a['type'] == 'action' and a['seq'] not in done and not a['body'].get('open'):
                msg = 'seq %d: action has no outcome and no open flag' % a['seq']
                (errors if closed else warnings).append(msg)
        return errors, warnings


class GitArchive:
    """Ref archive on Git history (D19): a ref missing from the tree is accepted when some commit holds a blob of that path
    with exactly the recorded sha256. Without git (or outside a repository) nothing is confirmed."""

    def __init__(self, root):
        self.root = Path(root)
        self._seen = {}

    def _git(self, *argv):
        try:
            done = subprocess.run(['git', '-C', str(self.root), *argv], capture_output=True)
        except OSError:
            return b''
        return done.stdout if done.returncode == 0 else b''

    def has(self, path, sha):
        if (path, sha) not in self._seen:
            commits = self._git('log', '--all', '--format=%H', '--', path).decode().split()
            # ':./' keeps the path relative to the root, also when the root is below the repository top.
            self._seen[path, sha] = any(
                self._git('cat-file', '-t', '%s:./%s' % (c, path)).strip() == b'blob'
                and hashlib.sha256(self._git('cat-file', 'blob', '%s:./%s' % (c, path))).hexdigest() == sha for c in commits)
        return self._seen[path, sha]


class SolvingLedger(AuditLedger):
    """AuditLedger with the solving vocabulary; `gate` and `render` live here."""

    def __init__(self, directory, root, ref_resolvers=(), clock=None):
        super().__init__(directory, root, SolvingSchema(ref_resolvers), clock)

    def next_problem_id(self):
        return self.next_stream_id('P')

    # ---- continue or stop (initial and maximum no-improvement limits)
    def gate(self, problem_id, initial=3, maximum=5):
        """Returns (continue?, reason). `improved` is a boolean in an outcome body. The streak is the number of
        latest outcomes with improved == False since the last improved == True (outcomes without the flag, such as
        measurement-only cycles, are skipped). Below `initial` the problem continues. From `initial` up to
        `maximum` it continues only when a lesson written after the streak carries `differentiation` and the
        decisions behind the streak used pairwise different methodologies spanning at least two rungs."""
        events = self.events()
        same = [e for e in events if e['problem_id'] == problem_id and not is_superseded(e, events)]
        by_seq = {e['seq']: e for e in same}
        streak = []
        for o in [e for e in same if e['type'] == 'outcome' and isinstance(e['body'].get('improved'), bool)]:
            if o['body']['improved']:
                streak = []
            else:
                streak.append(o)
        n = len(streak)
        maximum = max(maximum, initial)
        if n < initial:
            return True, 'no-improvement streak %d is below the initial limit %d' % (n, initial)
        if n >= maximum:
            return False, 'no-improvement streak %d reached the maximum %d: ask the leader' % (n, maximum)
        decisions = []
        for o in streak:
            a = by_seq.get(o['body'].get('action_seq'))
            d = by_seq.get(a['body'].get('decision_seq')) if a else None
            if d:
                decisions.append(d['body'])
        methods = [d.get('methodology') for d in decisions]
        rungs = {d.get('rung') for d in decisions}
        if len(decisions) < n or len(set(methods)) < len(methods) or len(rungs) < 2:
            return False, ('streak %d reached the initial limit %d and the last %d methods are not pairwise different '
                           'on at least two rungs: ask the leader' % (n, initial, n))
        note = [e for e in same if e['type'] == 'lesson' and e['body'].get('differentiation') and e['seq'] > streak[-1]['seq']]
        if not note:
            return False, ('streak %d reached the initial limit %d: write a lesson with a "differentiation" text that '
                           'says why the methods differed enough, then run gate again' % (n, initial))
        return True, 'streak %d is past the initial limit %d; extended to at most %d (differentiation recorded at seq %d)' % (
            n, initial, maximum, note[-1]['seq'])

    # ---- views
    def render(self):
        events = self.events()
        self.dir.mkdir(parents=True, exist_ok=True)
        rows, ids = [], sorted({e['problem_id'] for e in events})
        for pid in ids:
            same = [e for e in events if e['problem_id'] == pid]
            opened = next(e for e in same if e['type'] == 'problem_opened')
            closed = [e for e in same if e['type'] == 'closed' and not is_superseded(e, events)]
            cycles = len([e for e in same if e['type'] == 'decision' and not is_superseded(e, events)])
            status = 'closed' if closed else 'open'
            rows.append('| [%s](%s.md) | %s | %s | %d | %s |' % (pid, pid, status, opened['body'].get('summary', ''), cycles, opened['at']))
            lines = ['# %s' % pid, '', 'Generated from `ledger.jsonl`; do not edit.', '',
                     '| seq | at | basis | role | type | summary |', '|---|---|---|---|---|---|']
            for e in same:
                lines.append('| %d | %s | %s | %s | %s | %s |' % (e['seq'], e['at'], e['basis'], e['to_id'], e['type'],
                                                               _summary(e)))
            (self.dir / (pid + '.md')).write_text('\n'.join(lines) + '\n', encoding='utf-8')
        index = ['# Solving ledger index', '', 'Generated; the source is `ledger.jsonl`.', '',
                 '| problem | status | summary | decisions | opened |', '|---|---|---|---|---|'] + rows
        (self.dir / 'INDEX.md').write_text('\n'.join(index) + '\n', encoding='utf-8')
        return ids


def _summary(e):
    b = e['body']
    for k in ('summary', 'selected', 'methodology', 'reason', 'lesson', 'request'):
        if b.get(k):
            return str(b[k]).replace('|', '/')[:100]
    return ''




def _ledger(ctx, registry):
    ledger = SolvingLedger(ctx.state_dir / 'solving', ctx.root, getattr(registry, 'solving_ref_resolvers', ()),
                           clock=lambda: ctx.now.isoformat(timespec='seconds'))
    ledger.archive = getattr(registry, 'solving_ref_archive', None)
    if ledger.archive is None and (ctx.config.get('solving') or {}).get('git_archive', True):
        ledger.archive = GitArchive(ctx.root)
    return ledger


def _limits(ctx, config_file=None):
    rt = (json.loads(Path(config_file).read_text(encoding='utf-8')) if config_file else ctx.config.data).get('run_task') or {}
    initial = int(rt.get('max_consecutive_no_improvement_cycles') or 3)
    return initial, int(rt.get('max_no_improvement_cycles') or initial)


def run_command(ctx, registry, args):
    ledger = _ledger(ctx, registry)
    try:
        if args.solving_cmd == 'add':
            body = json.loads(Path(args.body_file).read_text(encoding='utf-8')) if args.body_file else json.loads(args.body)
            refs = []
            for r in args.ref:
                path, _, use = r.partition(':')
                refs.append({'path': path, 'use': use or 'evidence'})
            e = ledger.append(args.type, args.role, args.actor, body, args.problem, args.parent, args.to_id, refs,
                              args.basis, args.model, args.supersedes, args.at)
            print('seq %d %s %s' % (e['seq'], e['problem_id'], e['type']))
        elif args.solving_cmd == 'verify':
            errors, warnings = ledger.verify(args.strict)
            for w in warnings:
                print('warning:', w)
            for x in errors:
                print('error:', x)
            if ledger.confirmed_from_archive:
                print('note: %d missing refs confirmed from Git history (same sha256)' % len(ledger.confirmed_from_archive))
            print('verify %s (%d events, %d errors, %d warnings)' % ('FAILED' if errors else 'OK', len(ledger.events()), len(errors), len(warnings)))
            return 1 if errors else 0
        elif args.solving_cmd == 'show':
            for e in ledger.events():
                if e['problem_id'] == args.problem:
                    print(json.dumps(e, ensure_ascii=False, indent=2, sort_keys=True))
        elif args.solving_cmd == 'gate':
            initial, maximum = _limits(ctx, args.config)
            ok, why = ledger.gate(args.problem, initial, maximum)
            print('%s: %s' % ('CONTINUE' if ok else 'STOP', why))
            return 0 if ok else 1
        elif args.solving_cmd == 'render':
            print('rendered', ', '.join(ledger.render()) or '(no problems)')
    except (LedgerError, ValueError) as x:
        print('error:', x, file=sys.stderr)
        return 2
    return 0


class SolvingCommand:
    name = 'solving'

    def add_cli(self, top):
        p = top.add_parser('solving', help='hash-chained solving audit ledger')
        p.set_defaults(func=run_command)
        sub = p.add_subparsers(dest='solving_cmd', required=True)
        a = sub.add_parser('add')
        a.add_argument('--type', required=True)
        a.add_argument('--role', required=True)
        a.add_argument('--actor', required=True)
        a.add_argument('--problem')
        a.add_argument('--parent')
        a.add_argument('--to-id')
        a.add_argument('--body', default='{}')
        a.add_argument('--body-file')
        a.add_argument('--ref', action='append', default=[], help='path[:use] (use: evidence|basis|context)')
        a.add_argument('--basis', default='recorded')
        a.add_argument('--model')
        a.add_argument('--supersedes', type=int)
        a.add_argument('--at')
        v = sub.add_parser('verify')
        v.add_argument('--strict', action='store_true', help='treat changed refs as errors')
        s = sub.add_parser('show')
        s.add_argument('problem')
        sub.add_parser('render')
        g = sub.add_parser('gate', help='continue or stop a problem: initial and maximum no-improvement limits')
        g.add_argument('problem')
        g.add_argument('--config', help='JSON file with a run_task block (default: the settings)')


def register(registry):
    registry.add_command(SolvingCommand())
