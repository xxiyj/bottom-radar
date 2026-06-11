import csv
import io
import json
import math
import random
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .config import AppConfig
from .rate_limiter import SourceRateLimiter


CRYPTO_SYMBOLS = {
    "btc": {"binance": "BTCUSDT", "coinbase": "BTC-USD"},
    "eth": {"binance": "ETHUSDT", "coinbase": "ETH-USD"},
    "sol": {"binance": "SOLUSDT", "coinbase": "SOL-USD"},
    "bnb": {"binance": "BNBUSDT", "coinbase": None},
    "xrp": {"binance": "XRPUSDT", "coinbase": "XRP-USD"},
    "doge": {"binance": "DOGEUSDT", "coinbase": "DOGE-USD"},
    "ada": {"binance": "ADAUSDT", "coinbase": "ADA-USD"},
    "link": {"binance": "LINKUSDT", "coinbase": "LINK-USD"},
    "avax": {"binance": "AVAXUSDT", "coinbase": "AVAX-USD"},
    "dot": {"binance": "DOTUSDT", "coinbase": "DOT-USD"},
}

FRED_SERIES = {
    "fed_funds": "FEDFUNDS",
    "ten_year_yield": "DGS10",
    "cpi": "CPIAUCSL",
    "unemployment": "UNRATE",
    "credit_spread": "BAMLH0A0HYM2",
}

TREASURY_YIELD_FIELDS = {
    "DGS2": "BC_2YEAR",
    "DGS10": "BC_10YEAR",
}
TREASURY_DERIVED_SERIES = {"T10Y2Y"}


@dataclass
class MarketDataResult:
    rows: List[Dict[str, Any]]
    health: Dict[str, str]
    mode: str
    attempts: List[str] = None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def get_json(url: str, headers: Dict[str, str] = None, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_text(url: str, headers: Dict[str, str] = None, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8")


def redact_message(message: str, config: AppConfig) -> str:
    redacted = message
    secrets = (
        [config.alpha_vantage_api_key, config.fred_api_key, config.coingecko_api_key]
        + (config.alpha_vantage_api_keys or [])
        + (config.marketstack_api_keys or [])
        + (config.eodhd_api_keys or [])
        + (config.twelvedata_api_keys or [])
        + (config.finnhub_api_keys or [])
        + (config.fmp_api_keys or [])
        + (config.tiingo_api_keys or [])
        + (config.polygon_api_keys or [])
    )
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "[redacted]")
    return redacted


def zh_error_message(message: str) -> str:
    text = message.lower()
    if "25 requests per day" in text or "daily rate" in text or "standard api rate limit" in text:
        return "免费日额度已用尽。"
    if "1 request per second" in text or "frequency" in text or "too many requests" in text or "429" in text:
        return "请求过快或被限流。"
    if "premium endpoint" in text:
        return "当前接口需要付费权限。"
    if "invalid api key" in text or "detected your api key" in text:
        return "API key 无效或额度不可用。"
    if "empty price response" in text or "no data" in text:
        return "数据源没有返回价格。"
    return f"数据源暂不可用：{message}"


def fetch_asset_history(asset: Dict[str, Any], config: AppConfig) -> MarketDataResult:
    return fetch_asset_history_with_policy(asset, config)


def fetch_asset_history_with_policy(
    asset: Dict[str, Any],
    config: AppConfig,
    limiter: SourceRateLimiter = None,
    has_real_cache: bool = False,
    last_cached_ts: str = None,
    cooldowns: Dict[str, Dict[str, Any]] = None,
    force_keyed_fallbacks: bool = False,
    status_callback=None,
) -> MarketDataResult:
    attempts = fetchers_for_asset(asset, has_real_cache=has_real_cache, force_keyed_fallbacks=force_keyed_fallbacks)
    errors = []
    window_days = incremental_window_days(config, last_cached_ts) if has_real_cache else config.history_days
    cooldowns = cooldowns or {}
    for source_name, fetcher in attempts:
        cooldown = active_cooldown(cooldowns.get(source_name))
        if cooldown:
            errors.append(f"{source_label(source_name)}：冷却中，{cooldown['retry_after']} 后再试。")
            if limiter:
                limiter.mark_skipped(source_name, "该资产的数据源仍在失败冷却期。")
            continue
        if limiter:
            gate = limiter.acquire(source_name)
            if not gate.allowed:
                limiter.mark_skipped(source_name, gate.reason)
                errors.append(f"{source_label(source_name)}：因额度保护跳过。")
                continue
            if gate.wait_seconds > 0:
                if status_callback:
                    status_callback(source_name, gate.wait_seconds, gate.next_allowed_at)
                time.sleep(gate.wait_seconds)
            limiter.mark_request_started(source_name)
        try:
            rows = call_fetcher(fetcher, asset, config, window_days, last_cached_ts)
            if rows:
                if limiter:
                    limiter.mark_success(source_name)
                return MarketDataResult(
                    rows=rows,
                    health={"source": source_name, "status": "ok", "message": f"{source_label(source_name)} 实时数据获取正常。"},
                    mode="live",
                    attempts=errors,
                )
        except Exception as exc:
            clean_error = redact_message(str(exc), config)
            if limiter:
                limiter.mark_error(source_name, clean_error)
            errors.append(f"{source_label(source_name)}：{zh_error_message(clean_error)}")
    message = "；".join(errors) if errors else "没有可用数据源。"
    return MarketDataResult(
        rows=[],
        health={"source": asset["source"], "status": "degraded", "message": f"外部数据源暂不可用，优先使用缓存。{message}"},
        mode="failed",
        attempts=errors,
    )


def call_fetcher(fetcher, asset: Dict[str, Any], config: AppConfig, window_days: int, since_ts: str = None) -> List[Dict[str, Any]]:
    try:
        return fetcher(asset, config, window_days=window_days, since_ts=since_ts)
    except TypeError as exc:
        if "unexpected keyword argument" not in str(exc):
            raise
        return fetcher(asset, config)


def fetchers_for_asset(asset: Dict[str, Any], has_real_cache: bool = False, force_keyed_fallbacks: bool = False):
    if asset["id"] in CRYPTO_SYMBOLS:
        return [
            ("binance", fetch_binance),
            ("coinbase", fetch_coinbase),
        ]
    if asset.get("source") == "fred":
        if is_treasury_yield_asset(asset):
            return [("treasury", fetch_treasury_yield), ("fred", fetch_fred)]
        return [("fred", fetch_fred)]
    if has_real_cache and not force_keyed_fallbacks:
        return [("stooq", fetch_stooq), ("yahoo", fetch_yahoo_chart), ("tiingo", fetch_tiingo)]
    return [
        ("stooq", fetch_stooq),
        ("yahoo", fetch_yahoo_chart),
        ("tiingo", fetch_tiingo),
        ("polygon", fetch_polygon),
        ("marketstack", fetch_marketstack),
        ("twelvedata", fetch_twelvedata),
        ("eodhd", fetch_eodhd),
        ("fmp", fetch_fmp),
        ("finnhub", fetch_finnhub),
    ]


def source_label(source: str) -> str:
    return {
        "coingecko": "CoinGecko",
        "binance": "Binance",
        "coinbase": "Coinbase",
        "stooq": "Stooq",
        "yahoo": "Yahoo Finance",
        "tiingo": "Tiingo",
        "polygon": "Polygon",
        "marketstack": "Marketstack",
        "twelvedata": "Twelve Data",
        "eodhd": "EODHD",
        "fmp": "FMP",
        "finnhub": "Finnhub",
        "treasury": "Treasury.gov",
        "fred": "FRED",
        "demo": "演示数据",
        "cache": "缓存数据",
    }.get(source, source)


def fetch_binance(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    symbol = CRYPTO_SYMBOLS.get(asset["id"], {}).get("binance")
    if not symbol:
        raise ValueError("no Binance symbol")
    limit = min(window_days or config.history_days, 1000)
    url = f"https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval=1d&limit={limit}"
    data = get_json(url)
    rows = []
    for item in data:
        dt = datetime.fromtimestamp(item[0] / 1000, timezone.utc)
        rows.append({"ts": iso(dt), "price": float(item[4]), "volume": float(item[5]), "source": "binance"})
    if not rows:
        raise ValueError("empty price response")
    return rows


def fetch_coinbase(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    product_id = CRYPTO_SYMBOLS.get(asset["id"], {}).get("coinbase")
    if not product_id:
        raise ValueError("no Coinbase product")
    end = utc_now()
    start = end - timedelta(days=window_days or config.history_days)
    params = urllib.parse.urlencode({"granularity": 86400, "start": iso(start), "end": iso(end)})
    url = f"https://api.exchange.coinbase.com/products/{product_id}/candles?{params}"
    data = get_json(url)
    rows = []
    for item in data:
        dt = datetime.fromtimestamp(item[0], timezone.utc)
        rows.append({"ts": iso(dt), "price": float(item[4]), "volume": float(item[5]), "source": "coinbase"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def fetch_coingecko(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    source_id = urllib.parse.quote(asset["source_id"])
    days = window_days or config.history_days
    url = f"https://api.coingecko.com/api/v3/coins/{source_id}/market_chart?vs_currency=usd&days={days}&interval=daily"
    headers = {}
    if config.coingecko_api_key:
        headers["x-cg-demo-api-key"] = config.coingecko_api_key
    data = get_json(url, headers=headers)
    prices = data.get("prices", [])
    volumes = {int(ts): vol for ts, vol in data.get("total_volumes", [])}
    if not prices:
        raise ValueError("empty price response")
    rows = []
    for ts_ms, price in prices:
        dt = datetime.fromtimestamp(ts_ms / 1000, timezone.utc)
        rows.append({"ts": iso(dt), "price": float(price), "volume": float(volumes.get(int(ts_ms), 0)), "source": "coingecko"})
    return rows[-days:]


def fetch_stooq(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    symbol = asset["source_id"].lower()
    url = f"https://stooq.com/q/d/l/?s={urllib.parse.quote(symbol)}.us&i=d"
    text = get_text(url)
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for item in reader:
        if not item.get("Date") or not item.get("Close"):
            continue
        dt = datetime.fromisoformat(item["Date"]).replace(tzinfo=timezone.utc)
        volume = float(item.get("Volume") or 0)
        rows.append({"ts": iso(dt), "price": float(item["Close"]), "volume": volume, "source": "stooq"})
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def fetch_yahoo_chart(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    symbol = urllib.parse.quote(asset["source_id"])
    days = window_days or config.history_days
    period1 = int((utc_now() - timedelta(days=days + 7)).timestamp())
    period2 = int(utc_now().timestamp())
    params = urllib.parse.urlencode({"period1": period1, "period2": period2, "interval": "1d", "events": "history"})
    headers = {"User-Agent": "Mozilla/5.0"}
    data = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?{params}", headers=headers)
    result = (data.get("chart", {}).get("result") or [None])[0] if isinstance(data, dict) else None
    if not result:
        error = data.get("chart", {}).get("error") if isinstance(data, dict) else None
        raise ValueError(error or "empty price response")
    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    adjclose = ((result.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or []
    closes = adjclose or quote.get("close") or []
    volumes = quote.get("volume") or []
    rows = []
    for index, ts in enumerate(timestamps):
        close = closes[index] if index < len(closes) else None
        if close is None:
            continue
        volume = volumes[index] if index < len(volumes) and volumes[index] is not None else 0
        dt = datetime.fromtimestamp(ts, timezone.utc)
        rows.append({"ts": iso(dt), "price": float(close), "volume": float(volume), "source": "yahoo"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-days:]


def fetch_tiingo(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    api_key = first_key(config.tiingo_api_keys, "Tiingo")
    symbol = urllib.parse.quote(asset["source_id"])
    start_date = (utc_now() - timedelta(days=(window_days or config.history_days) + 7)).date().isoformat()
    params = urllib.parse.urlencode({"startDate": start_date, "token": api_key})
    data = get_json(f"https://api.tiingo.com/tiingo/daily/{symbol}/prices?{params}")
    rows = []
    for item in data if isinstance(data, list) else []:
        close = item.get("adjClose") if item.get("adjClose") is not None else item.get("close")
        if close is None or not item.get("date"):
            continue
        dt = parse_market_datetime(item["date"])
        rows.append({"ts": iso(dt), "price": float(close), "volume": float(item.get("volume") or 0), "source": "tiingo"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def fetch_polygon(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    api_key = first_key(config.polygon_api_keys, "Polygon")
    symbol = urllib.parse.quote(asset["source_id"])
    end = utc_now().date()
    start = end - timedelta(days=(window_days or config.history_days) + 7)
    params = urllib.parse.urlencode({"adjusted": "true", "sort": "asc", "limit": 50000, "apiKey": api_key})
    url = f"https://api.polygon.io/v2/aggs/ticker/{symbol}/range/1/day/{start.isoformat()}/{end.isoformat()}?{params}"
    data = get_json(url)
    if isinstance(data, dict) and data.get("status") not in (None, "OK", "DELAYED"):
        raise ValueError(data.get("error") or data.get("message") or data.get("status") or "Polygon error")
    rows = []
    for item in data.get("results", []) if isinstance(data, dict) else []:
        if item.get("c") is None or item.get("t") is None:
            continue
        dt = datetime.fromtimestamp(item["t"] / 1000, timezone.utc)
        rows.append({"ts": iso(dt), "price": float(item["c"]), "volume": float(item.get("v") or 0), "source": "polygon"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def fetch_marketstack(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    api_key = first_key(config.marketstack_api_keys, "Marketstack")
    params = urllib.parse.urlencode({"access_key": api_key, "symbols": asset["source_id"], "limit": min(window_days or config.history_days, 1000)})
    data = get_json(f"https://api.marketstack.com/v1/eod?{params}")
    if data.get("error"):
        raise ValueError(data["error"].get("message") or "Marketstack error")
    rows = []
    for item in data.get("data", []):
        if item.get("close") is None or not item.get("date"):
            continue
        dt = parse_market_datetime(item["date"])
        rows.append({"ts": iso(dt), "price": float(item["close"]), "volume": float(item.get("volume") or 0), "source": "marketstack"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def fetch_twelvedata(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    api_key = first_key(config.twelvedata_api_keys, "Twelve Data")
    params = urllib.parse.urlencode({"symbol": asset["source_id"], "interval": "1day", "outputsize": window_days or config.history_days, "apikey": api_key})
    data = get_json(f"https://api.twelvedata.com/time_series?{params}")
    if data.get("status") == "error" or data.get("code"):
        raise ValueError(data.get("message") or "Twelve Data error")
    rows = []
    for item in data.get("values", []):
        if not item.get("datetime") or item.get("close") is None:
            continue
        dt = datetime.fromisoformat(item["datetime"]).replace(tzinfo=timezone.utc)
        rows.append({"ts": iso(dt), "price": float(item["close"]), "volume": float(item.get("volume") or 0), "source": "twelvedata"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def fetch_eodhd(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    api_key = first_key(config.eodhd_api_keys, "EODHD")
    symbol = urllib.parse.quote(f"{asset['source_id']}.US")
    params = urllib.parse.urlencode({"api_token": api_key, "fmt": "json", "period": "d"})
    data = get_json(f"https://eodhd.com/api/eod/{symbol}?{params}")
    if isinstance(data, dict) and data.get("errors"):
        raise ValueError(str(data["errors"]))
    rows = []
    for item in data[-(window_days or config.history_days):] if isinstance(data, list) else []:
        if not item.get("date") or item.get("close") is None:
            continue
        dt = datetime.fromisoformat(item["date"]).replace(tzinfo=timezone.utc)
        rows.append({"ts": iso(dt), "price": float(item["close"]), "volume": float(item.get("volume") or 0), "source": "eodhd"})
    if not rows:
        raise ValueError("empty price response")
    return rows


def fetch_fmp(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    api_key = first_key(config.fmp_api_keys, "FMP")
    symbol = urllib.parse.quote(asset["source_id"])
    params = urllib.parse.urlencode({"apikey": api_key})
    data = get_json(f"https://financialmodelingprep.com/api/v3/historical-price-full/{symbol}?{params}")
    historical = data.get("historical", []) if isinstance(data, dict) else []
    rows = []
    for item in historical[: window_days or config.history_days]:
        if not item.get("date") or item.get("close") is None:
            continue
        dt = datetime.fromisoformat(item["date"]).replace(tzinfo=timezone.utc)
        rows.append({"ts": iso(dt), "price": float(item["close"]), "volume": float(item.get("volume") or 0), "source": "fmp"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def fetch_finnhub(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    api_key = first_key(config.finnhub_api_keys, "Finnhub")
    symbol = urllib.parse.quote(asset["source_id"])
    end = int(utc_now().timestamp())
    start = int((utc_now() - timedelta(days=(window_days or config.history_days) + 30)).timestamp())
    params = urllib.parse.urlencode({"symbol": symbol, "resolution": "D", "from": start, "to": end, "token": api_key})
    data = get_json(f"https://finnhub.io/api/v1/stock/candle?{params}")
    if data.get("s") != "ok":
        raise ValueError(data.get("s") or "Finnhub error")
    rows = []
    for ts, close, volume in zip(data.get("t", []), data.get("c", []), data.get("v", [])):
        dt = datetime.fromtimestamp(ts, timezone.utc)
        rows.append({"ts": iso(dt), "price": float(close), "volume": float(volume or 0), "source": "finnhub"})
    if not rows:
        raise ValueError("empty price response")
    return rows[-(window_days or config.history_days):]


def first_key(keys: List[str], provider: str) -> str:
    if not keys:
        raise ValueError(f"{provider} missing API key")
    return keys[0]


def parse_market_datetime(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    if len(normalized) >= 5 and normalized[-5] in ("+", "-") and normalized[-3] != ":":
        normalized = normalized[:-2] + ":" + normalized[-2:]
    return datetime.fromisoformat(normalized).astimezone(timezone.utc)


def fetch_alpha_vantage(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    errors = []
    for api_key in config.alpha_vantage_api_keys:
        try:
            return fetch_alpha_vantage_with_key(asset, api_key, config, window_days=window_days)
        except Exception as exc:
            errors.append(redact_message(str(exc), config))
    raise ValueError("；".join(errors) or "empty price response")


def fetch_alpha_vantage_with_key(asset: Dict[str, Any], api_key: str, config: AppConfig, window_days: int = None) -> List[Dict[str, Any]]:
    if not api_key:
        raise ValueError("missing Alpha Vantage key")
    symbol = urllib.parse.quote(asset["source_id"])
    outputsize = "full" if (window_days or config.history_days) > 120 else "compact"
    url = f"https://www.alphavantage.co/query?function=TIME_SERIES_DAILY&symbol={symbol}&outputsize={outputsize}&apikey={api_key}"
    data = get_json(url)
    series = data.get("Time Series (Daily)")
    if not series:
        note = data.get("Note") or data.get("Information") or "empty price response"
        raise ValueError(note)
    rows = []
    for date_text, item in series.items():
        dt = datetime.fromisoformat(date_text).replace(tzinfo=timezone.utc)
        rows.append({"ts": iso(dt), "price": float(item["4. close"]), "volume": float(item.get("5. volume", 0)), "source": "alpha_vantage"})
    return sorted(rows, key=lambda r: r["ts"])[-(window_days or config.history_days):]


def fetch_fred(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    series_id = asset.get("source_id") or FRED_SERIES.get(asset["id"])
    if not series_id:
        raise ValueError("missing FRED series")
    days = window_days or config.history_days
    params = {"series_id": series_id, "file_type": "json", "sort_order": "desc", "limit": days + 30}
    if config.fred_api_key:
        params["api_key"] = config.fred_api_key
    url = "https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(params)
    data = get_json(url)
    rows = []
    for item in data.get("observations", []):
        value = item.get("value")
        if value in (None, "."):
            continue
        dt = datetime.fromisoformat(item["date"]).replace(tzinfo=timezone.utc)
        rows.append({"ts": iso(dt), "price": float(value), "volume": 0, "source": "fred"})
    rows = sorted(rows, key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-days:]


def is_treasury_yield_asset(asset: Dict[str, Any]) -> bool:
    series_id = asset.get("source_id") or FRED_SERIES.get(asset.get("id"))
    return series_id in TREASURY_YIELD_FIELDS or series_id in TREASURY_DERIVED_SERIES


def fetch_treasury_yield(asset: Dict[str, Any], config: AppConfig, window_days: int = None, since_ts: str = None) -> List[Dict[str, Any]]:
    series_id = asset.get("source_id") or FRED_SERIES.get(asset["id"])
    days = window_days or config.history_days
    start = utc_now().date() - timedelta(days=days + 10)
    rows = []
    for year in range(start.year, utc_now().year + 1):
        rows.extend(parse_treasury_yield_xml(get_treasury_yield_xml(year), series_id))
    rows = sorted({row["ts"]: row for row in rows}.values(), key=lambda row: row["ts"])
    if not rows:
        raise ValueError("empty price response")
    return rows[-days:]


def get_treasury_yield_xml(year: int) -> str:
    params = urllib.parse.urlencode({"data": "daily_treasury_yield_curve", "field_tdr_date_value": year})
    return get_text(f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?{params}")


def parse_treasury_yield_xml(text: str, series_id: str) -> List[Dict[str, Any]]:
    root = ET.fromstring(text)
    atom_ns = "{http://www.w3.org/2005/Atom}"
    meta_ns = "{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}"
    data_ns = "{http://schemas.microsoft.com/ado/2007/08/dataservices}"
    rows = []
    for entry in root.findall(f"{atom_ns}entry"):
        properties = entry.find(f"{atom_ns}content/{meta_ns}properties")
        if properties is None:
            continue
        date_node = properties.find(f"{data_ns}NEW_DATE")
        if date_node is None or not date_node.text:
            continue
        price = treasury_series_value(properties, data_ns, series_id)
        if price is None:
            continue
        dt = datetime.fromisoformat(date_node.text).replace(tzinfo=timezone.utc)
        rows.append({"ts": iso(dt), "price": price, "volume": 0, "source": "treasury"})
    return rows


def treasury_series_value(properties, data_ns: str, series_id: str) -> Optional[float]:
    if series_id in TREASURY_YIELD_FIELDS:
        node = properties.find(f"{data_ns}{TREASURY_YIELD_FIELDS[series_id]}")
        if node is None or node.text in (None, ""):
            return None
        return float(node.text)
    if series_id in TREASURY_DERIVED_SERIES:
        ten_year = properties.find(f"{data_ns}BC_10YEAR")
        two_year = properties.find(f"{data_ns}BC_2YEAR")
        if ten_year is None or two_year is None or not ten_year.text or not two_year.text:
            return None
        return round(float(ten_year.text) - float(two_year.text), 4)
    return None


def incremental_window_days(config: AppConfig, last_cached_ts: str = None) -> int:
    if not last_cached_ts:
        return config.history_days
    try:
        last = datetime.fromisoformat(last_cached_ts)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
    except ValueError:
        return min(config.history_days, 14)
    elapsed_days = max(1, (utc_now().date() - last.date()).days)
    return min(config.history_days, max(7, elapsed_days + 3))


def active_cooldown(cooldown: Dict[str, Any] = None) -> Optional[Dict[str, Any]]:
    if not cooldown:
        return None
    try:
        retry_after = datetime.fromisoformat(cooldown["retry_after"])
        if retry_after.tzinfo is None:
            retry_after = retry_after.replace(tzinfo=timezone.utc)
    except (KeyError, ValueError):
        return None
    return cooldown if retry_after > utc_now() else None


def demo_history(asset: Dict[str, Any], days: int = 120) -> List[Dict[str, Any]]:
    seed = sum(ord(c) for c in asset["id"])
    rng = random.Random(seed)
    base = {
        "btc": 103000,
        "eth": 3600,
        "sol": 160,
        "bnb": 600,
        "xrp": 1.2,
        "doge": 0.16,
        "ada": 0.65,
        "gold": 185,
        "silver": 28,
        "oil": 78,
        "sp500": 540,
        "nasdaq": 470,
        "hongkong": 18,
        "dollar": 29,
    }.get(asset["id"], 100)
    category_vol = {"加密货币": 0.035, "能源": 0.026, "贵金属": 0.018, "股票指数": 0.014, "货币": 0.008}.get(
        asset["category"], 0.018
    )
    rows = []
    price = base * (1 + rng.uniform(-0.08, 0.08))
    shock_day = days - 9 if asset["id"] in {"btc", "oil", "hongkong"} else None
    for i in range(days):
        drift = 0.0008 * math.sin(i / 11)
        noise = rng.gauss(drift, category_vol)
        if shock_day and i == shock_day:
            noise -= rng.uniform(0.12, 0.24)
        if asset["id"] in {"gold", "silver"} and i > days - 35:
            noise -= 0.004
        price = max(price * (1 + noise), base * 0.2)
        volume = abs(rng.gauss(1_000_000, 250_000))
        if shock_day and shock_day <= i <= shock_day + 2:
            volume *= 2.6
        dt = utc_now() - timedelta(days=days - i)
        rows.append({"ts": iso(dt), "price": round(price, 6), "volume": round(volume, 2), "source": "demo"})
    return rows
