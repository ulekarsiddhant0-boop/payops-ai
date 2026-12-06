"""Bounded, ephemeral SQLite workspaces for anonymous hosted reviewers."""

from dataclasses import dataclass, field
from math import ceil
from secrets import token_hex, token_urlsafe
from threading import Lock
from time import monotonic
from typing import Literal

from .approvals import Approvals
from .auth import Session
from .db import Database
from .finance import Finance
from .investigation import Investigations
from .workflow_store import WorkflowError


DEMO_SECONDS = 30 * 60
DEMO_CAPACITY = 48
DEMO_OPERATIONS = {"reconciliations": 25, "investigations": 12}
DemoRole = Literal["analyst", "approver"]


@dataclass(frozen=True)
class Workspace:
    db: Database
    finance: Finance
    investigations: Investigations
    approvals: Approvals

    @classmethod
    def create(cls, db, ledger, provider):
        finance = Finance(db, ledger)
        return cls(db, finance, Investigations(db, finance, provider), Approvals(db, finance))


@dataclass(eq=False)
class DemoVisitor:
    workspace: Workspace
    deadline: float
    public_id: str = field(default_factory=lambda: token_hex(12))
    role: DemoRole = "analyst"
    active: int = 0
    retired: bool = False
    operations: dict[str, int] = field(default_factory=dict)

    def identity(self, role: DemoRole) -> Session:
        return Session(role, "meridian", f"reviewer-{role}-{self.public_id[:8]}")


@dataclass(frozen=True)
class ActiveSession(Session):
    workspace: Workspace
    visitor: DemoVisitor | None = None


class DemoSessions:
    def __init__(self, template: Database, ledger, provider):
        self.template = template
        self.ledger = ledger
        self.provider = provider
        self.lock = Lock()
        self.sessions: dict[str, DemoVisitor] = {}
        self.retired: set[DemoVisitor] = set()

    def _retire(self, token: str) -> None:
        visitor = self.sessions.pop(token)
        visitor.retired = True
        if visitor.active:
            self.retired.add(visitor)
        else:
            visitor.workspace.db.close()

    def prune(self) -> None:
        with self.lock:
            self._prune()

    def _prune(self) -> None:
        now = monotonic()
        for token in [token for token, visitor in self.sessions.items() if visitor.deadline <= now]:
            self._retire(token)

    def close(self) -> None:
        with self.lock:
            for token in list(self.sessions):
                self._retire(token)

    def _create(self, replacing: str | None = None) -> tuple[DemoVisitor, str]:
        old = self.sessions.get(replacing) if replacing else None
        capacity = len(self.sessions) + len(self.retired)
        if capacity >= DEMO_CAPACITY and (old is None or old.active):
            raise WorkflowError("demo_capacity", "The public demo is busy. Try again shortly.", 503)
        workspace = Workspace.create(self.template.clone_in_memory(), self.ledger, self.provider)
        visitor = DemoVisitor(workspace, monotonic() + DEMO_SECONDS)
        token = token_urlsafe(32)
        if old is not None:
            self._retire(replacing)
        self.sessions[token] = visitor
        return visitor, token

    def login(self, token: str, role: DemoRole) -> tuple[DemoVisitor, str | None]:
        with self.lock:
            self._prune()
            visitor = self.sessions.get(token)
            if visitor is None:
                if role != "analyst":
                    raise WorkflowError("session_required", "Start an analyst demo session.", 401)
                return self._create()
            visitor.role = role
            return visitor, None

    def reset(self, token: str) -> tuple[DemoVisitor, str]:
        with self.lock:
            self._prune()
            if token not in self.sessions:
                raise WorkflowError("session_required", "Start a demo session.", 401)
            return self._create(replacing=token)

    def acquire(self, token: str) -> ActiveSession | None:
        with self.lock:
            self._prune()
            visitor = self.sessions.get(token)
            if visitor is None:
                return None
            visitor.active += 1
            identity = visitor.identity(visitor.role)
            return ActiveSession(identity.role, identity.merchant, identity.actor, visitor.workspace, visitor)

    def retain(self, visitor: DemoVisitor) -> None:
        with self.lock:
            visitor.active += 1

    def release(self, visitor: DemoVisitor) -> None:
        with self.lock:
            visitor.active -= 1
            if visitor.active == 0 and visitor.retired:
                self.retired.remove(visitor)
                visitor.workspace.db.close()

    def charge(self, visitor: DemoVisitor, operation: str) -> None:
        with self.lock:
            count = visitor.operations.get(operation, 0)
            if count >= DEMO_OPERATIONS[operation]:
                raise WorkflowError("demo_operation_limit", "Restart the demo to continue this operation.", 429)
            visitor.operations[operation] = count + 1

    @staticmethod
    def cookie_seconds(visitor: DemoVisitor) -> int:
        return max(1, ceil(visitor.deadline - monotonic()))
