from app import db


def test_insert_prices_deduplicates_same_timestamp(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()

    rows = [{"ts": "2026-01-01T00:00:00+00:00", "price": 100, "volume": 1, "source": "test"}]

    assert db.insert_prices("btc", rows) == 1
    assert db.insert_prices("btc", rows) == 0


def test_snapshot_status_write_rolls_back_on_invalid_signal(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()

    try:
        db.replace_asset_snapshot_status(
            "btc",
            "2026-01-01T00:00:00+00:00",
            "{}",
            "summary",
            [{"signal_type": "crash", "score": 80, "severity": "high"}],
            "cached",
            "cached",
            "2026-01-01T00:00:00+00:00",
            "binance",
            False,
        )
    except KeyError:
        pass

    assert db.fetch_all("SELECT * FROM indicator_snapshots WHERE asset_id = 'btc'") == []
    assert db.fetch_all("SELECT * FROM asset_refresh_status WHERE asset_id = 'btc'") == []
