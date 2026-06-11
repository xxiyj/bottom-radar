import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List


ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config.json"
EXAMPLE_CONFIG_PATH = ROOT / "config.example.json"
ENV_PATH = ROOT / ".env"


@dataclass(frozen=True)
class AppConfig:
    refresh_interval_minutes: int
    history_days: int
    ai_enabled: bool
    thresholds: Dict[str, float]
    assets: List[Dict[str, Any]]
    alpha_vantage_api_key: str
    alpha_vantage_api_keys: List[str]
    fred_api_key: str
    coingecko_api_key: str
    marketstack_api_keys: List[str]
    eodhd_api_keys: List[str]
    twelvedata_api_keys: List[str]
    finnhub_api_keys: List[str]
    fmp_api_keys: List[str]
    tiingo_api_keys: List[str] = None
    polygon_api_keys: List[str] = None
    refresh_policy: str = "slow_conservative"
    external_refresh_concurrency: int = 1
    full_cycle_target_minutes: int = 60
    source_rate_limits: Dict[str, Dict[str, Any]] = None
    refresh_ttl_minutes: Dict[str, int] = None


def load_config() -> AppConfig:
    load_env_file()
    path = CONFIG_PATH if CONFIG_PATH.exists() else EXAMPLE_CONFIG_PATH
    raw = json.loads(path.read_text(encoding="utf-8"))
    interval = int(raw.get("refresh_interval_minutes", 30))
    interval = max(15, min(60, interval))
    history_days = int(raw.get("history_days", 730))
    history_days = max(120, min(3650, history_days))
    alpha_vantage_keys = parse_key_list(os.getenv("ALPHAVANTAGE_API_KEYS", ""))
    legacy_alpha_key = os.getenv("ALPHAVANTAGE_API_KEY", "")
    if legacy_alpha_key:
        alpha_vantage_keys = dedupe_keys([legacy_alpha_key] + alpha_vantage_keys)
    primary_alpha_key = alpha_vantage_keys[0] if alpha_vantage_keys else ""
    return AppConfig(
        refresh_interval_minutes=interval,
        history_days=history_days,
        ai_enabled=bool(raw.get("ai_enabled", True)),
        thresholds=raw.get("thresholds", {}),
        assets=raw.get("assets", []),
        alpha_vantage_api_key=primary_alpha_key,
        alpha_vantage_api_keys=alpha_vantage_keys,
        fred_api_key=os.getenv("FRED_API_KEY", ""),
        coingecko_api_key=os.getenv("COINGECKO_API_KEY", ""),
        marketstack_api_keys=parse_key_list(os.getenv("MARKETSTACK_API_KEYS", "")),
        eodhd_api_keys=parse_key_list(os.getenv("EODHD_API_KEYS", "")),
        twelvedata_api_keys=parse_key_list(os.getenv("TWELVEDATA_API_KEYS", "")),
        finnhub_api_keys=parse_key_list(os.getenv("FINNHUB_API_KEYS", "")),
        fmp_api_keys=parse_key_list(os.getenv("FMP_API_KEYS", "")),
        tiingo_api_keys=parse_key_list(os.getenv("TIINGO_API_KEYS", "")),
        polygon_api_keys=parse_key_list(os.getenv("POLYGON_API_KEYS", "")),
        refresh_policy=str(raw.get("refresh_policy", "slow_conservative")),
        external_refresh_concurrency=max(1, int(raw.get("external_refresh_concurrency", 1))),
        full_cycle_target_minutes=max(30, min(60, int(raw.get("full_cycle_target_minutes", 60)))),
        source_rate_limits=raw.get("source_rate_limits", {}),
        refresh_ttl_minutes=raw.get("refresh_ttl_minutes", {}),
    )


def load_env_file() -> None:
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip().lstrip("\ufeff"), value.strip().strip('"').strip("'"))


def parse_key_list(value: str) -> List[str]:
    return dedupe_keys([item.strip() for item in value.replace(";", ",").split(",")])


def dedupe_keys(keys: List[str]) -> List[str]:
    seen = set()
    result = []
    for key in keys:
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result
