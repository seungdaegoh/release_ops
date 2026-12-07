"""Append-only, hash-chained audit ledger (standard library only).

Domain-free: the ledger never names a domain. A *schema* supplies the vocabulary and the domain rules; domain facts are
referenced by path and content hash only. Events live in <directory>/ledger.jsonl, one JSON object per line:

  seq, at, <stream_key>, parent_id, to_id, role, actor, type, body, refs, basis, model, supersedes, prev_hash, hash

`prev_hash`/`hash` chain the events (sha256 over the canonical JSON), so any later edit shows up in `verify`.
Generic rules (all schemas): known type and role, basis `recorded`|`reconstructed`, an actor, a timezone-aware time,
recorded events never go back in time, body is an object, `supersedes` names an earlier event of the same stream, every ref
has a path and a use (evidence|basis|context), reserved paths are never a basis, a basis ref must exist.

A schema is any object with:
  stream_key   name of the stream field, for example "problem_id"          types, roles   allowed vocabularies
  check(event, prior, ledger) -> [problem]     the domain rules of one event given the events before it
  verify_stream(stream_id, events, all_events) -> (errors, warnings)   optional extra checks per stream
  resolve_ref(ledger, rel) -> Path             optional: where a recorded ref path lives
  open_stream_types                            event type that opens a stream (None: no such rule)
  closing_type / after_close_types             optional: a closed stream only accepts the listed types
The reserved paths come from <directory>/policy.json: {"reserved_globs": [...]} (relative to the root).
"""
import fnmatch
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from release_ops.core.lock import lock_exclusive, unlock

GENESIS = "0" * 64
BASES = ("recorded", "reconstructed")
USES = ("evidence", "basis", "context")


class LedgerError(Exception):
    pass


def canonical(event):
    body = {k: v for k, v in event.items() if k != "hash"}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(event):
    return hashlib.sha256(canonical(event).encode("utf-8")).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_time(value):
    try:
        t = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise LedgerError("at must be an ISO 8601 time with a timezone: %r" % (value,))
    if t.tzinfo is None:
        raise LedgerError("at must include a timezone: %r" % (value,))
    return t


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def is_superseded(event, events):
    return any(x.get("supersedes") == event["seq"] for x in events)


class AuditLedger:
    def __init__(self, directory, root, schema, clock=None):
        self.dir = Path(directory)
        self.root = Path(root)
        self.schema = schema
        self.key = schema.stream_key
        self.path = self.dir / "ledger.jsonl"
        self.clock = clock or now_iso
        # Optional ref archive (D19): an object with has(path, sha256) -> bool. A ref that is missing from the tree passes when
        # the archive holds exactly the recorded content (for example Git history). The core knows no archive kind.
        self.archive = None
        self.confirmed_from_archive = set()

    def archived(self, ref):
        path, sha = ref.get("path"), ref.get("sha256")
        return bool(self.archive and path and sha and self.archive.has(path, sha))

    # ---- reading
    def ref_path(self, rel):
        resolve = getattr(self.schema, "resolve_ref", None)
        return resolve(self, rel) if resolve else self.root / rel

    def events(self):
        if not self.path.exists():
            return []
        out = []
        for n, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                raise LedgerError("line %d is not valid JSON" % n)
        return out

    def policy(self):
        p = self.dir / "policy.json"
        if not p.exists():
            return {"reserved_globs": []}
        data = json.loads(p.read_text(encoding="utf-8"))
        return {"reserved_globs": list(data.get("reserved_globs", []))}

    def next_stream_id(self, prefix):
        nums = [int(m.group(1)) for e in self.events() for m in [re.fullmatch(re.escape(prefix) + r"-(\d+)", e[self.key])] if m]
        return "%s-%03d" % (prefix, max(nums) + 1 if nums else 1)

    # ---- appending
    def append(self, type, role, actor, body=None, stream_id=None, parent_id=None, to_id=None, refs=None,
               basis="recorded", model=None, supersedes=None, at=None):
        self.dir.mkdir(parents=True, exist_ok=True)
        lock = open(self.dir / "ledger.lock", "a")
        try:
            lock_exclusive(lock)
            events = self.events()
            if not stream_id and type == getattr(self.schema, "open_stream_type", None):
                stream_id = self.next_stream_id(self.schema.stream_prefix)
            if not stream_id:
                raise LedgerError("%s is required" % self.key)
            event = {"seq": len(events) + 1, "at": at or self.clock(), self.key: stream_id, "parent_id": parent_id, "to_id": to_id or role,
                     "role": role, "actor": actor, "type": type, "body": body or {}, "refs": self._normalize_refs(refs or []),
                     "basis": basis, "model": model, "supersedes": supersedes}
            problems = self.check_event(event, events)
            if problems:
                raise LedgerError("; ".join(problems))
            event["prev_hash"] = events[-1]["hash"] if events else GENESIS
            event["hash"] = digest(event)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return event
        finally:
            unlock(lock)
            lock.close()

    def _normalize_refs(self, refs):
        out = []
        for r in refs:
            r = dict(r) if isinstance(r, dict) else {"path": str(r)}
            r.setdefault("use", "evidence")
            if not r.get("sha256"):
                full = self.ref_path(r["path"])
                r["sha256"] = file_sha256(full) if full.is_file() else None
            out.append(r)
        return out

    # ---- rules
    def _reserved(self, path):
        return any(fnmatch.fnmatch(path, g) for g in self.policy()["reserved_globs"])

    def check_event(self, e, prior):
        """Rules for one event given the events before it: the generic ones, then the schema's. Returns the problems."""
        s = self.schema
        bad = []
        if e["type"] not in s.types:
            bad.append("unknown type %r" % e["type"])
        if e["role"] not in s.roles:
            bad.append("unknown role %r" % e["role"])
        if e["basis"] not in BASES:
            bad.append("basis must be recorded or reconstructed")
        if not e["actor"]:
            bad.append("actor is required")
        try:
            t = parse_time(e["at"])
            if e["basis"] == "recorded":
                last = [parse_time(p["at"]) for p in prior if p["basis"] == "recorded"]
                if last and t < max(last):
                    bad.append("recorded events must not go back in time")
        except LedgerError as x:
            bad.append(str(x))
        if not isinstance(e["body"], dict):
            bad.append("body must be an object")
            return bad
        by_seq = {p["seq"]: p for p in prior}
        same = [p for p in prior if p[self.key] == e[self.key]]
        opener = getattr(s, "open_stream_type", None)
        if opener and e["type"] != opener and not any(p["type"] == opener for p in same):
            bad.append("%s %s has no %s event" % (self.key.replace("_id", ""), e[self.key], opener))
        closing = getattr(s, "closing_type", None)
        if closing and any(p["type"] == closing and not is_superseded(p, prior) for p in same) and e["type"] not in getattr(s, "after_close_types", ()):
            bad.append("%s %s is closed; only %s may follow" % (self.key.replace("_id", ""), e[self.key], "/".join(getattr(s, "after_close_types", ()))))
        if e.get("supersedes") is not None:
            tgt = by_seq.get(e["supersedes"])
            if tgt is None or tgt[self.key] != e[self.key]:
                bad.append("supersedes must name an earlier event of the same %s" % self.key.replace("_id", ""))
        for r in e["refs"]:
            if not r.get("path"):
                bad.append("every ref needs a path")
                continue
            if r.get("use") not in USES:
                bad.append("ref use must be one of %s" % (USES,))
            if r.get("use") == "basis" and (r.get("reserved") or self._reserved(r["path"])):
                bad.append("reserved evaluation data cannot be a basis: %s" % r["path"])
            if r.get("use") == "basis" and not self.ref_path(r["path"]).exists() and not self.archived(r):
                bad.append("basis ref does not exist: %s" % r["path"])
        bad.extend(s.check(e, prior, self))
        return bad

    # ---- verification
    EVENT_KEYS = ("seq", "at", "parent_id", "to_id", "role", "actor", "type", "body", "refs", "basis", "model", "supersedes", "prev_hash", "hash")

    def verify(self, strict=False):
        errors, warnings = [], []
        self.confirmed_from_archive = set()
        events = self.events()
        prev = GENESIS
        for i, e in enumerate(events):
            if e.get("seq") != i + 1:
                errors.append("seq %s: expected %d" % (e.get("seq"), i + 1))
            if e.get("prev_hash") != prev:
                errors.append("seq %s: prev_hash does not match the chain" % e.get("seq"))
            if digest(e) != e.get("hash"):
                errors.append("seq %s: hash does not match the content" % e.get("seq"))
            prev = e.get("hash")
            for k in self.EVENT_KEYS + (self.key,):
                if k not in e:
                    errors.append("seq %s: missing field %s" % (e.get("seq"), k))
            try:
                for p in self.check_event({k: v for k, v in e.items() if k not in ("prev_hash", "hash")}, events[:i]):
                    errors.append("seq %s: %s" % (e.get("seq"), p))
            except KeyError as x:
                errors.append("seq %s: missing field %s" % (e.get("seq"), x))
            for r in e.get("refs", []):
                full = self.ref_path(r.get("path", ""))
                if not full.exists():
                    if self.archived(r):
                        self.confirmed_from_archive.add((r["path"], r["sha256"]))
                        continue
                    errors.append("seq %s: ref %s does not resolve" % (e["seq"], r.get("path")))
                elif full.is_file() and r.get("sha256") and file_sha256(full) != r["sha256"]:
                    (errors if strict else warnings).append("seq %s: ref %s changed since it was recorded" % (e["seq"], r["path"]))
        extra = getattr(self.schema, "verify_stream", None)
        if extra:
            for sid in sorted({e[self.key] for e in events}):
                er, wa = extra(sid, [e for e in events if e[self.key] == sid], events)
                errors += er
                warnings += wa
        return errors, warnings
