from __future__ import annotations

import json
import threading
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings


class JobEventBus:
    """Broadcasts live research job progress to Redis Pub/Sub and in-process subscribers for SSE."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def publish(self, job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        event = {
            "job_id": job_id,
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        with self._lock:
            buf = self._history[job_id]
            buf.append(event)
            if len(buf) > 100:
                del buf[: len(buf) - 100]

        settings = get_settings()
        try:
            import redis

            r = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.3, socket_timeout=0.3)
            r.publish(f"job:{job_id}:events", json.dumps(event))
        except Exception:
            pass

    def get_history(self, job_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history.get(job_id, []))


job_event_bus = JobEventBus()
