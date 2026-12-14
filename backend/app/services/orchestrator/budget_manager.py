from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings


@dataclass
class BudgetPool:
    total: int
    reserved_followup: int
    spent: int = 0
    followup_spent: int = 0

    @property
    def initial_allowance(self) -> int:
        return max(0, self.total - self.reserved_followup)

    @property
    def initial_remaining(self) -> int:
        return max(0, self.initial_allowance - self.spent)

    @property
    def followup_remaining(self) -> int:
        return max(0, self.reserved_followup - self.followup_spent)

    @property
    def total_remaining(self) -> int:
        return max(0, self.total - (self.spent + self.followup_spent))


class SharedResearchBudget:
    """
    Thread-safe shared per-job research budget allocated across all agents,
    reserving bounded follow-up capacity and preventing duplicate/failed-request loops.
    """

    def __init__(
        self,
        *,
        depth: str = "standard",
        search_total: int | None = None,
        pages_total: int | None = None,
        llm_total: int | None = None,
    ) -> None:
        settings = get_settings()
        self.depth = depth if depth in ("quick", "standard", "deep") else "standard"
        self._lock = threading.Lock()

        if self.depth == "quick":
            s_cap = min(4, settings.max_search_calls_per_job)
            p_cap = min(4, settings.max_pages_per_job)
            l_cap = min(4, settings.max_llm_calls_per_job)
            s_res, p_res, l_res = 1, 1, 1
        elif self.depth == "deep":
            s_cap = settings.max_search_calls_per_job
            p_cap = settings.max_pages_per_job
            l_cap = settings.max_llm_calls_per_job
            s_res, p_res, l_res = min(2, s_cap), min(3, p_cap), min(3, l_cap)
        else:
            s_cap = min(6, settings.max_search_calls_per_job)
            p_cap = min(8, settings.max_pages_per_job)
            l_cap = min(8, settings.max_llm_calls_per_job)
            s_res, p_res, l_res = min(2, s_cap), min(2, p_cap), min(2, l_cap)

        self.pools: dict[str, BudgetPool] = {
            "search": BudgetPool(total=search_total if search_total is not None else s_cap, reserved_followup=s_res),
            "pages": BudgetPool(total=pages_total if pages_total is not None else p_cap, reserved_followup=p_res),
            "llm": BudgetPool(total=llm_total if llm_total is not None else l_cap, reserved_followup=l_res),
        }
        self.executed_queries: set[str] = set()
        self.failed_requests: set[str] = set()
        self.completed_tasks: list[str] = []

    @staticmethod
    def normalize_key(raw: str) -> str:
        return " ".join((raw or "").strip().lower().split())

    def is_duplicate_or_failed(self, key: str) -> bool:
        nk = self.normalize_key(key)
        with self._lock:
            return nk in self.executed_queries or nk in self.failed_requests

    def record_query(self, query: str) -> bool:
        """Record query if unseen; returns False if duplicate or previously failed."""
        nk = self.normalize_key(query)
        with self._lock:
            if not nk or nk in self.executed_queries or nk in self.failed_requests:
                return False
            self.executed_queries.add(nk)
            return True

    def record_failure(self, request_key: str) -> None:
        nk = self.normalize_key(request_key)
        if not nk:
            return
        with self._lock:
            self.failed_requests.add(nk)

    def can_spend(self, resource: str, units: int = 1, *, followup: bool = False) -> bool:
        with self._lock:
            pool = self.pools.get(resource)
            if pool is None:
                return False
            if followup:
                return pool.followup_remaining >= units and pool.total_remaining >= units
            return pool.initial_remaining >= units

    def spend(self, resource: str, units: int = 1, *, followup: bool = False) -> bool:
        with self._lock:
            pool = self.pools.get(resource)
            if pool is None or units <= 0:
                return False
            if followup:
                if pool.followup_remaining < units or pool.total_remaining < units:
                    return False
                pool.followup_spent += units
                return True
            if pool.initial_remaining < units:
                return False
            pool.spent += units
            return True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "depth": self.depth,
                "pools": {
                    name: {
                        "total": pool.total,
                        "initial_allowance": pool.initial_allowance,
                        "reserved_followup": pool.reserved_followup,
                        "spent": pool.spent,
                        "followup_spent": pool.followup_spent,
                        "initial_remaining": pool.initial_remaining,
                        "followup_remaining": pool.followup_remaining,
                        "total_remaining": pool.total_remaining,
                    }
                    for name, pool in self.pools.items()
                },
                "executed_queries": sorted(self.executed_queries),
                "failed_requests": sorted(self.failed_requests),
            }
