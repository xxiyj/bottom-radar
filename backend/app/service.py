import json
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from .config import AppConfig, load_config
from .db import (
    cleanup_demo_prices,
    delete_source_cooldown,
    fetch_all,
    get_source_cooldowns,
    init_db,
    insert_prices,
    replace_demo_prices,
    replace_asset_snapshot_status,
    replace_source_health,
    upsert_assets,
    upsert_asset_refresh_status,
    upsert_source_cooldown,
    upsert_source_health,
)
from .market_data import fetch_asset_history_with_policy as fetch_asset_history
from .market_data import demo_history
from .rate_limiter import SourceRateLimiter, format_wait
from .scoring import pct_change, score_asset, snapshot_json


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def bootstrap() -> AppConfig:
    config = load_config()
    init_db()
    cleanup_demo_prices()
    upsert_assets(config.assets)
    return config


REFRESH_LOCK = threading.Lock()
REFRESH_STATUS: Dict[str, Any] = {
    "running": False,
    "total": 0,
    "completed": 0,
    "failed": 0,
    "current_asset": None,
    "started_at": None,
    "finished_at": None,
    "message": "Idle",
    "errors": [],
    "queued": 0,
    "skipped_cache": 0,
    "waiting_source": None,
    "next_request_at": None,
    "estimated_finish_at": None,
    "policy": "slow_conservative",
    "auto_refresh_interval_minutes": None,
    "next_auto_refresh_at": None,
}
SCHEDULER_LOCK = threading.Lock()
SCHEDULER_STARTED = False


@dataclass(frozen=True)
class RefreshContext:
    macro: Dict[str, float]
    benchmarks: Dict[str, List[float]]


def _set_refresh_status(**updates: Any) -> None:
    with REFRESH_LOCK:
        REFRESH_STATUS.update(updates)


def get_refresh_status() -> Dict[str, Any]:
    with REFRESH_LOCK:
        heal_stale_refresh_locked()
        return dict(REFRESH_STATUS)


def heal_stale_refresh_locked() -> None:
    if not REFRESH_STATUS.get("running"):
        return
    total = int(REFRESH_STATUS.get("total") or 0)
    completed = int(REFRESH_STATUS.get("completed") or 0)
    now = datetime.now(timezone.utc)
    if total and completed >= total:
        REFRESH_STATUS.update(
            running=False,
            current_asset=None,
            finished_at=now_iso(),
            message="Refresh complete",
            waiting_source=None,
            next_request_at=None,
            queued=0,
        )
        return
    estimated = REFRESH_STATUS.get("estimated_finish_at")
    if not estimated:
        return
    try:
        estimated_at = datetime.fromisoformat(estimated)
        if estimated_at.tzinfo is None:
            estimated_at = estimated_at.replace(tzinfo=timezone.utc)
    except ValueError:
        return
    if now - estimated_at > timedelta(minutes=30):
        REFRESH_STATUS.update(
            running=False,
            current_asset=None,
            finished_at=now_iso(),
            message="Refresh stale, reset for next cycle",
            waiting_source=None,
            next_request_at=None,
        )


def start_auto_refresh_scheduler(config: AppConfig = None) -> Dict[str, Any]:
    global SCHEDULER_STARTED
    config = config or load_config()
    interval_minutes = config.refresh_interval_minutes
    interval_seconds = max(60, interval_minutes * 60)
    with SCHEDULER_LOCK:
        if SCHEDULER_STARTED:
            return get_refresh_status()
        SCHEDULER_STARTED = True
    _set_refresh_status(
        auto_refresh_interval_minutes=interval_minutes,
        next_auto_refresh_at=future_iso(interval_seconds),
    )
    thread = threading.Thread(target=_auto_refresh_loop, args=(interval_seconds, interval_minutes), daemon=True)
    thread.start()
    return get_refresh_status()


def _auto_refresh_loop(interval_seconds: int, interval_minutes: int) -> None:
    while True:
        _set_refresh_status(auto_refresh_interval_minutes=interval_minutes, next_auto_refresh_at=future_iso(interval_seconds))
        threading.Event().wait(interval_seconds)
        status = get_refresh_status()
        if status.get("running"):
            continue
        start_background_refresh()


def future_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).replace(microsecond=0).isoformat()


def refresh_asset(
    asset: Dict[str, Any],
    config: AppConfig,
    context: RefreshContext = None,
    limiter: SourceRateLimiter = None,
    force_keyed_fallbacks: bool = False,
    status_callback=None,
) -> Dict[str, Any]:
    context = context or build_refresh_context(config)
    cached_rows = get_price_rows(asset["id"])
    if cached_rows and not force_keyed_fallbacks and cache_should_skip_external_refresh(asset, cached_rows[-1]["ts"], config):
        history = cached_rows
        health = {
            "source": "cache",
            "status": "cached",
            "message": cache_fresh_message(asset, cached_rows[-1]["ts"], config),
        }
        snapshot = score_asset(asset, history, config.thresholds, scoring_context(asset, health, cached_rows[-1]["source"], context))
        write_asset_snapshot(asset, snapshot, "cached", health["message"], cached_rows[-1]["source"], False)
        return {
            "asset_id": asset["id"],
            "symbol": asset["symbol"],
            "mode": "cache_fresh",
            "inserted_prices": 0,
            "signals": len(snapshot["signals"]),
            "data_source": cached_rows[-1]["source"],
            "attempts": [],
            "health": health,
        }

    try:
        result = fetch_asset_history(
            asset,
            config,
            limiter=limiter,
            has_real_cache=bool(cached_rows),
            last_cached_ts=cached_rows[-1]["ts"] if cached_rows else None,
            cooldowns=get_source_cooldowns(asset["id"]),
            force_keyed_fallbacks=force_keyed_fallbacks,
            status_callback=status_callback,
        )
    except TypeError as exc:
        if "unexpected keyword argument" not in str(exc):
            raise
        result = fetch_asset_history(asset, config)
    rows = result.rows
    health = result.health
    inserted = 0
    if result.mode == "live" and rows:
        live_source = health["source"]
        inserted = insert_prices(asset["id"], rows)
        if cached_rows and inserted == 0 and returned_latest_ts(rows) <= cached_rows[-1]["ts"]:
            history = cached_rows
            is_demo = False
            data_source = cached_rows[-1]["source"]
            mode = "cache_unchanged"
            health = {
                "source": "cache",
                "status": "cached",
                "message": f"外部源暂无新日线，最新仍是 {format_date_only(cached_rows[-1]['ts'])}；短时间内不再重复拉取，最近成功获取：{format_age(cached_rows[-1]['ts'])}前。",
            }
            mark_asset_no_new_data_cooldown(asset["id"], live_source)
        else:
            history = get_price_rows(asset["id"])
            is_demo = False
            data_source = live_source
            mode = "live"
            delete_source_cooldown(asset["id"], data_source)
    elif cached_rows:
        history = cached_rows
        attempt_summary = summarize_attempts(result.attempts or [])
        persist_cooldowns(asset["id"], result.attempts or [])
        health = {
            "source": "cache",
            "status": "cached",
            "message": f"外部数据源本轮未成功，已回退缓存，最近成功获取：{format_age(cached_rows[-1]['ts'])}前。{attempt_summary}",
        }
        is_demo = False
        data_source = cached_rows[-1]["source"]
        mode = "cache_fallback"
    else:
        persist_cooldowns(asset["id"], result.attempts or [])
        history = demo_history(asset)
        replace_demo_prices(asset["id"], history)
        health = {"source": "demo", "status": "demo", "message": "暂无真实价格缓存，使用隔离的演示数据。"}
        is_demo = True
        data_source = "demo"
        mode = "demo"

    snapshot = score_asset(asset, history, config.thresholds, scoring_context(asset, health, data_source, context))
    write_asset_snapshot(asset, snapshot, health["status"], health["message"], data_source, is_demo)
    return {
        "asset_id": asset["id"],
        "symbol": asset["symbol"],
        "mode": mode,
        "inserted_prices": inserted,
        "signals": len(snapshot["signals"]),
        "data_source": data_source,
        "attempts": result.attempts or [],
        "health": health,
    }


def refresh_all(config: AppConfig = None) -> Dict[str, Any]:
    config = config or bootstrap()
    context = build_refresh_context(config)
    limiter = SourceRateLimiter(config.source_rate_limits)
    refreshed = []
    health_by_source = {}
    for asset in config.assets:
        result = refresh_asset(asset, config, context, limiter=limiter)
        health = result["health"]
        health_by_source[health["source"]] = health
        refreshed.append({key: value for key, value in result.items() if key != "health"})

    checked_at = now_iso()
    replace_source_health(list(health_by_source.values()), checked_at)

    return {"refreshed_at": checked_at, "assets": refreshed, "sources": list(health_by_source.values())}


def refresh_all_with_status(config: AppConfig = None) -> Dict[str, Any]:
    config = config or bootstrap()
    total = len(config.assets)
    checked_at = None
    health_by_source = {}
    _set_refresh_status(
        running=True,
        total=total,
        completed=0,
        failed=0,
        current_asset=None,
        started_at=now_iso(),
        finished_at=None,
        message="后台慢刷新中",
        errors=[],
        queued=total,
        skipped_cache=0,
        waiting_source=None,
        next_request_at=None,
        estimated_finish_at=future_iso(config.full_cycle_target_minutes * 60),
        policy=config.refresh_policy,
    )
    try:
        context = build_refresh_context(config)
        limiter = SourceRateLimiter(config.source_rate_limits)
        for asset in config.assets:
            _set_refresh_status(current_asset=asset["symbol"], message=f"正在刷新 {asset['symbol']}", waiting_source=None, next_request_at=None)
            try:
                result = refresh_asset(
                    asset,
                    config,
                    context,
                    limiter=limiter,
                    status_callback=lambda source, wait_seconds, next_at, symbol=asset["symbol"]: _set_refresh_status(
                        current_asset=symbol,
                        waiting_source=source,
                        next_request_at=next_at,
                        message=f"等待 {source} {format_wait(wait_seconds)}",
                    ),
                )
                health = result["health"]
                health_by_source[health_key(result)] = health
                if result.get("mode") == "cache_fresh":
                    status = get_refresh_status()
                    _set_refresh_status(skipped_cache=status.get("skipped_cache", 0) + 1)
            except Exception as exc:
                status = get_refresh_status()
                errors = status.get("errors", []) + [{"asset_id": asset["id"], "message": str(exc)}]
                upsert_asset_refresh_status(asset["id"], "failed", str(exc), now_iso(), asset.get("source", "unknown"), False)
                _set_refresh_status(failed=status.get("failed", 0) + 1, errors=errors)
            finally:
                status = get_refresh_status()
                _set_refresh_status(
                    completed=status.get("completed", 0) + 1,
                    queued=max(0, total - status.get("completed", 0) - 1),
                    waiting_source=None,
                    next_request_at=None,
                )

        checked_at = now_iso()
        for item in limiter.health_items():
            health_by_source.setdefault(item["source"], item)
        replace_source_health(list(health_by_source.values()), checked_at)
    finally:
        checked_at = checked_at or now_iso()
        _set_refresh_status(running=False, current_asset=None, finished_at=checked_at, message="Refresh complete")
    return get_refresh_status()


def health_key(result: Dict[str, Any]) -> str:
    if result.get("mode") == "cache_fresh":
        return "cache_fresh"
    if result.get("mode") == "cache_fallback":
        return "cache_fallback"
    return result["health"]["source"]


def summarize_attempts(attempts: List[str], limit: int = 4) -> str:
    if not attempts:
        return ""
    shown = attempts[:limit]
    suffix = f"；另有 {len(attempts) - limit} 个源失败" if len(attempts) > limit else ""
    return " 本轮尝试：" + "；".join(shown) + suffix


def persist_cooldowns(asset_id: str, attempts: List[str]) -> None:
    if not attempts:
        return
    retry_after = (datetime.now(timezone.utc) + timedelta(hours=12)).replace(microsecond=0).isoformat()
    updated_at = now_iso()
    for attempt in attempts:
        source = attempt.split("：", 1)[0].strip()
        if not source:
            continue
        upsert_source_cooldown(asset_id, source_key(source), attempt, retry_after, updated_at)


def source_key(label: str) -> str:
    mapping = {
        "Binance": "binance",
        "Coinbase": "coinbase",
        "Stooq": "stooq",
        "Yahoo Finance": "yahoo",
        "Tiingo": "tiingo",
        "Polygon": "polygon",
        "Marketstack": "marketstack",
        "Twelve Data": "twelvedata",
        "EODHD": "eodhd",
        "FMP": "fmp",
        "Finnhub": "finnhub",
        "Treasury.gov": "treasury",
        "FRED": "fred",
    }
    return mapping.get(label, label.lower())


def write_asset_snapshot(
    asset: Dict[str, Any],
    snapshot: Dict[str, Any],
    refresh_status: str,
    refresh_message: str,
    data_source: str,
    is_demo: bool,
) -> None:
    replace_asset_snapshot_status(
        asset["id"],
        snapshot["timestamp"],
        snapshot_json(snapshot),
        snapshot["summary"],
        snapshot["signals"],
        refresh_status,
        refresh_message,
        snapshot["timestamp"],
        data_source,
        is_demo,
    )


def start_background_refresh() -> Dict[str, Any]:
    with REFRESH_LOCK:
        if REFRESH_STATUS.get("running"):
            return dict(REFRESH_STATUS)
        config = bootstrap()
        REFRESH_STATUS.update(
            running=True,
            total=len(config.assets),
            completed=0,
            failed=0,
            current_asset=None,
            started_at=now_iso(),
            finished_at=None,
            message="Refresh queued",
            errors=[],
            queued=len(config.assets),
            skipped_cache=0,
            waiting_source=None,
            next_request_at=None,
            estimated_finish_at=future_iso(config.full_cycle_target_minutes * 60),
            policy=config.refresh_policy,
        )
    thread = threading.Thread(target=refresh_all_with_status, args=(config,), daemon=True)
    thread.start()
    return get_refresh_status()


def get_price_rows(asset_id: str) -> List[Dict[str, Any]]:
    return fetch_all("SELECT ts, price, volume, source FROM prices WHERE asset_id = ? ORDER BY ts ASC", [asset_id])


def get_demo_price_rows(asset_id: str) -> List[Dict[str, Any]]:
    return fetch_all("SELECT ts, price, volume, source FROM demo_prices WHERE asset_id = ? ORDER BY ts ASC", [asset_id])


def cache_ttl_minutes(asset: Dict[str, Any], config: AppConfig = None) -> int:
    ttl = (config.refresh_ttl_minutes if config and config.refresh_ttl_minutes else {}) or {}
    category = asset.get("category", "")
    if asset.get("source") == "coingecko" or category == "加密货币":
        return int(ttl.get("crypto", 60))
    if category in ("恐慌指数", "跨资产波动率"):
        return int(ttl.get("volatility", 360))
    if category == "金融压力":
        return int(ttl.get("stress", ttl.get("macro", 24 * 60)))
    if asset.get("source") == "fred" or "宏观" in category:
        return int(ttl.get("fred", ttl.get("macro", 24 * 60)))
    return int(ttl.get("traditional", 12 * 60))


def cache_is_fresh(asset: Dict[str, Any], ts: str, config: AppConfig = None) -> bool:
    try:
        last = datetime.fromisoformat(ts)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return (datetime.now(timezone.utc) - last) <= timedelta(minutes=cache_ttl_minutes(asset, config))


def cache_should_skip_external_refresh(asset: Dict[str, Any], ts: str, config: AppConfig = None, now: datetime = None) -> bool:
    now = now or datetime.now(timezone.utc)
    if cache_is_fresh(asset, ts, config):
        return True
    if not is_daily_market_asset(asset):
        return False
    last = parse_ts(ts)
    if now - last > max_daily_skip_age(asset, now):
        return False
    latest_date = last.date()
    expected_date = expected_latest_market_date(asset, now)
    return latest_date >= expected_date


def cache_fresh_message(asset: Dict[str, Any], ts: str, config: AppConfig = None) -> str:
    if is_daily_market_asset(asset) and not cache_is_fresh(asset, ts, config):
        return f"已有预期最新日线（{format_date_only(ts)}），今天无需重复拉取；最近成功获取：{format_age(ts)}前。"
    return f"缓存仍有效，最近成功获取：{format_age(ts)}前。"


def is_daily_market_asset(asset: Dict[str, Any]) -> bool:
    category = asset.get("category", "")
    if asset.get("source") == "fred":
        return True
    if asset.get("id") in {"btc", "eth", "sol", "bnb", "xrp", "doge", "ada", "link", "avax", "dot"}:
        return True
    if category in ("加密货币", "鍔犲瘑璐у竵"):
        return True
    return True


def max_daily_skip_age(asset: Dict[str, Any], now: datetime = None) -> timedelta:
    if is_crypto_asset(asset):
        return timedelta(hours=26)
    local_now = (now or datetime.now(timezone.utc)).astimezone(timezone(timedelta(hours=8)))
    if local_now.weekday() in (5, 6) or (local_now.weekday() == 0 and local_now.hour < 22):
        return timedelta(hours=96)
    return timedelta(hours=36)


def expected_latest_market_date(asset: Dict[str, Any], now: datetime = None):
    now = now or datetime.now(timezone.utc)
    if is_crypto_asset(asset):
        return now.date()
    local_now = now.astimezone(timezone(timedelta(hours=8)))
    date = local_now.date()
    if local_now.weekday() == 5:
        return date - timedelta(days=1)
    if local_now.weekday() == 6:
        return date - timedelta(days=2)
    if local_now.weekday() == 0 and local_now.hour < 22:
        return date - timedelta(days=3)
    return previous_weekday(date)


def is_crypto_asset(asset: Dict[str, Any]) -> bool:
    return asset.get("id") in {"btc", "eth", "sol", "bnb", "xrp", "doge", "ada", "link", "avax", "dot"} or asset.get("category") in (
        "加密货币",
        "鍔犲瘑璐у竵",
    )


def previous_weekday(date):
    date = date - timedelta(days=1)
    while date.weekday() >= 5:
        date = date - timedelta(days=1)
    return date


def parse_ts(ts: str) -> datetime:
    parsed = datetime.fromisoformat(ts)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def format_date_only(ts: str) -> str:
    return parse_ts(ts).date().isoformat()


def returned_latest_ts(rows: List[Dict[str, Any]]) -> str:
    return max(row["ts"] for row in rows if row.get("ts"))


def mark_asset_no_new_data_cooldown(asset_id: str, source: str) -> None:
    retry_after = (datetime.now(timezone.utc) + timedelta(hours=6)).replace(microsecond=0).isoformat()
    upsert_source_cooldown(asset_id, source_key(source), "外部源已确认暂无更新日线，短时间内跳过重复请求。", retry_after, now_iso())


def format_age(ts: str) -> str:
    try:
        last = datetime.fromisoformat(ts)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
    except ValueError:
        return "未知时间"
    delta = datetime.now(timezone.utc) - last
    minutes = max(0, int(delta.total_seconds() // 60))
    if minutes < 60:
        return f"{minutes}分钟"
    hours = minutes // 60
    if hours < 48:
        return f"{hours}小时"
    return f"{hours // 24}天"


def list_assets() -> List[Dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT
            a.*,
            p.ts AS latest_ts,
            p.price AS latest_price,
            p.source AS latest_price_source,
            i.payload AS snapshot,
            s.summary,
            ars.status AS refresh_status,
            ars.message AS refresh_message,
            ars.latest_refresh_at,
            ars.data_source,
            ars.is_demo
        FROM assets a
        LEFT JOIN (
            SELECT asset_id, MAX(ts) AS max_ts FROM prices GROUP BY asset_id
        ) lp ON lp.asset_id = a.id
        LEFT JOIN prices p ON p.asset_id = a.id AND p.ts = lp.max_ts
        LEFT JOIN indicator_snapshots i ON i.asset_id = a.id
        LEFT JOIN ai_summaries s ON s.asset_id = a.id
        LEFT JOIN asset_refresh_status ars ON ars.asset_id = a.id
        ORDER BY a.category, a.symbol
        """
    )
    for row in rows:
        row["snapshot"] = json.loads(row["snapshot"]) if row.get("snapshot") else None
        row["is_demo"] = bool(row.get("is_demo"))
    return rows


def list_signals() -> List[Dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT s.*, a.symbol AS asset_symbol, a.name AS asset_name, a.category
        FROM signals s
        JOIN assets a ON a.id = s.asset_id
        """
    )
    priority = {"crash": 3, "undervalued": 2, "stabilizing": 1}
    best_by_asset = {}
    for row in rows:
        current = best_by_asset.get(row["asset_id"])
        row_priority = priority.get(row["signal_type"], 0)
        current_priority = priority.get(current["signal_type"], 0) if current else -1
        if current is None or (row["score"], row_priority) > (current["score"], current_priority):
            best_by_asset[row["asset_id"]] = row
    return sorted(best_by_asset.values(), key=lambda row: (row["score"], priority.get(row["signal_type"], 0)), reverse=True)


def asset_detail(asset_id: str) -> Dict[str, Any]:
    assets = fetch_all("SELECT * FROM assets WHERE id = ?", [asset_id])
    if not assets:
        return {}
    snapshot_rows = fetch_all("SELECT payload FROM indicator_snapshots WHERE asset_id = ?", [asset_id])
    summary_rows = fetch_all("SELECT summary, updated_at FROM ai_summaries WHERE asset_id = ?", [asset_id])
    signal_rows = fetch_all(
        "SELECT * FROM signals WHERE asset_id = ? ORDER BY created_at DESC, score DESC LIMIT 20",
        [asset_id],
    )
    price_rows = get_price_rows(asset_id)
    if not price_rows:
        price_rows = get_demo_price_rows(asset_id)
    return {
        "asset": assets[0],
        "prices": price_rows,
        "snapshot": json.loads(snapshot_rows[0]["payload"]) if snapshot_rows else None,
        "summary": summary_rows[0] if summary_rows else None,
        "signals": signal_rows,
    }


def source_health() -> List[Dict[str, Any]]:
    return fetch_all("SELECT * FROM source_health ORDER BY source")


def configured_sources() -> List[Dict[str, str]]:
    return [
        {"source": "binance", "label": "Binance"},
        {"source": "coinbase", "label": "Coinbase"},
        {"source": "stooq", "label": "Stooq"},
        {"source": "yahoo", "label": "Yahoo Finance"},
        {"source": "tiingo", "label": "Tiingo"},
        {"source": "polygon", "label": "Polygon"},
        {"source": "marketstack", "label": "Marketstack"},
        {"source": "twelvedata", "label": "Twelve Data"},
        {"source": "eodhd", "label": "EODHD"},
        {"source": "fmp", "label": "FMP"},
        {"source": "finnhub", "label": "Finnhub"},
        {"source": "treasury", "label": "Treasury.gov"},
        {"source": "fred", "label": "FRED"},
    ]


def build_refresh_context(config: AppConfig = None) -> RefreshContext:
    config = config or load_config()
    benchmark_ids = set()
    for asset in config.assets:
        benchmark_id, _ = benchmark_for_asset(asset)
        if benchmark_id:
            benchmark_ids.add(benchmark_id)
    benchmarks = {
        asset_id: [float(row["price"]) for row in get_price_rows(asset_id)[-180:]]
        for asset_id in benchmark_ids
    }
    return RefreshContext(macro=macro_context(), benchmarks=benchmarks)


def scoring_context(asset: Dict[str, Any], health: Dict[str, str], data_source: str = None, context: RefreshContext = None) -> Dict[str, Any]:
    context = context or build_refresh_context()
    benchmark_id, benchmark_symbol = benchmark_for_asset(asset)
    benchmark_values = context.benchmarks.get(benchmark_id, []) if benchmark_id and benchmark_id != asset["id"] else []
    return {
        "benchmark_values": benchmark_values,
        "benchmark_symbol": benchmark_symbol,
        "macro": context.macro,
        "data_quality": {
            "status": health.get("status", "unknown"),
            "source": data_source or health.get("source") or "unknown",
        },
    }


def benchmark_for_asset(asset: Dict[str, Any]) -> tuple:
    category = asset.get("category", "")
    if asset.get("source") == "coingecko" or category == "加密货币":
        return ("btc", "BTC")
    if "科技" in category:
        return ("nasdaq", "QQQ")
    if "中国" in category:
        return ("china_large", "FXI")
    if "债券" in category:
        return ("treasury_long", "TLT")
    if "贵金属" in category or "能源" in category or "材料" in category:
        return ("dollar", "UUP")
    return ("sp500", "SPY")


def macro_context() -> Dict[str, float]:
    def values(asset_id: str) -> List[float]:
        return [float(row["price"]) for row in get_price_rows(asset_id)]

    ten_year = values("ten_year_yield")
    dollar = values("dollar")
    credit = values("credit_spread")
    unemployment = values("unemployment")
    cpi = values("cpi")
    return {
        "ten_year_yield_change_30d": point_change(ten_year, 30),
        "dollar_change_30d": pct_change(dollar, 30) if len(dollar) > 30 else None,
        "credit_spread_change_30d": point_change(credit, 30),
        "unemployment_change_90d": point_change(unemployment, 90),
        "cpi_change_180d": pct_change(cpi, 180) if len(cpi) > 180 else None,
    }


def point_change(values: List[float], lookback: int) -> float:
    if len(values) <= lookback:
        return None
    return round(values[-1] - values[-lookback - 1], 4)

