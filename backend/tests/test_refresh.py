from app import db
from app.config import load_config, parse_key_list
from app.service import bootstrap, get_refresh_status, list_signals, start_auto_refresh_scheduler, start_background_refresh


def test_config_bootstrap_expanded_asset_pool(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")

    config = bootstrap()
    rows = db.fetch_all("SELECT id FROM assets")

    assert len(config.assets) >= 45
    assert len(rows) == len(config.assets)


def test_background_refresh_does_not_start_duplicate(monkeypatch):
    import app.service as service

    service._set_refresh_status(running=True, total=10, completed=2, failed=0, current_asset="ETH")

    status = start_background_refresh()

    assert status["running"] is True
    assert status["completed"] == 2
    assert status["current_asset"] == "ETH"
    service._set_refresh_status(running=False, total=0, completed=0, failed=0, current_asset=None)


def test_completed_refresh_status_self_heals():
    import app.service as service

    service._set_refresh_status(running=True, total=94, completed=94, failed=0, current_asset="NFCI", finished_at=None)

    status = get_refresh_status()

    assert status["running"] is False
    assert status["completed"] == 94
    assert status["finished_at"]


def test_stale_refresh_status_self_heals():
    import app.service as service

    service._set_refresh_status(
        running=True,
        total=94,
        completed=10,
        failed=0,
        current_asset="QQQ",
        finished_at=None,
        estimated_finish_at="2026-01-01T00:00:00+00:00",
    )

    status = get_refresh_status()

    assert status["running"] is False
    assert status["message"] == "Refresh stale, reset for next cycle"


def test_config_contains_new_crypto_and_sector_assets():
    config = load_config()
    ids = {asset["id"] for asset in config.assets}

    assert {"sol", "bnb", "xrp", "doge", "ada"}.issubset(ids)
    assert {"semiconductor", "financials", "healthcare", "aerospace_defense", "treasury_long"}.issubset(ids)


def test_config_contains_fear_and_financial_stress_assets():
    config = load_config()
    symbols = {asset["symbol"] for asset in config.assets}

    assert len(config.assets) == 94
    assert {"VIXCLS", "VXNCLS", "RVXCLS", "VXDCLS", "GVZCLS", "OVXCLS", "VXEEMCLS", "STLFSI4", "NFCI"}.issubset(symbols)
    assert all(asset["source"] == "fred" for asset in config.assets if asset["symbol"] in {"VIXCLS", "STLFSI4", "NFCI"})


def test_parse_key_list_deduplicates_and_filters_empty_values():
    assert parse_key_list("a, b,,a; c ") == ["a", "b", "c"]


def test_twelvedata_key_config_is_supported(monkeypatch):
    monkeypatch.setenv("TWELVEDATA_API_KEYS", "td1,td2")
    config = load_config()

    assert config.twelvedata_api_keys == ["td1", "td2"]


def test_tiingo_and_polygon_key_config_is_supported(monkeypatch):
    monkeypatch.setenv("TIINGO_API_KEYS", "tg1,tg2,tg1")
    monkeypatch.setenv("POLYGON_API_KEYS", "pg1;pg2")
    config = load_config()

    assert config.tiingo_api_keys == ["tg1", "tg2"]
    assert config.polygon_api_keys == ["pg1", "pg2"]


def test_history_days_defaults_to_two_years():
    config = load_config()

    assert config.history_days == 730


def test_refresh_interval_defaults_to_one_hour():
    config = load_config()

    assert config.refresh_interval_minutes == 60


def test_auto_refresh_scheduler_starts_once(monkeypatch):
    import app.service as service

    service.SCHEDULER_STARTED = False
    threads = []

    class FakeThread:
        def __init__(self, target, args=(), daemon=False):
            self.target = target
            self.args = args
            self.daemon = daemon
            threads.append(self)

        def start(self):
            pass

    monkeypatch.setattr(service.threading, "Thread", FakeThread)
    config = load_config()

    start_auto_refresh_scheduler(config)
    start_auto_refresh_scheduler(config)

    assert len(threads) == 1
    assert get_refresh_status()["auto_refresh_interval_minutes"] == 60
    service.SCHEDULER_STARTED = False


def test_replace_source_health_removes_stale_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    db.upsert_source_health("cache", "cached", "旧缓存状态", "2026-01-01T00:00:00+00:00")
    db.replace_source_health(
        [{"source": "binance", "status": "ok", "message": "Binance 正常"}],
        "2026-01-02T00:00:00+00:00",
    )

    rows = db.fetch_all("SELECT source, status, message FROM source_health")

    assert rows == [{"source": "binance", "status": "ok", "message": "Binance 正常"}]


def test_list_signals_returns_one_best_signal_per_asset(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    db.upsert_assets([
        {"id": "btc", "symbol": "BTC", "name": "比特币", "category": "加密货币", "source": "coingecko", "source_id": "bitcoin"},
        {"id": "eth", "symbol": "ETH", "name": "以太坊", "category": "加密货币", "source": "coingecko", "source_id": "ethereum"},
    ])
    db.replace_asset_signals(
        "btc",
        [
            {"signal_type": "stabilizing", "score": 95, "severity": "high", "reason": "企稳"},
            {"signal_type": "crash", "score": 70, "severity": "medium", "reason": "暴跌"},
        ],
        "2026-01-01T00:00:00+00:00",
    )
    db.replace_asset_signals(
        "eth",
        [{"signal_type": "undervalued", "score": 80, "severity": "high", "reason": "低估"}],
        "2026-01-01T00:00:00+00:00",
    )

    signals = list_signals()

    assert len(signals) == 2
    assert signals[0]["asset_id"] == "btc"
    assert signals[0]["signal_type"] == "stabilizing"
