import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List


DEFAULT_LIMITS: Dict[str, Dict[str, Any]] = {
    "binance": {"min_interval_seconds": 1, "backoff_seconds": 90},
    "coinbase": {"min_interval_seconds": 1, "backoff_seconds": 90},
    "stooq": {"min_interval_seconds": 3, "backoff_seconds": 180},
    "yahoo": {"min_interval_seconds": 3, "backoff_seconds": 300},
    "tiingo": {"min_interval_seconds": 3, "daily_cap": 400, "backoff_seconds": 900},
    "polygon": {"min_interval_seconds": 15, "daily_cap": 250, "backoff_seconds": 1800},
    "treasury": {"min_interval_seconds": 3, "backoff_seconds": 300},
    "fred": {"min_interval_seconds": 1, "backoff_seconds": 120},
    "twelvedata": {"min_interval_seconds": 10, "daily_cap": 700, "backoff_seconds": 900},
    "finnhub": {"min_interval_seconds": 2, "daily_cap": 900, "backoff_seconds": 600},
    "eodhd": {"min_interval_seconds": 10, "daily_cap": 300, "backoff_seconds": 900},
    "fmp": {"min_interval_seconds": 10, "daily_cap": 200, "backoff_seconds": 900},
    "marketstack": {"min_interval_seconds": 30, "daily_cap": 50, "backoff_seconds": 1800},
}


RATE_LIMIT_WORDS = (
    "429",
    "too many requests",
    "rate limit",
    "daily rate",
    "daily limit",
    "limit is",
    "api call frequency",
    "requests per day",
    "requests/minute",
    "quota",
    "exceeded",
)


@dataclass
class SourceGate:
    source: str
    wait_seconds: float
    next_allowed_at: str
    allowed: bool = True
    reason: str = ""


class SourceRateLimiter:
    def __init__(self, overrides: Dict[str, Dict[str, Any]] = None):
        self._lock = threading.Lock()
        self._limits = merge_limits(overrides or {})
        self._next_allowed: Dict[str, float] = {}
        self._daily_counts: Dict[str, int] = {}
        self._day = datetime.now(timezone.utc).date()
        self._events: Dict[str, Dict[str, Any]] = {}

    def acquire(self, source: str) -> SourceGate:
        with self._lock:
            self._reset_daily_counts_if_needed()
            limit = self._limits.get(source, {})
            now = time.monotonic()
            daily_cap = int(limit.get("daily_cap") or 0)
            count = self._daily_counts.get(source, 0)
            if daily_cap and count >= daily_cap:
                self._record_event_locked(source, "quota_guard", "已触发本地额度保护，本轮跳过该源。")
                return SourceGate(source, 0, iso_from_monotonic(now), allowed=False, reason="已触发本地额度保护")

            wait_seconds = max(0.0, self._next_allowed.get(source, now) - now)
            if wait_seconds > 0:
                self._record_event_locked(source, "waiting", f"等待 {format_wait(wait_seconds)} 后再请求。")
            return SourceGate(source, wait_seconds, iso_from_monotonic(now + wait_seconds))

    def mark_request_started(self, source: str) -> None:
        with self._lock:
            self._reset_daily_counts_if_needed()
            self._daily_counts[source] = self._daily_counts.get(source, 0) + 1
            interval = float(self._limits.get(source, {}).get("min_interval_seconds", 1))
            self._next_allowed[source] = time.monotonic() + interval
            self._record_event_locked(source, "requested", f"已按限速请求，今日本地计数 {self._daily_counts[source]} 次。")

    def mark_success(self, source: str) -> None:
        self._record_event(source, "ok", "本轮成功返回真实数据。")

    def mark_error(self, source: str, message: str) -> None:
        status = "degraded"
        detail = "请求失败，后续将按保守节奏继续。"
        if is_rate_limited(message):
            status = "backoff"
            detail = "检测到限流或额度提示，已进入退避。"
            backoff_seconds = float(self._limits.get(source, {}).get("backoff_seconds", 600))
            with self._lock:
                self._next_allowed[source] = max(self._next_allowed.get(source, 0), time.monotonic() + backoff_seconds)
        self._record_event(source, status, detail)

    def mark_skipped(self, source: str, reason: str) -> None:
        self._record_event(source, "skipped", reason)

    def health_items(self) -> List[Dict[str, str]]:
        with self._lock:
            items = []
            for source, event in self._events.items():
                status = {
                    "ok": "ok",
                    "waiting": "waiting",
                    "requested": "waiting",
                    "backoff": "degraded",
                    "quota_guard": "quota_guard",
                    "skipped": "quota_guard",
                    "degraded": "degraded",
                }.get(event["status"], event["status"])
                items.append({"source": source, "status": status, "message": event["message"]})
            return items

    def status_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            waiting = []
            now = time.monotonic()
            for source, next_at in self._next_allowed.items():
                wait_seconds = max(0, int(next_at - now))
                if wait_seconds > 0:
                    waiting.append(
                        {
                            "source": source,
                            "wait_seconds": wait_seconds,
                            "next_request_at": iso_from_monotonic(next_at),
                        }
                    )
            return {"waiting_sources": waiting, "source_daily_counts": dict(self._daily_counts)}

    def _reset_daily_counts_if_needed(self) -> None:
        today = datetime.now(timezone.utc).date()
        if today != self._day:
            self._day = today
            self._daily_counts.clear()

    def _record_event(self, source: str, status: str, message: str) -> None:
        with self._lock:
            self._record_event_locked(source, status, message)

    def _record_event_locked(self, source: str, status: str, message: str) -> None:
        self._events[source] = {"status": status, "message": message}


def merge_limits(overrides: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    merged = {source: dict(values) for source, values in DEFAULT_LIMITS.items()}
    for source, values in overrides.items():
        merged.setdefault(source, {}).update(values or {})
    return merged


def is_rate_limited(message: str) -> bool:
    text = (message or "").lower()
    return any(word in text for word in RATE_LIMIT_WORDS)


def format_wait(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} 秒"
    return f"{seconds // 60} 分 {seconds % 60} 秒"


def iso_from_monotonic(monotonic_target: float) -> str:
    delta = max(0, monotonic_target - time.monotonic())
    return (datetime.now(timezone.utc) + timedelta(seconds=delta)).replace(microsecond=0).isoformat()
