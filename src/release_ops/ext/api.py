"""Extension API: what a plug-in may implement. A plug-in module exposes `register(registry)` and may declare API_VERSION.

Provisional until the first vertical slice has been verified (PLAN P1 review point); only `api_version` 1 exists.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Protocol, Tuple

API_VERSION = 1

KINDS = ("attended", "autonomous")
TRIGGERS = ("manual", "scheduled", "auto")


@dataclass(frozen=True)
class Step:
    """One named step of a cycle. `kind` decides what it costs: `attended` = a person is present (their time is counted from
    start to stop, with limit warnings); `autonomous` = the AI works alone (only the call is counted, work is never cut off
    by the person-time limit; AI usage is checked by the budget gate). `trigger`: how an autonomous step is started."""
    name: str
    kind: str
    trigger: str = "manual"

    def __post_init__(self):
        if not self.name:
            raise ValueError("a step needs a name")
        if self.kind not in KINDS:
            raise ValueError("step kind must be one of %s, got %r" % (KINDS, self.kind))
        if self.trigger not in TRIGGERS:
            raise ValueError("step trigger must be one of %s, got %r" % (TRIGGERS, self.trigger))


@dataclass(frozen=True)
class Cycle:
    """A use case: attended and autonomous steps that repeat (attended -> autonomous -> attended ...). The plug-in names the
    steps freely (think/run, talk/work, question/execute_action_item ...). `handoff` names what passes between steps."""
    id: str
    steps: tuple
    handoff: str = ""
    builtin: bool = False      # True only for the cycle Core declares itself (`core`); it cannot be turned off

    def __post_init__(self):
        object.__setattr__(self, "steps", tuple(self.steps))
        if not self.id or not self.steps:
            raise ValueError("a cycle needs an id and at least one step")
        names = [st.name for st in self.steps]
        if len(set(names)) != len(names):
            raise ValueError("cycle %s repeats a step name" % self.id)


@dataclass
class CollectResult:
    """What a UsageSource returns. A failure is NOT zero usage: `ok=False` says the numbers may be incomplete."""
    events: List[dict] = field(default_factory=list)     # usage events (see release_ops.ledger.events)
    ok: bool = True
    last_success: Optional[datetime] = None
    covered: Optional[Tuple[datetime, datetime]] = None  # time range the source looked at
    error: Optional[str] = None


class UsageSource(Protocol):
    name: str

    def collect(self, ctx, since: datetime, until: datetime) -> CollectResult: ...


class SampleSource(Protocol):
    """Optional on a UsageSource: the token amounts of recent calls of one kind (`module`), used by the gate to estimate what a
    new call will cost. Core passes `module` through unchanged (a source may give `all` a meaning). Having this method is what
    tells the gate that call history exists on this machine."""

    def samples(self, ctx, module: str) -> List[int]: ...


class SpanSource(Protocol):
    name: str

    def spans(self, ctx, low: datetime, high: datetime) -> list: ...       # [(start, end, kind)]


class ActivationCheck(Protocol):
    name: str

    def is_active(self, ctx) -> Tuple[bool, str]: ...


class WatchedFile(Protocol):
    name: str

    def paths(self, ctx) -> list: ...


class StatusSection(Protocol):
    name: str

    def render(self, ctx) -> List[str]: ...


class LifecycleHook(Protocol):
    def __call__(self, event: str, ctx, payload: dict) -> None: ...      # events: ledger.synced, work.finished, ...


class Command(Protocol):
    name: str

    def add_cli(self, subparsers) -> None: ...
