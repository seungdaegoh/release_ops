"""Extension API: what a plug-in may implement. A plug-in module exposes `register(registry)` and may declare API_VERSION.

Provisional until the first vertical slice has been verified (PLAN P1 review point); only `api_version` 1 exists.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Protocol, Tuple

API_VERSION = 1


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
