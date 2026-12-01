"""TTL-backed in-memory SyncPlan store for optimistic locking between plan and apply."""

from __future__ import annotations

import time
from dataclasses import dataclass

from sheets_reconciler.domain.exceptions import PlanNotFoundError
from sheets_reconciler.domain.models import SyncPlan


@dataclass(frozen=True, slots=True)
class StoredPlan:
    """Snapshot of a planned SyncPlan paired with its remote state hash."""

    plan: SyncPlan
    remote_state_hash: str
    created_at: float


class InMemoryPlanStore:
    """In-memory plan registry with configurable TTL expiration."""

    def __init__(self, ttl_seconds: float = 900.0) -> None:
        self._ttl = ttl_seconds
        self._store: dict[str, StoredPlan] = {}

    def put(self, plan: SyncPlan, remote_state_hash: str) -> None:
        """Store a SyncPlan and its remote state hash."""
        self._purge_expired()
        self._store[plan.plan_id] = StoredPlan(
            plan=plan,
            remote_state_hash=remote_state_hash,
            created_at=time.monotonic(),
        )

    def get(self, plan_id: str) -> StoredPlan:
        """Retrieve a non-expired StoredPlan or raise PlanNotFoundError."""
        self._purge_expired()
        entry = self._store.get(plan_id)
        if entry is None:
            raise PlanNotFoundError(
                f"SyncPlan '{plan_id}' was not found or has expired (TTL={self._ttl}s)."
            )
        return entry

    def pop(self, plan_id: str) -> StoredPlan:
        """Retrieve and remove a StoredPlan once applied."""
        entry = self.get(plan_id)
        self._store.pop(plan_id, None)
        return entry

    def _purge_expired(self) -> None:
        now = time.monotonic()
        expired = [pid for pid, item in self._store.items() if now - item.created_at > self._ttl]
        for pid in expired:
            self._store.pop(pid, None)
