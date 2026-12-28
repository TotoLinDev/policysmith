"""Small in-process cost guard for public, live-LLM demo runs.

This is intentionally not an authentication layer. It prevents the public
demo from spending unbounded model credits while still allowing a judge to try
the flow several times.
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque


class RateLimitExceeded(RuntimeError):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many hardening runs. Please retry shortly.")
        self.retry_after_seconds = retry_after_seconds


class RunRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._per_ip: dict[str, deque[float]] = defaultdict(deque)
        self._global: deque[float] = deque()

    def check_and_record(self, client_ip: str, now: float | None = None) -> None:
        if not os.getenv("RENDER") and os.getenv("APP_ENV", "development") != "production":
            # Local demonstrations are not shared and may be replayed freely.
            return
        now = time.time() if now is None else now
        per_ip_limit = int(os.getenv("MAX_RUNS_PER_10MIN_PER_IP", "8"))
        global_limit = int(os.getenv("MAX_RUNS_PER_HOUR", "30"))
        per_ip_window = 10 * 60
        global_window = 60 * 60
        with self._lock:
            ip_events = self._per_ip[client_ip]
            self._prune(ip_events, now, per_ip_window)
            self._prune(self._global, now, global_window)
            if len(ip_events) >= per_ip_limit:
                retry = max(1, int(ip_events[0] + per_ip_window - now))
                raise RateLimitExceeded(retry)
            if len(self._global) >= global_limit:
                retry = max(1, int(self._global[0] + global_window - now))
                raise RateLimitExceeded(retry)
            ip_events.append(now)
            self._global.append(now)

    @staticmethod
    def _prune(events: deque[float], now: float, window: int) -> None:
        cutoff = now - window
        while events and events[0] <= cutoff:
            events.popleft()


run_limiter = RunRateLimiter()

