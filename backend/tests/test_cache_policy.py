from datetime import datetime, timedelta, timezone

from app import db
from app.config import AppConfig
from app.service import bootstrap, cache_should_skip_external_refresh, cache_ttl_minutes, refresh_asset


def test_bootstrap_removes_demo_rows_from_prices(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    db.insert_prices("xrp", [{"ts": "2026-01-01T00:00:00+00:00", "price": 50, "volume": 1, "source": "demo"}])

    bootstrap()

    assert db.fetch_all("SELECT * FROM prices WHERE source = 'demo'") == []


def test_refresh_failure_uses_existing_cache_without_demo_write(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    old_ts = (datetime.now(timezone.utc) - timedelta(days=1)).replace(microsecond=0).isoformat()
    rows = [{"ts": old_ts, "price": 1.2, "volume": 1, "source": "coingecko"}]
    db.insert_prices("xrp", rows)

    def fail_fetch(asset, config):
        from app.market_data import MarketDataResult

        return MarketDataResult(
            rows=[],
            health={"source": "coingecko", "status": "degraded", "message": "失败"},
            mode="failed",
            attempts=["CoinGecko：请求过快或被限流。"],
        )

    monkeypatch.setattr("app.service.fetch_asset_history", fail_fetch)
    config = AppConfig(30, 730, True, {}, [], "", [], "", "", [], [], [], [], [])
    asset = {"id": "xrp", "symbol": "XRP", "name": "瑞波币", "category": "加密货币", "source": "coingecko", "source_id": "ripple"}

    result = refresh_asset(asset, config)

    assert result["health"]["source"] == "cache"
    assert result["mode"] == "cache_fallback"
    assert "已回退缓存" in result["health"]["message"]
    assert "CoinGecko" in result["health"]["message"]
    assert db.fetch_all("SELECT * FROM prices WHERE source = 'demo'") == []


def test_fresh_cache_skips_external_fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    fresh_ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    db.insert_prices("xrp", [{"ts": fresh_ts, "price": 1.2, "volume": 1, "source": "binance"}])

    def fail_if_called(asset, config):
        raise AssertionError("external fetch should not be called for fresh cache")

    monkeypatch.setattr("app.service.fetch_asset_history", fail_if_called)
    config = AppConfig(30, 730, True, {}, [], "", [], "", "", [], [], [], [], [])
    asset = {"id": "xrp", "symbol": "XRP", "name": "瑞波币", "category": "加密货币", "source": "coingecko", "source_id": "ripple"}

    result = refresh_asset(asset, config)

    assert result["mode"] == "cache_fresh"
    assert result["inserted_prices"] == 0
    assert "缓存仍有效" in result["health"]["message"]


def test_refresh_failure_without_cache_writes_demo_to_demo_table_only(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()

    def fail_fetch(asset, config):
        from app.market_data import MarketDataResult

        return MarketDataResult(rows=[], health={"source": "coingecko", "status": "degraded", "message": "失败"}, mode="failed")

    monkeypatch.setattr("app.service.fetch_asset_history", fail_fetch)
    config = AppConfig(30, 730, True, {}, [], "", [], "", "", [], [], [], [], [])
    asset = {"id": "xrp", "symbol": "XRP", "name": "瑞波币", "category": "加密货币", "source": "coingecko", "source_id": "ripple"}

    result = refresh_asset(asset, config)

    assert result["health"]["source"] == "demo"
    assert db.fetch_all("SELECT * FROM prices WHERE asset_id = 'xrp'") == []
    assert db.fetch_all("SELECT * FROM demo_prices WHERE asset_id = 'xrp'")


def test_cache_ttl_is_configurable_by_asset_type():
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
        refresh_ttl_minutes={
            "crypto": 45,
            "traditional": 720,
            "fred": 1440,
            "volatility": 360,
            "stress": 2880,
        },
    )

    assert cache_ttl_minutes({"category": "加密货币", "source": "binance"}, config) == 45
    assert cache_ttl_minutes({"category": "股票指数", "source": "stooq"}, config) == 720
    assert cache_ttl_minutes({"category": "宏观利率", "source": "fred"}, config) == 1440
    assert cache_ttl_minutes({"category": "恐慌指数", "source": "fred"}, config) == 360
    assert cache_ttl_minutes({"category": "金融压力", "source": "fred"}, config) == 2880
