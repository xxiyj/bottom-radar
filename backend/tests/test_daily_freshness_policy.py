from datetime import datetime, timezone

from app import db
from app.config import AppConfig
from app.market_data import MarketDataResult
from app.service import cache_should_skip_external_refresh, refresh_asset


def config(**kwargs):
    defaults = dict(
        refresh_interval_minutes=60,
        history_days=730,
        ai_enabled=True,
        thresholds={},
        assets=[],
        alpha_vantage_api_key="",
        alpha_vantage_api_keys=[],
        fred_api_key="",
        coingecko_api_key="",
        marketstack_api_keys=[],
        eodhd_api_keys=[],
        twelvedata_api_keys=[],
        finnhub_api_keys=[],
        fmp_api_keys=[],
        refresh_ttl_minutes={"crypto": 15, "traditional": 60},
    )
    defaults.update(kwargs)
    return AppConfig(**defaults)


def test_today_crypto_daily_cache_skips_external_even_after_ttl():
    asset = {"id": "btc", "symbol": "BTC", "category": "加密货币", "source": "binance"}
    now = datetime(2026, 6, 9, 12, 0, tzinfo=timezone.utc)
    ts = datetime(2026, 6, 9, 0, 0, tzinfo=timezone.utc).isoformat()

    assert cache_should_skip_external_refresh(asset, ts, config(), now=now)


def test_weekend_traditional_daily_cache_accepts_friday_close():
    asset = {"id": "qqq", "symbol": "QQQ", "category": "科技", "source": "stooq"}
    sunday = datetime(2026, 6, 7, 6, 0, tzinfo=timezone.utc)
    friday_ts = datetime(2026, 6, 5, 0, 0, tzinfo=timezone.utc).isoformat()

    assert cache_should_skip_external_refresh(asset, friday_ts, config(), now=sunday)


def test_monday_before_us_close_accepts_friday_close():
    asset = {"id": "qqq", "symbol": "QQQ", "category": "科技", "source": "stooq"}
    monday_afternoon_china = datetime(2026, 6, 8, 7, 0, tzinfo=timezone.utc)
    friday_ts = datetime(2026, 6, 5, 0, 0, tzinfo=timezone.utc).isoformat()

    assert cache_should_skip_external_refresh(asset, friday_ts, config(), now=monday_afternoon_china)


def test_old_traditional_daily_cache_does_not_skip_forever():
    asset = {"id": "qqq", "symbol": "QQQ", "category": "科技", "source": "stooq"}
    thursday_china = datetime(2026, 6, 11, 0, 0, tzinfo=timezone.utc)
    old_monday_ts = datetime(2026, 6, 8, 13, 30, tzinfo=timezone.utc).isoformat()

    assert not cache_should_skip_external_refresh(asset, old_monday_ts, config(), now=thursday_china)


def test_same_latest_day_live_response_keeps_cache_and_writes_cooldown(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    db.insert_prices("qqq", [{"ts": "2026-06-05T00:00:00+00:00", "price": 430, "volume": 1, "source": "stooq"}])

    def same_day_fetch(asset, config, **kwargs):
        return MarketDataResult(
            rows=[{"ts": "2026-06-05T00:00:00+00:00", "price": 430, "volume": 1, "source": "stooq"}],
            health={"source": "stooq", "status": "ok", "message": "ok"},
            mode="live",
        )

    monkeypatch.setattr("app.service.fetch_asset_history", same_day_fetch)
    asset = {"id": "qqq", "symbol": "QQQ", "name": "纳指100 ETF", "category": "科技", "source": "stooq", "source_id": "QQQ"}

    result = refresh_asset(asset, config(), force_keyed_fallbacks=True)

    assert result["mode"] == "cache_unchanged"
    assert result["inserted_prices"] == 0
    assert db.fetch_all("SELECT COUNT(*) AS count FROM prices WHERE asset_id = 'qqq'")[0]["count"] == 1
    assert "cache" in result["health"]["source"]
    assert "stooq" in db.get_source_cooldowns("qqq")
