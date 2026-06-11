import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List


DB_PATH = Path(__file__).resolve().parents[2] / "market_monitor.sqlite"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS assets (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                source TEXT NOT NULL,
                source_id TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS prices (
                asset_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                price REAL NOT NULL,
                volume REAL,
                source TEXT NOT NULL,
                PRIMARY KEY (asset_id, ts)
            );

            CREATE TABLE IF NOT EXISTS demo_prices (
                asset_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                price REAL NOT NULL,
                volume REAL,
                source TEXT NOT NULL,
                PRIMARY KEY (asset_id, ts)
            );

            CREATE TABLE IF NOT EXISTS indicator_snapshots (
                asset_id TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                payload TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                asset_id TEXT NOT NULL,
                signal_type TEXT NOT NULL,
                score REAL NOT NULL,
                severity TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_summaries (
                asset_id TEXT PRIMARY KEY,
                summary TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS source_health (
                source TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                message TEXT NOT NULL,
                checked_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS asset_refresh_status (
                asset_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                message TEXT NOT NULL,
                latest_refresh_at TEXT NOT NULL,
                data_source TEXT NOT NULL,
                is_demo INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS source_cooldowns (
                asset_id TEXT NOT NULL,
                source TEXT NOT NULL,
                reason TEXT NOT NULL,
                retry_after TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (asset_id, source)
            );
            """
        )


def upsert_assets(assets: Iterable[Dict[str, Any]]) -> None:
    with connect() as conn:
        conn.executemany(
            """
            INSERT INTO assets (id, symbol, name, category, source, source_id)
            VALUES (:id, :symbol, :name, :category, :source, :source_id)
            ON CONFLICT(id) DO UPDATE SET
                symbol=excluded.symbol,
                name=excluded.name,
                category=excluded.category,
                source=excluded.source,
                source_id=excluded.source_id
            """,
            list(assets),
        )


def insert_prices(asset_id: str, rows: Iterable[Dict[str, Any]]) -> int:
    with connect() as conn:
        before = conn.total_changes
        conn.executemany(
            """
            INSERT OR IGNORE INTO prices (asset_id, ts, price, volume, source)
            VALUES (?, ?, ?, ?, ?)
            """,
            [(asset_id, r["ts"], r["price"], r.get("volume"), r["source"]) for r in rows],
        )
        return conn.total_changes - before


def replace_demo_prices(asset_id: str, rows: Iterable[Dict[str, Any]]) -> int:
    with connect() as conn:
        conn.execute("DELETE FROM demo_prices WHERE asset_id = ?", (asset_id,))
        before = conn.total_changes
        conn.executemany(
            """
            INSERT OR IGNORE INTO demo_prices (asset_id, ts, price, volume, source)
            VALUES (?, ?, ?, ?, ?)
            """,
            [(asset_id, r["ts"], r["price"], r.get("volume"), "demo") for r in rows],
        )
        return conn.total_changes - before


def cleanup_demo_prices() -> int:
    with connect() as conn:
        before = conn.total_changes
        conn.execute("DELETE FROM prices WHERE source = 'demo'")
        return conn.total_changes - before


def replace_indicator(asset_id: str, ts: str, payload: str) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO indicator_snapshots (asset_id, ts, payload)
            VALUES (?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET ts=excluded.ts, payload=excluded.payload
            """,
            (asset_id, ts, payload),
        )


def replace_summary(asset_id: str, summary: str, updated_at: str) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO ai_summaries (asset_id, summary, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET summary=excluded.summary, updated_at=excluded.updated_at
            """,
            (asset_id, summary, updated_at),
        )


def insert_signal(asset_id: str, signal_type: str, score: float, severity: str, reason: str, created_at: str) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO signals (asset_id, signal_type, score, severity, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (asset_id, signal_type, score, severity, reason, created_at),
        )


def replace_asset_signals(asset_id: str, signals: Iterable[Dict[str, Any]], created_at: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM signals WHERE asset_id = ?", (asset_id,))
        conn.executemany(
            """
            INSERT INTO signals (asset_id, signal_type, score, severity, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    asset_id,
                    signal["signal_type"],
                    signal["score"],
                    signal["severity"],
                    signal["reason"],
                    created_at,
                )
                for signal in signals
            ],
        )


def upsert_source_health(source: str, status: str, message: str, checked_at: str) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO source_health (source, status, message, checked_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                status=excluded.status,
                message=excluded.message,
                checked_at=excluded.checked_at
            """,
            (source, status, message, checked_at),
        )


def replace_source_health(items: Iterable[Dict[str, Any]], checked_at: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM source_health")
        conn.executemany(
            """
            INSERT INTO source_health (source, status, message, checked_at)
            VALUES (?, ?, ?, ?)
            """,
            [(item["source"], item["status"], item["message"], checked_at) for item in items],
        )


def upsert_asset_refresh_status(
    asset_id: str,
    status: str,
    message: str,
    latest_refresh_at: str,
    data_source: str,
    is_demo: bool,
) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO asset_refresh_status (asset_id, status, message, latest_refresh_at, data_source, is_demo)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET
                status=excluded.status,
                message=excluded.message,
                latest_refresh_at=excluded.latest_refresh_at,
                data_source=excluded.data_source,
                is_demo=excluded.is_demo
            """,
            (asset_id, status, message, latest_refresh_at, data_source, 1 if is_demo else 0),
        )


def replace_asset_snapshot_status(
    asset_id: str,
    indicator_ts: str,
    indicator_payload: str,
    summary: str,
    signals: Iterable[Dict[str, Any]],
    refresh_status: str,
    refresh_message: str,
    latest_refresh_at: str,
    data_source: str,
    is_demo: bool,
) -> None:
    signal_rows = [
        (
            asset_id,
            signal["signal_type"],
            signal["score"],
            signal["severity"],
            signal["reason"],
            indicator_ts,
        )
        for signal in signals
    ]
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO indicator_snapshots (asset_id, ts, payload)
            VALUES (?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET ts=excluded.ts, payload=excluded.payload
            """,
            (asset_id, indicator_ts, indicator_payload),
        )
        conn.execute(
            """
            INSERT INTO ai_summaries (asset_id, summary, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET summary=excluded.summary, updated_at=excluded.updated_at
            """,
            (asset_id, summary, indicator_ts),
        )
        conn.execute("DELETE FROM signals WHERE asset_id = ?", (asset_id,))
        conn.executemany(
            """
            INSERT INTO signals (asset_id, signal_type, score, severity, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            signal_rows,
        )
        conn.execute(
            """
            INSERT INTO asset_refresh_status (asset_id, status, message, latest_refresh_at, data_source, is_demo)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET
                status=excluded.status,
                message=excluded.message,
                latest_refresh_at=excluded.latest_refresh_at,
                data_source=excluded.data_source,
                is_demo=excluded.is_demo
            """,
            (asset_id, refresh_status, refresh_message, latest_refresh_at, data_source, 1 if is_demo else 0),
        )


def upsert_source_cooldown(asset_id: str, source: str, reason: str, retry_after: str, updated_at: str) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO source_cooldowns (asset_id, source, reason, retry_after, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(asset_id, source) DO UPDATE SET
                reason=excluded.reason,
                retry_after=excluded.retry_after,
                updated_at=excluded.updated_at
            """,
            (asset_id, source, reason, retry_after, updated_at),
        )


def delete_source_cooldown(asset_id: str, source: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM source_cooldowns WHERE asset_id = ? AND source = ?", (asset_id, source))


def get_source_cooldowns(asset_id: str) -> Dict[str, Dict[str, Any]]:
    rows = fetch_all("SELECT source, reason, retry_after, updated_at FROM source_cooldowns WHERE asset_id = ?", [asset_id])
    return {row["source"]: row for row in rows}


def fetch_all(query: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    with connect() as conn:
        return [dict(row) for row in conn.execute(query, tuple(params)).fetchall()]
