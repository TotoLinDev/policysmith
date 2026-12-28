from __future__ import annotations

import pytest

from app.rate_limit import RateLimitExceeded, RunRateLimiter


def test_per_ip_and_global_limits(monkeypatch):
    monkeypatch.setenv("RENDER", "1")
    monkeypatch.setenv("MAX_RUNS_PER_10MIN_PER_IP", "2")
    monkeypatch.setenv("MAX_RUNS_PER_HOUR", "3")
    limiter = RunRateLimiter()
    limiter.check_and_record("203.0.113.10", now=1000)
    limiter.check_and_record("203.0.113.10", now=1001)
    with pytest.raises(RateLimitExceeded) as per_ip:
        limiter.check_and_record("203.0.113.10", now=1002)
    assert per_ip.value.retry_after_seconds == 598
    limiter.check_and_record("203.0.113.11", now=1003)
    with pytest.raises(RateLimitExceeded) as global_limit:
        limiter.check_and_record("203.0.113.12", now=1004)
    assert global_limit.value.retry_after_seconds == 3596

