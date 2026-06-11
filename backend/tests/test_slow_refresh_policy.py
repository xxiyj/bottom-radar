from datetime import datetime, timedelta, timezone

from app import db
from app.config import AppConfig
from app.market_data import MarketDataResult, fetch_asset_history_with_policy, fetch_twelvedata
from app.rate_limiter import SourceRateLimiter
from app.service import refresh_asset


def test_traditional_asset_with_cache_uses_stooq_then_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    old_ts = previous_weekday(datetime.now(timezone.utc)).isoformat()
    db.insert_prices("qqq", [{"ts": old_ts, "price": 430, "volume": 1, "source": "stooq"}])

    calls = []

    def fake_fetch(asset, config, **kwargs):
        calls.append(kwargs)
        return MarketDataResult(
            rows=[],
            health={"source": "stooq", "status": "degraded", "message": "Stooq 失败"},
            mode="failed",
            attempts=["Stooq：数据源没有返回价格。"],
        )

    monkeypatch.setattr("app.service.fetch_asset_history", fake_fetch)
    config = AppConfig(60, 730, True, {}, [], "", [], "", "", [], [], [], [], [])
    asset = {"id": "qqq", "symbol": "QQQ", "name": "纳指100 ETF", "category": "科技", "source": "stooq", "source_id": "QQQ"}

    result = refresh_asset(asset, config)

    assert result["mode"] == "cache_fresh"
    assert calls == []


def previous_weekday(now):
    day = now.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day = day - timedelta(days=1)
    return datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)


def test_fetch_policy_limits_cached_traditional_asset_to_free_sources(monkeypatch):
    attempted = []

    def fake_stooq(asset, config):
        attempted.append("stooq")
        raise ValueError("empty price response")

    def fake_yahoo(asset, config, **kwargs):
        attempted.append("yahoo")
        raise ValueError("empty price response")

    def fail_if_called(asset, config):
        attempted.append("keyed")
        raise AssertionError("keyed fallbacks should be skipped when real cache exists")

    monkeypatch.setattr("app.market_data.fetch_stooq", fake_stooq)
    monkeypatch.setattr("app.market_data.fetch_yahoo_chart", fake_yahoo)
    monkeypatch.setattr("app.market_data.fetch_marketstack", fail_if_called)
    monkeypatch.setattr("app.market_data.fetch_twelvedata", fail_if_called)
    config = AppConfig(60, 730, True, {}, [], "", [], "", "", ["ms"], [], ["td"], [], [])
    asset = {"id": "qqq", "symbol": "QQQ", "name": "纳指100 ETF", "category": "科技", "source": "stooq", "source_id": "QQQ"}

    result = fetch_asset_history_with_policy(asset, config, has_real_cache=True)

    assert result.mode == "failed"
    assert attempted == ["stooq", "yahoo"]


def test_rate_limiter_waits_between_same_source_requests(monkeypatch):
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)

    def fake_stooq(asset, config):
        return [{"ts": "2026-01-01T00:00:00+00:00", "price": 1, "volume": 0, "source": "stooq"}]

    monkeypatch.setattr("app.market_data.time.sleep", fake_sleep)
    monkeypatch.setattr("app.market_data.fetch_stooq", fake_stooq)
    config = AppConfig(
        60,
        730,
        True,
        {},
        [],
        "",
        [],
        "",
        "",
        [],
        [],
        [],
        [],
        [],
        source_rate_limits={"stooq": {"min_interval_seconds": 5}},
    )
    asset = {"id": "qqq", "symbol": "QQQ", "name": "纳指100 ETF", "category": "科技", "source": "stooq", "source_id": "QQQ"}
    limiter = SourceRateLimiter(config.source_rate_limits)

    fetch_asset_history_with_policy(asset, config, limiter=limiter)
    fetch_asset_history_with_policy(asset, config, limiter=limiter)

    assert sleeps
    assert sleeps[0] > 0


def test_incremental_window_reduces_twelvedata_outputsize(monkeypatch):
    seen = []

    def fake_json(url):
        seen.append(url)
        return {"values": [{"datetime": "2026-01-02", "close": "100.5", "volume": "123"}]}

    monkeypatch.setattr("app.market_data.get_json", fake_json)
    config = AppConfig(60, 730, True, {}, [], "", [], "", "", [], [], ["td"], [], [])
    asset = {"id": "qqq", "symbol": "QQQ", "name": "纳指100 ETF", "category": "科技", "source": "stooq", "source_id": "QQQ"}

    fetch_twelvedata(asset, config, window_days=9)

    assert "outputsize=9" in seen[0]


def test_active_cooldown_skips_source(monkeypatch):
    called = []

    def fake_stooq(asset, config, **kwargs):
        called.append("stooq")
        return [{"ts": "2026-01-01T00:00:00+00:00", "price": 1, "volume": 0, "source": "stooq"}]

    def fake_yahoo(asset, config, **kwargs):
        called.append("yahoo")
        return [{"ts": "2026-01-01T00:00:00+00:00", "price": 2, "volume": 0, "source": "yahoo"}]

    monkeypatch.setattr("app.market_data.fetch_stooq", fake_stooq)
    monkeypatch.setattr("app.market_data.fetch_yahoo_chart", fake_yahoo)
    config = AppConfig(60, 730, True, {}, [], "", [], "", "", [], [], [], [], [])
    asset = {"id": "qqq", "symbol": "QQQ", "name": "纳指100 ETF", "category": "科技", "source": "stooq", "source_id": "QQQ"}
    retry_after = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0).isoformat()

    result = fetch_asset_history_with_policy(asset, config, cooldowns={"stooq": {"retry_after": retry_after, "reason": "失败"}})

    assert result.mode == "live"
    assert result.health["source"] == "yahoo"
    assert called == ["yahoo"]
    assert "冷却中" in result.attempts[0]


def test_failed_attempt_persists_source_cooldown(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()

    def fail_fetch(asset, config, **kwargs):
        return MarketDataResult(
            rows=[],
            health={"source": "stooq", "status": "degraded", "message": "失败"},
            mode="failed",
            attempts=["Stooq：数据源没有返回价格。"],
        )

    monkeypatch.setattr("app.service.fetch_asset_history", fail_fetch)
    config = AppConfig(60, 730, True, {}, [], "", [], "", "", [], [], [], [], [])
    asset = {"id": "qqq", "symbol": "QQQ", "name": "纳指100 ETF", "category": "科技", "source": "stooq", "source_id": "QQQ"}

    refresh_asset(asset, config)

    cooldowns = db.get_source_cooldowns("qqq")
    assert "stooq" in cooldowns
    assert "数据源没有返回价格" in cooldowns["stooq"]["reason"]
