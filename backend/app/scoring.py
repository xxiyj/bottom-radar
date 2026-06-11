import json
import math
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from statistics import mean, pstdev
from typing import Any, Dict, List, Optional


ASSET_PROFILE_PATH = Path(__file__).with_name("asset_profiles.json")


def pct_change(values: List[float], lookback: int) -> float:
    if len(values) <= lookback or values[-lookback - 1] == 0:
        return 0.0
    return (values[-1] / values[-lookback - 1] - 1) * 100


def rsi(values: List[float], period: int = 14) -> float:
    if len(values) <= period:
        return 50.0
    gains = []
    losses = []
    for i in range(len(values) - period, len(values)):
        delta = values[i] - values[i - 1]
        gains.append(max(delta, 0))
        losses.append(abs(min(delta, 0)))
    avg_gain = mean(gains) or 0.000001
    avg_loss = mean(losses) or 0.000001
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def percentile_rank(values: List[float], current: float) -> float:
    if not values:
        return 50.0
    below = sum(1 for value in values if value <= current)
    return below / len(values) * 100


def max_drawdown(values: List[float]) -> float:
    if not values:
        return 0.0
    peak = max(values)
    if peak == 0:
        return 0.0
    return (values[-1] / peak - 1) * 100


def returns(values: List[float]) -> List[float]:
    return [(values[i] / values[i - 1] - 1) * 100 for i in range(1, len(values)) if values[i - 1] != 0]


def clamp(value: float, low: float = 0, high: float = 100) -> float:
    return max(low, min(high, value))


def priority_score(raw_score: float) -> float:
    if raw_score <= 0:
        return 0.0
    return clamp(100 * (1 - math.exp(-raw_score / 85)))


def score_asset(
    asset: Dict[str, Any],
    prices: List[Dict[str, Any]],
    thresholds: Dict[str, float],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    context = context or {}
    prices = prices[-120:]
    values = [float(row["price"]) for row in prices]
    volumes = [float(row.get("volume") or 0) for row in prices]
    if len(values) < 20:
        return empty_snapshot(asset, "历史价格少于 20 条")

    latest = values[-1]
    change_1d = pct_change(values, 1)
    change_7d = pct_change(values, 7)
    change_30d = pct_change(values, 30)
    rank = percentile_rank(values, latest)
    drawdown = max_drawdown(values)
    rsi_14 = rsi(values)
    ma_20 = mean(values[-20:])
    ma_60 = mean(values[-60:]) if len(values) >= 60 else mean(values)
    ma20_gap = (latest / ma_20 - 1) * 100
    ma60_gap = (latest / ma_60 - 1) * 100
    recent_returns = returns(values[-15:])
    baseline_returns = returns(values[-75:-15]) or recent_returns
    recent_vol = pstdev(recent_returns) if len(recent_returns) > 1 else 0
    base_vol = pstdev(baseline_returns) if len(baseline_returns) > 1 else recent_vol or 1
    vol_ratio = recent_vol / (base_vol or 1)
    volume_ratio = (mean(volumes[-3:]) / (mean(volumes[-30:]) or 1)) if len(volumes) >= 30 else 1

    capped_vol_ratio = min(vol_ratio, 4)
    capped_volume_ratio = min(volume_ratio, 4)

    crash_raw = (
        abs(min(change_7d, 0)) * 3.2
        + abs(min(change_30d, 0)) * 1.1
        + max(0, capped_vol_ratio - 1) * 10
        + max(0, capped_volume_ratio - 1) * 7
    )
    undervalued_raw = (
        max(0, 35 - rank) * 1.25
        + abs(min(ma60_gap, 0)) * 1.5
        + abs(min(drawdown, 0)) * 0.55
        + max(0, 45 - rsi_14) * 0.95
    )
    stabilization_raw = (
        max(0, -change_30d) * 1.2
        + max(0, change_1d) * 7
        + max(0, 40 - rsi_14)
        + max(0, 1.25 - vol_ratio) * 25
        + max(0, -ma20_gap) * 1.5
    )
    crash_score = priority_score(crash_raw)
    undervalued_score = priority_score(undervalued_raw)
    stabilization_score = priority_score(stabilization_raw)
    relative = relative_strength(asset, values, context)
    macro = macro_environment(asset, context)
    data_quality = data_quality_adjustment(context.get("data_quality"))
    contrarian_risk = contrarian_risk_score(
        change_7d=change_7d,
        change_30d=change_30d,
        ma20_gap=ma20_gap,
        ma60_gap=ma60_gap,
        rsi_14=rsi_14,
        volatility_ratio=vol_ratio,
        relative_score=relative["score"],
        macro_score=macro["score"],
        data_quality=data_quality,
    )
    candidate_score = candidate_score_from_parts(
        crash_score=crash_score,
        undervalued_score=undervalued_score,
        stabilization_score=stabilization_score,
        relative_score=relative["score"],
        macro_score=macro["score"],
        contrarian_risk=contrarian_risk,
        data_quality_score=data_quality["score"],
    )
    candidate_tier = candidate_tier_label(candidate_score)

    indicators = {
        "latest_price": round(latest, 4),
        "change_1d": round(change_1d, 2),
        "change_7d": round(change_7d, 2),
        "change_30d": round(change_30d, 2),
        "price_percentile": round(rank, 2),
        "drawdown_from_peak": round(drawdown, 2),
        "rsi_14": round(rsi_14, 2),
        "ma20_gap": round(ma20_gap, 2),
        "ma60_gap": round(ma60_gap, 2),
        "volatility_ratio": round(vol_ratio, 2),
        "volume_ratio": round(volume_ratio, 2),
        "relative_strength_30d": relative["change_30d"],
        "relative_strength_90d": relative["change_90d"],
        "relative_strength_180d": relative["change_180d"],
        "macro_score": macro["score"],
        "contrarian_risk": round(contrarian_risk, 1),
        "candidate_score": round(candidate_score, 1),
    }

    signals = []
    is_macro_asset = asset.get("source") == "fred" or "宏观" in asset.get("category", "")
    if not is_macro_asset and crash_score >= thresholds.get("crash_score", 65):
        signals.append(
            build_signal(
                asset,
                "crash",
                candidate_score,
                f"近7日下跌 {abs(min(change_7d, 0)):.1f}%，近30日下跌 {abs(min(change_30d, 0)):.1f}%，波动率约为常态的 {vol_ratio:.1f} 倍；综合候选分 {candidate_score:.0f}。",
            )
        )
    if not is_macro_asset and undervalued_score >= thresholds.get("undervalued_score", 60):
        signals.append(
            build_signal(
                asset,
                "undervalued",
                candidate_score,
                f"当前价格接近近120日低位区间，仅高于约 {rank:.0f}% 的历史观察价；距阶段高点回撤 {abs(drawdown):.1f}%，RSI 为 {rsi_14:.0f}；综合候选分 {candidate_score:.0f}。",
            )
        )
    if not is_macro_asset and stabilization_score >= thresholds.get("stabilizing_score", 55):
        signals.append(
            build_signal(
                asset,
                "stabilizing",
                candidate_score,
                f"近30日回撤 {abs(min(change_30d, 0)):.1f}%，短期 RSI 为 {rsi_14:.0f}，波动率比约 {vol_ratio:.1f} 倍，开始进入企稳观察区；综合候选分 {candidate_score:.0f}。",
            )
        )

    return {
        "asset_id": asset["id"],
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "indicators": indicators,
        "scores": {
            "crash": round(crash_score, 1),
            "undervalued": round(undervalued_score, 1),
            "stabilizing": round(stabilization_score, 1),
            "candidate": round(candidate_score, 1),
            "contrarian_risk": round(contrarian_risk, 1),
            "relative_strength": relative["score"],
            "macro": macro["score"],
        },
        "candidate_tier": candidate_tier,
        "relative_strength": relative,
        "macro_environment": macro,
        "data_quality": data_quality,
        "research": build_research(asset, indicators, signals, relative, macro, data_quality, candidate_score, candidate_tier, contrarian_risk),
        "signal_sources": build_signal_sources(indicators, relative, macro, data_quality),
        "signals": signals,
        "summary": make_summary(asset, indicators, signals, candidate_score, candidate_tier, relative, macro, contrarian_risk),
    }


def build_signal_sources(
    indicators: Dict[str, float],
    relative: Optional[Dict[str, Any]] = None,
    macro: Optional[Dict[str, Any]] = None,
    data_quality: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    items = [
        source_item("近7日跌幅", abs(min(indicators["change_7d"], 0)), "%", "high" if indicators["change_7d"] <= -10 else "medium" if indicators["change_7d"] <= -5 else "low", "衡量短期是否出现快速下跌。"),
        source_item("近30日跌幅", abs(min(indicators["change_30d"], 0)), "%", "high" if indicators["change_30d"] <= -20 else "medium" if indicators["change_30d"] <= -10 else "low", "衡量阶段性回撤深度。"),
        source_item("近120日价格位置", indicators["price_percentile"], "%", "high" if indicators["price_percentile"] <= 10 else "medium" if indicators["price_percentile"] <= 25 else "low", "越低代表越接近近期低位。"),
        source_item("RSI 超卖", indicators["rsi_14"], "", "high" if indicators["rsi_14"] <= 30 else "medium" if indicators["rsi_14"] <= 40 else "low", "辅助判断短期是否过度卖出。"),
        source_item("峰值回撤", abs(min(indicators["drawdown_from_peak"], 0)), "%", "high" if indicators["drawdown_from_peak"] <= -30 else "medium" if indicators["drawdown_from_peak"] <= -15 else "low", "衡量距近阶段高点的跌幅。"),
        source_item("MA60 偏离", abs(min(indicators["ma60_gap"], 0)), "%", "high" if indicators["ma60_gap"] <= -20 else "medium" if indicators["ma60_gap"] <= -10 else "low", "衡量价格是否明显低于中期均线。"),
        source_item("波动率放大", indicators["volatility_ratio"], "x", "high" if indicators["volatility_ratio"] >= 2 else "medium" if indicators["volatility_ratio"] >= 1.3 else "low", "衡量近期波动是否异常放大。"),
        source_item("成交量变化", indicators["volume_ratio"], "x", "high" if indicators["volume_ratio"] >= 2 else "medium" if indicators["volume_ratio"] >= 1.3 else "low", "衡量下跌时是否伴随量能变化。"),
    ]
    if relative:
        items.append(source_item("相对强弱", relative["score"], "", "high" if relative["score"] >= 65 else "medium" if relative["score"] >= 45 else "low", relative["summary"]))
    if macro:
        items.append(source_item("宏观环境", macro["score"], "", "high" if macro["score"] >= 65 else "medium" if macro["score"] >= 45 else "low", macro["summary"]))
    if data_quality:
        items.append(source_item("数据可信度", data_quality["score"], "", "high" if data_quality["score"] >= 80 else "medium" if data_quality["score"] >= 60 else "low", data_quality["summary"]))
    return items


def source_item(name: str, value: float, unit: str, level: str, description: str) -> Dict[str, Any]:
    return {"name": name, "value": round(value, 2), "unit": unit, "level": level, "description": description}


def build_signal(asset: Dict[str, Any], signal_type: str, score: float, reason: str) -> Dict[str, Any]:
    severity = "high" if score >= 80 else "medium" if score >= 65 else "watch"
    return {
        "asset_id": asset["id"],
        "asset_symbol": asset["symbol"],
        "asset_name": asset["name"],
        "signal_type": signal_type,
        "score": round(score, 1),
        "severity": severity,
        "reason": reason,
    }


def make_summary(
    asset: Dict[str, Any],
    indicators: Dict[str, float],
    signals: List[Dict[str, Any]],
    candidate_score: float = 0,
    candidate_tier: str = "仅记录",
    relative: Optional[Dict[str, Any]] = None,
    macro: Optional[Dict[str, Any]] = None,
    contrarian_risk: float = 0,
) -> str:
    relative = relative or {"summary": "暂无相对强弱参考。"}
    macro = macro or {"summary": "暂无宏观背景参考。"}
    if not signals:
        return (
            f"{asset['name']} 当前为{candidate_tier}，综合候选分 {candidate_score:.0f}。重点观察近120日价格位置 "
            f"{indicators['price_percentile']}%、RSI {indicators['rsi_14']}、近30日变化 {indicators['change_30d']}%。"
            f"{relative['summary']} {macro['summary']} 反证风险分 {contrarian_risk:.0f}。"
        )
    names = {"crash": "异常暴跌", "undervalued": "低估候选", "stabilizing": "企稳观察"}
    active = "、".join(names[s["signal_type"]] for s in signals)
    return (
        f"{asset['name']} 处于{candidate_tier}，综合候选分 {candidate_score:.0f}，触发 {active}。规则依据包括近7日变化 {indicators['change_7d']}%、"
        f"近30日变化 {indicators['change_30d']}%、近120日价格位置 {indicators['price_percentile']}%、"
        f"RSI {indicators['rsi_14']}。{relative['summary']} {macro['summary']} "
        f"反证风险分 {contrarian_risk:.0f}；价格位置偏低不等同于基本面低估，趋势下跌中信号可能提前。"
    )


def empty_snapshot(asset: Dict[str, Any], reason: str) -> Dict[str, Any]:
    return {
        "asset_id": asset["id"],
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "indicators": {"latest_price": None},
        "scores": {"crash": 0, "undervalued": 0, "stabilizing": 0},
        "candidate_tier": "仅记录",
        "relative_strength": {"score": 50, "summary": "暂无足够价格样本计算相对强弱。"},
        "macro_environment": {"score": 50, "summary": "暂无足够宏观样本。"},
        "data_quality": {"score": 40, "summary": "数据不足，可信度偏低。"},
        "research": build_empty_research(asset, reason),
        "signal_sources": [],
        "signals": [],
        "summary": f"{asset['name']} 暂无足够数据：{reason}",
    }


def snapshot_json(snapshot: Dict[str, Any]) -> str:
    return json.dumps(snapshot, ensure_ascii=False)


@lru_cache(maxsize=1)
def load_asset_profiles() -> Dict[str, Dict[str, Any]]:
    if not ASSET_PROFILE_PATH.exists():
        return {}
    try:
        raw = json.loads(ASSET_PROFILE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(key).upper(): value for key, value in raw.items() if isinstance(value, dict)}


def profile_from_library(asset: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    profiles = load_asset_profiles()
    symbol = str(asset.get("symbol", "")).upper()
    asset_id = str(asset.get("id", "")).upper()
    item = profiles.get(symbol) or profiles.get(asset_id)
    if not item:
        return None
    description = str(item.get("description", "")).strip()
    raw_drivers = item.get("drivers") if isinstance(item.get("drivers"), list) else []
    drivers = [str(driver).strip() for driver in raw_drivers if str(driver).strip()][:6]
    if not description or not drivers:
        return None
    return {"description": description, "drivers": drivers}


def relative_strength(asset: Dict[str, Any], values: List[float], context: Dict[str, Any]) -> Dict[str, Any]:
    benchmark_values = context.get("benchmark_values") or []
    changes = {
        30: pct_change(values, 30),
        90: pct_change(values, 90),
        180: pct_change(values, 180),
    }
    benchmark_changes = {
        30: pct_change(benchmark_values, 30) if len(benchmark_values) > 30 else 0,
        90: pct_change(benchmark_values, 90) if len(benchmark_values) > 90 else 0,
        180: pct_change(benchmark_values, 180) if len(benchmark_values) > 180 else 0,
    }
    relative_30 = changes[30] - benchmark_changes[30]
    relative_90 = changes[90] - benchmark_changes[90]
    relative_180 = changes[180] - benchmark_changes[180]
    raw = 50 + relative_30 * 0.8 + relative_90 * 0.35 + relative_180 * 0.2
    score = round(clamp(raw), 1)
    if not benchmark_values:
        summary = "暂无基准价格缓存，相对强弱按中性处理。"
        score = 50
    elif score >= 65:
        summary = f"相对基准表现较强，近30日相对变化 {relative_30:.1f}%。"
    elif score <= 40:
        summary = f"相对基准仍偏弱，近30日相对变化 {relative_30:.1f}%，需要防止弱者恒弱。"
    else:
        summary = f"相对基准表现中性，近30日相对变化 {relative_30:.1f}%。"
    return {
        "score": score,
        "benchmark": context.get("benchmark_symbol") or "SPY",
        "change_30d": round(relative_30, 2),
        "change_90d": round(relative_90, 2),
        "change_180d": round(relative_180, 2),
        "summary": summary,
    }


def macro_environment(asset: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    macro = context.get("macro") or {}
    category = asset.get("category", "")
    source = asset.get("source", "")
    score = 50.0
    notes = []
    ten_year_change = macro.get("ten_year_yield_change_30d")
    dollar_change = macro.get("dollar_change_30d")
    credit_change = macro.get("credit_spread_change_30d")
    unemployment_change = macro.get("unemployment_change_90d")
    cpi_change = macro.get("cpi_change_180d")

    risk_asset = source == "coingecko" or any(word in category for word in ["科技", "股票", "中国", "消费", "金融", "工业"])
    defensive_asset = any(word in category for word in ["债券", "贵金属", "公用事业"])
    commodity_asset = any(word in category for word in ["贵金属", "能源", "材料"])

    if ten_year_change is not None:
        if ten_year_change < -0.15:
            score += 8 if risk_asset or defensive_asset else 3
            notes.append("10年美债收益率回落，估值压力有所缓和")
        elif ten_year_change > 0.15:
            score -= 10 if risk_asset else 5
            notes.append("10年美债收益率上行，成长与风险资产承压")
    if dollar_change is not None:
        if dollar_change < -1:
            score += 6 if risk_asset or commodity_asset else 2
            notes.append("美元走弱，有利于风险资产和商品修复")
        elif dollar_change > 1:
            score -= 7 if risk_asset or commodity_asset else 2
            notes.append("美元走强，外部流动性压力偏高")
    if credit_change is not None:
        if credit_change > 0.25:
            score -= 12 if risk_asset else 5
            notes.append("信用利差扩大，风险偏好偏弱")
        elif credit_change < -0.15:
            score += 8 if risk_asset else 4
            notes.append("信用利差收窄，风险偏好改善")
    if unemployment_change is not None and unemployment_change > 0.3:
        score -= 4 if risk_asset else 0
        notes.append("失业率上行，经济放缓风险需要关注")
    if cpi_change is not None and cpi_change < 0:
        score += 3
        notes.append("通胀指标降温，政策压力边际缓和")

    if not notes:
        notes.append("宏观样本不足或变化不明显，按中性环境处理")
    score = round(clamp(score), 1)
    return {
        "score": score,
        "summary": "；".join(notes[:3]) + "。",
        "drivers": {
            "ten_year_yield_change_30d": ten_year_change,
            "dollar_change_30d": dollar_change,
            "credit_spread_change_30d": credit_change,
            "unemployment_change_90d": unemployment_change,
            "cpi_change_180d": cpi_change,
        },
    }


def data_quality_adjustment(data_quality: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    status = (data_quality or {}).get("status") or "unknown"
    source = (data_quality or {}).get("source") or "未知"
    score_map = {
        "ok": 100,
        "cached": 78,
        "cache_fresh": 78,
        "cache_fallback": 62,
        "demo": 30,
        "failed": 25,
        "unknown": 55,
    }
    score = score_map.get(status, 55)
    if score >= 80:
        summary = f"数据来自 {source}，本轮可信度较高。"
    elif score >= 60:
        summary = f"数据来自 {source} 或缓存，适合研究观察但需留意滞后。"
    else:
        summary = f"数据可信度偏低，当前更适合记录，不适合作为强候选依据。"
    return {"score": score, "status": status, "source": source, "summary": summary}


def contrarian_risk_score(
    change_7d: float,
    change_30d: float,
    ma20_gap: float,
    ma60_gap: float,
    rsi_14: float,
    volatility_ratio: float,
    relative_score: float,
    macro_score: float,
    data_quality: Dict[str, Any],
) -> float:
    risk = 0.0
    if change_7d < -8 and change_30d < -18:
        risk += 18
    if ma20_gap < -8 and ma60_gap < -12:
        risk += 16
    if rsi_14 < 25 and change_7d < -5:
        risk += 10
    if volatility_ratio > 1.8:
        risk += 10
    if relative_score < 40:
        risk += 14
    if macro_score < 45:
        risk += 12
    if data_quality["score"] < 60:
        risk += 12
    return clamp(risk)


def candidate_score_from_parts(
    crash_score: float,
    undervalued_score: float,
    stabilization_score: float,
    relative_score: float,
    macro_score: float,
    contrarian_risk: float,
    data_quality_score: float,
) -> float:
    technical = max(crash_score * 0.75, undervalued_score, stabilization_score * 0.85)
    score = (
        technical * 0.52
        + stabilization_score * 0.16
        + relative_score * 0.14
        + macro_score * 0.12
        + data_quality_score * 0.06
        - contrarian_risk * 0.32
    )
    return clamp(score)


def candidate_tier_label(score: float) -> str:
    if score >= 65:
        return "强观察"
    if score >= 45:
        return "观察"
    return "仅记录"


def build_research(
    asset: Dict[str, Any],
    indicators: Dict[str, float],
    signals: List[Dict[str, Any]],
    relative: Dict[str, Any],
    macro: Dict[str, Any],
    data_quality: Dict[str, Any],
    candidate_score: float,
    candidate_tier: str,
    contrarian_risk: float,
) -> Dict[str, Any]:
    profile = research_profile(asset)
    why = [
        f"综合候选分 {candidate_score:.0f}，当前分层为{candidate_tier}。",
        f"近120日价格位置 {indicators['price_percentile']}%，近30日变化 {indicators['change_30d']}%，RSI {indicators['rsi_14']}。",
        relative["summary"],
        macro["summary"],
    ]
    risks = [
        f"反证风险分 {contrarian_risk:.0f}，分数越高代表越可能是下跌中继。",
        "价格位置偏低只是近期技术位置，不等同于基本面低估。",
        data_quality["summary"],
    ]
    if indicators["ma20_gap"] < -8:
        risks.append("价格仍明显低于 MA20，短期趋势尚未修复。")
    if relative["score"] < 45:
        risks.append("相对强弱偏弱，说明资金还没有明显回流。")
    watch = list(profile["watch"])
    if signals:
        watch.insert(0, "观察是否从暴跌/低位信号转为缩量企稳和均线修复。")
    return {
        **profile,
        "why_selected": why,
        "risks": risks[:5],
        "watch_conditions": watch[:6],
    }


def build_empty_research(asset: Dict[str, Any], reason: str) -> Dict[str, Any]:
    profile = research_profile(asset)
    return {
        **profile,
        "why_selected": [f"暂无足够数据形成候选判断：{reason}。"],
        "risks": ["样本不足时不要把榜单位置理解为真实机会。"],
        "watch_conditions": profile["watch"],
    }


def research_profile(asset: Dict[str, Any]) -> Dict[str, Any]:
    category = asset.get("category", "")
    symbol = asset.get("symbol", "")
    name = asset.get("name", symbol)
    library_profile = profile_from_library(asset)

    def profile(description: str, drivers: list[str], price_impact: str, watch: list[str]) -> Dict[str, Any]:
        if library_profile:
            description = library_profile["description"]
            drivers = library_profile["drivers"]
        return {
            "description": description,
            "drivers": drivers[:6],
            "price_impact": price_impact,
            "watch": watch,
        }

    by_symbol = {
        "RSP": profile(
            "RSP 是标普500等权 ETF，每家公司权重更接近，适合观察市场上涨是否从少数巨头扩散到更广泛的股票。它比 SPY 更能反映市场广度，若 RSP 转强，通常说明资金不只抱团大权重科技股。",
            ["市场广度", "中小盘情绪", "等权指数", "资金扩散", "盈利修复", "利率环境"],
            "RSP 上涨并强于 SPY，通常代表市场内部参与度改善；若持续弱于 SPY，说明行情可能仍集中在少数大市值股票。",
            ["RSP/SPY 是否转强", "上涨家数是否扩大", "IWM 是否同步企稳", "成交量是否从恐慌转为稳定"],
        ),
        "MTUM": profile(
            "MTUM 是动量因子 ETF，用来观察资金是否继续追逐近期强趋势资产。它不是单一行业，而是把市场里趋势最强的一组股票打包，适合判断市场是否还在偏好强者恒强。",
            ["趋势延续", "资金追涨", "成长风格", "市场风险偏好", "调仓周期", "利率变化"],
            "MTUM 转强说明资金愿意追逐强趋势，风险偏好通常较好；MTUM 转弱则可能意味着动量交易退潮，强势股补跌风险上升。",
            ["是否强于 SPY/QQQ", "强势股是否开始补跌", "市场波动率是否回落", "行业轮动是否扩散"],
        ),
        "QUAL": profile(
            "QUAL 是质量因子 ETF，偏向盈利稳定、资产负债表较强、经营质量较高的公司。它适合观察资金是否从纯粹成长或周期交易，转向更看重盈利确定性。",
            ["盈利质量", "现金流", "资产负债表", "估值溢价", "防御偏好", "财报指引"],
            "QUAL 走强通常代表市场偏好稳健盈利和高质量资产；若走弱，说明资金可能转向更高弹性的周期、成长或投机方向。",
            ["是否强于 SPY", "财报季盈利指引是否稳定", "利率上行时是否抗跌", "防御板块是否同步走强"],
        ),
        "VLUE": profile(
            "VLUE 是价值因子 ETF，偏向低估值股票，适合观察低市盈率、低市净率资产是否重新占优。它更像风格温度计：当 VLUE 转强，说明资金可能从高估值成长股切向便宜资产。",
            ["低估值股票", "成长/价值切换", "利率方向", "金融与周期股", "盈利修复", "市场广度"],
            "VLUE 上涨并跑赢 QQQ，通常说明价值风格回暖；若持续走弱，代表市场仍不愿意给低估值资产重估，便宜可能继续便宜。",
            ["VLUE/QQQ 是否转强", "金融与工业是否企稳", "收益率是否支持价值风格", "低估值板块盈利是否上修"],
        ),
        "USMV": profile(
            "USMV 是低波动因子 ETF，偏向历史波动较低、回撤较小的股票。它适合观察资金是否转向防御和低回撤资产，尤其在市场不确定性上升时很有参考价值。",
            ["防御资金", "低回撤资产", "波动率", "公用事业/消费", "风险偏好", "利率环境"],
            "USMV 走强通常说明资金偏保守，市场更看重稳定性；若高 beta 资产上涨而 USMV 落后，则代表风险偏好正在恢复。",
            ["是否强于 SPY", "VIX 是否抬升", "防御板块是否同步走强", "高 beta 资产是否继续承压"],
        ),
        "VIXCLS": profile(
            "VIXCLS 是 CBOE VIX 指数，衡量标普500期权隐含波动率，是美股恐慌温度计。它不是可交易 ETF，本身不适合当普通资产抄底，而是用来判断市场是否进入恐慌、恐慌是否缓和。",
            ["标普500期权", "恐慌情绪", "对冲需求", "市场波动", "流动性", "风险偏好"],
            "VIX 快速上升通常意味着避险和对冲需求升温，股票承压概率更高；VIX 从高位回落，常见于恐慌缓和和风险资产修复窗口。",
            ["是否冲高后回落", "SPY 是否止跌", "信用利差是否同步缓和", "恐慌是否扩散到小盘和科技股"],
        ),
        "VXNCLS": profile(
            "VXNCLS 是纳指100波动率指数，反映科技和成长股期权隐含波动率。它能帮助判断 QQQ、半导体、AI 龙头的恐慌程度，而不是普通价格标的。",
            ["纳指100期权", "科技股波动", "成长股估值", "利率预期", "AI 龙头", "风险偏好"],
            "VXN 上升说明科技成长股对冲需求增强，QQQ 和半导体容易承压；高位回落则代表科技股恐慌缓和。",
            ["VXN 是否高位回落", "QQQ 是否企稳", "半导体 ETF 是否止跌", "10年美债收益率是否回落"],
        ),
        "RVXCLS": profile(
            "RVXCLS 是罗素2000波动率指数，用来观察小盘股压力。小盘股更依赖融资环境和经济预期，因此 RVX 对信用压力、流动性收紧更敏感。",
            ["小盘股波动", "融资环境", "信用压力", "经济周期", "银行信贷", "风险偏好"],
            "RVX 上升通常代表小盘股恐慌加剧；RVX 回落并配合 IWM 企稳，才更像风险偏好修复。",
            ["RVX 是否回落", "IWM 是否强于 SPY", "信用利差是否收窄", "银行股是否企稳"],
        ),
        "VXDCLS": profile(
            "VXDCLS 是道琼斯工业指数波动率指标，用来观察蓝筹和传统大盘股的压力。它比 VXN 更偏传统经济和大盘价值方向。",
            ["蓝筹股波动", "传统经济", "盈利稳定性", "避险需求", "道琼斯成分股", "风险偏好"],
            "VXD 上升说明蓝筹股也出现对冲需求，风险可能从成长股扩散到传统大盘；回落则说明系统性压力有所缓和。",
            ["VXD 是否跟随 VIX 回落", "DIA 是否企稳", "传统行业是否止跌", "波动是否仍在扩散"],
        ),
        "GVZCLS": profile(
            "GVZCLS 是黄金 ETF 波动率指数，用来观察黄金交易是否变得拥挤或恐慌。它不是黄金价格，而是黄金期权市场对未来波动的定价。",
            ["黄金期权", "实际利率", "美元", "避险需求", "央行购金", "通胀预期"],
            "GVZ 上升说明黄金波动预期升温，可能来自避险买盘或剧烈回撤；若 GVZ 回落且 GLD 企稳，黄金走势更健康。",
            ["GVZ 是否高位回落", "GLD 是否站回短期均线", "美元是否走弱", "实际利率是否回落"],
        ),
        "OVXCLS": profile(
            "OVXCLS 是原油 ETF 波动率指数，用来观察能源价格冲击和原油期权市场压力。它反映油价不确定性，而不是原油价格本身。",
            ["原油期权", "供需冲击", "地缘事件", "库存变化", "美元", "全球增长"],
            "OVX 上升通常代表油价不确定性增强，能源股和通胀预期可能被扰动；OVX 回落说明能源冲击压力缓和。",
            ["OVX 是否回落", "USO/XLE 是否企稳", "库存数据是否改善", "地缘风险是否降温"],
        ),
        "VXEEMCLS": profile(
            "VXEEMCLS 是新兴市场 ETF 波动率指数，用来观察非美风险资产压力。它对美元走强、全球资金回流美国和中国/新兴市场风险尤其敏感。",
            ["新兴市场波动", "美元指数", "全球资金流", "中国资产", "外债压力", "风险偏好"],
            "VXEEM 上升说明新兴市场风险溢价抬升；高位回落则代表外部压力缓和。",
            ["VXEEM 是否高位回落", "美元是否走弱", "EEM/FXI 是否企稳", "资金是否回流非美市场"],
        ),
        "STLFSI4": profile(
            "STLFSI4 是圣路易斯联储金融压力指数，综合利率、信用、波动率等变量判断金融系统压力。它不是价格标的，而是风险环境指标，适合判断市场压力是否已经从价格波动升级为金融条件紧张。",
            ["信用利差", "利率波动", "市场波动率", "流动性", "融资压力", "系统性风险"],
            "指数上升代表金融压力加大，风险资产抄底容错率下降；指数回落说明压力缓和，更有利于股票、信用债和加密资产修复。",
            ["是否连续回落", "信用利差是否同步收窄", "VIX 是否回落", "HYG 与小盘股是否企稳"],
        ),
        "NFCI": profile(
            "NFCI 是芝加哥联储全国金融条件指数，用来衡量融资环境松紧。数值走高通常代表金融条件收紧，走低代表融资环境更宽松，是判断风险资产能否持续修复的重要背景。",
            ["融资环境", "信用条件", "杠杆", "美元流动性", "利率水平", "银行信贷"],
            "NFCI 上升会压制高估值股票、小盘股和加密资产；NFCI 回落说明资金环境改善，风险资产更容易走出修复行情。",
            ["NFCI 是否连续回落", "信用利差是否收窄", "美元流动性是否改善", "风险资产是否同步转强"],
        ),
        "VXX": profile(
            "VXX 是 VIX 短期期货 ETN，是可交易的波动率期货代理，不等于 VIX 指数本身。它更适合观察短期恐慌交易是否拥挤，长期持有会受到期货展期损耗影响。",
            ["VIX期货", "市场恐慌", "期限结构", "对冲需求", "流动性", "风险偏好"],
            "VXX 上涨多代表短期恐慌升温；VXX 从高位回落通常意味着恐慌交易退潮，但不能简单等同于股票一定见底。",
            ["VIX 是否同步回落", "VXX 是否高位放量后回落", "SPY 是否止跌", "信用压力是否缓和"],
        ),
    }
    if symbol in by_symbol:
        return by_symbol[symbol]

    if asset.get("source") == "fred" or "宏观" in category or category in ("恐慌指数", "跨资产波动率", "金融压力"):
        if "利率" in category:
            return profile(
                f"{name} 是利率环境指标，用来判断资金成本、估值压力和债券价格方向。它的变化会传导到成长股、黄金、美元、房地产和长期债券。",
                ["美联储政策", "通胀预期", "经济增长", "财政供给", "实际利率", "避险需求"],
                "利率上行通常压制债券价格和高估值资产；利率回落则有利于久期资产、黄金和部分成长股估值修复。",
                ["是否连续上行或下行", "通胀和就业数据是否配合", "美元是否同步变化", "TLT/QQQ/GLD 是否响应"],
            )
        if "通胀" in category:
            return profile(
                f"{name} 是通胀相关指标，用来观察市场对未来物价压力和实际购买力变化的判断。它会影响美联储政策、实际利率、黄金和债券表现。",
                ["能源价格", "工资增长", "住房通胀", "供应链", "通胀预期", "美联储政策"],
                "通胀压力上升可能推迟降息并压制债券；通胀降温通常有利于估值修复，但若伴随衰退风险也会压制周期资产。",
                ["是否连续降温", "实际利率是否回落", "黄金是否获得支撑", "债券 ETF 是否企稳"],
            )
        if "信用" in category:
            return profile(
                f"{name} 是信用风险指标，用来观察企业融资压力和市场对违约风险的补偿要求。它比股指更早暴露风险偏好恶化。",
                ["信用利差", "违约预期", "银行信贷", "经济周期", "流动性", "风险偏好"],
                "信用压力扩大通常压制小盘股、高收益债和高 beta 资产；信用压力缓和则说明风险资产修复环境改善。",
                ["信用利差是否收窄", "HYG 是否企稳", "IWM 是否止跌", "银行股是否同步改善"],
            )
        if "就业" in category:
            return profile(
                f"{name} 是就业周期指标，用来判断经济韧性和美联储政策空间。就业过热会支撑高利率，就业快速恶化则可能转化为衰退风险。",
                ["就业数据", "工资增速", "消费需求", "企业裁员", "美联储政策", "经济周期"],
                "就业温和降温有利于降息预期；若恶化过快，风险资产可能从降息交易切换为衰退交易。",
                ["是否连续恶化", "初请失业金是否同步上升", "信用利差是否扩大", "股指是否对坏消息敏感"],
            )
        if "流动性" in category:
            return profile(
                f"{name} 是流动性背景指标，用来观察货币供应和资金环境。它不会直接给出买卖点，但会影响风险资产估值扩张或收缩的土壤。",
                ["货币供应", "银行信贷", "美元流动性", "美联储资产负债表", "风险偏好", "通胀"],
                "流动性改善通常有利于股票和加密资产估值修复；流动性收缩则会放大高估值和高杠杆资产压力。",
                ["是否连续改善", "BTC/QQQ 是否同步转强", "美元是否走弱", "信用压力是否缓和"],
            )
        return profile(
            f"{name} 是风险环境指标，主要用来解释利率、通胀、信用、波动率或金融条件变化。它不是普通买卖标的，更适合作为其他资产抄底与否的背景过滤器。",
            ["美联储政策", "通胀", "信用环境", "美元流动性", "市场波动", "风险偏好"],
            "该指标走强或走弱本身不是交易结论，关键是它是否正在改变股票、债券、黄金、美元和加密资产的估值环境。",
            ["是否连续两到三期同向变化", "是否带动美元、收益率或信用利差同步变化", "相关 ETF 是否出现确认性走势"],
        )

    if category == "加密货币":
        chain_focus = {
            "BTC": "比特币是加密市场的核心流动性锚，也常被当作美元流动性和风险偏好的高 beta 表达。",
            "ETH": "以太坊是智能合约生态核心资产，价格反映链上应用、质押收益、Layer2 生态和加密风险偏好。",
            "SOL": "Solana 代表高性能公链方向，价格更敏感于链上交易活跃度、生态应用增长和山寨币风险偏好。",
            "BNB": "BNB 与交易所生态、链上应用和加密市场活跃度相关，也会受到监管和平台风险影响。",
            "XRP": "XRP 更偏支付网络和监管叙事资产，价格经常受法律进展、交易所流动性和加密风险偏好影响。",
            "DOGE": "DOGE 是高情绪属性的 meme 资产，更多反映投机热度、社交媒体叙事和加密市场风险偏好。",
            "ADA": "Cardano 是权益证明公链资产，价格反映开发进展、生态活跃度和市场对公链长期叙事的信心。",
            "LINK": "Chainlink 是预言机网络代表资产，价格反映 DeFi 基础设施需求和链上数据服务采用度。",
            "AVAX": "Avalanche 是智能合约公链资产，价格受生态活跃度、子网叙事和山寨币资金轮动影响。",
            "DOT": "Polkadot 是跨链生态资产，价格反映跨链基础设施叙事、开发活跃度和加密风险偏好。",
        }.get(symbol, f"{name} 是加密资产，价格同时受到项目生态、BTC 方向、杠杆清算、监管消息和美元流动性影响。")
        return profile(
            chain_focus,
            ["BTC 与 ETH 方向", "链上活跃度", "交易所流动性", "监管消息", "美元流动性", "风险偏好"],
            "上涨通常代表风险偏好和链上叙事改善；下跌常见于去杠杆、流动性收缩、监管压力或项目预期降温。",
            ["是否跟随 BTC 企稳", "是否重新站回 MA20", "成交量是否放大但价格不再破低", "RSI 是否修复到 30 以上"],
        )
    if "贵金属" in category:
        return profile(
            f"{name} 代表贵金属价格暴露，常用于观察实际利率、美元、避险需求和通胀预期。黄金更偏避险和实际利率，白银还带有工业周期属性。",
            ["实际利率", "美元指数", "通胀预期", "避险需求", "央行购金", "ETF 资金流"],
            "上涨通常意味着美元或实际利率压力缓和，也可能来自避险需求；下跌多与美元走强、利率上行或避险需求退潮有关。",
            ["10年美债收益率是否回落", "美元是否走弱", "价格是否站回 MA20", "黄金与白银是否同步企稳"],
        )
    if "债券" in category:
        duration = "长期债" if symbol == "TLT" else "中短久期债券" if symbol in ("SHY", "IEF") else "债券资产"
        return profile(
            f"{name} 代表{duration}暴露，价格与利率方向高度相关。久期越长，对收益率变化越敏感；短久期更偏现金替代和利率预期观察。",
            ["美债收益率", "降息预期", "信用利差", "通胀数据", "经济放缓预期", "避险需求"],
            "上涨通常来自利率下行、降息预期升温或信用风险缓和；下跌常见于利率上行、通胀粘性或流动性压力扩大。",
            ["收益率是否停止上行", "信用利差是否收窄", "通胀数据是否降温", "价格是否从低位缩量企稳"],
        )
    if "能源" in category or "材料" in category or "商品" in category:
        return profile(
            f"{name} 代表周期商品或资源行业暴露，受供需、美元、全球增长和地缘事件影响较大。它适合判断商品周期是否见底，而不是只看单日价格波动。",
            ["全球需求", "美元", "库存与供给", "地缘事件", "中国需求", "行业资本开支"],
            "上涨通常反映需求改善、供给收缩或通胀交易；下跌可能说明需求放缓、库存压力上升或美元压力增强。",
            ["商品价格是否止跌", "美元是否回落", "行业 ETF 是否强于大盘", "成交量是否从恐慌转为收敛"],
        )
    if "风格因子" in category:
        return profile(
            f"{name} 是风格因子 ETF，用来观察市场偏好正在流向哪类股票。它的意义不是单个行业涨跌，而是帮助判断资金偏好价值、成长、动量、质量还是低波动防御。",
            ["风格轮动", "估值偏好", "利率变化", "市场广度", "资金流向", "风险偏好"],
            "上涨并跑赢 SPY/QQQ，说明该风格正在获得资金认可；持续落后则代表该风格暂时不是市场主线。",
            ["是否相对 SPY 转强", "同类因子是否同步改善", "利率环境是否配合", "行业分布是否支持该风格"],
        )
    if "全球市场" in category or "中国" in category:
        return profile(
            f"{name} 代表特定国家、地区或非美市场风险资产。它适合观察全球资金是否从美国流向海外，以及美元、政策和本地经济预期是否改善。",
            ["美元指数", "本地政策", "全球资金流", "经济增长", "外资风险偏好", "地缘风险"],
            "上涨通常说明海外市场风险偏好改善或本地政策预期转强；下跌可能来自美元走强、外资流出、增长放缓或地缘风险。",
            ["是否强于 SPY/EEM", "美元是否走弱", "本地政策预期是否改善", "成交量是否从恐慌转为稳定"],
        )
    if "股票指数" in category:
        return profile(
            f"{name} 是核心股票指数或指数 ETF，用来观察对应市场的大盘风险偏好。它通常是其他行业、风格和个股信号的基准。",
            ["盈利预期", "利率环境", "估值水平", "资金流向", "市场广度", "宏观风险"],
            "上涨代表市场愿意提高风险资产估值；下跌说明盈利、利率或风险偏好正在施压，其他高 beta 品种通常也会受影响。",
            ["是否站回 MA20", "市场广度是否改善", "VIX 是否回落", "行业 ETF 是否同步企稳"],
        )
    if any(key in category for key in ("科技", "金融", "医疗", "消费", "工业", "军工", "房地产", "公用事业")):
        return profile(
            f"{name} 是 {category} 方向的行业 ETF 或代表品种，适合观察该板块资金流向、盈利预期和相对大盘强弱。行业信号要结合龙头股和宏观环境一起看。",
            ["行业景气度", "盈利预期", "利率环境", "政策变化", "资金轮动", "大盘风险偏好"],
            "上涨通常表示资金重新定价该行业的盈利或估值；下跌可能来自需求放缓、政策压力、估值压缩或市场风格切换。",
            ["是否重新站回 MA20", "是否相对 SPY/QQQ 转强", "行业龙头是否同步企稳", "下跌时成交量是否收敛"],
        )
    if "ETF" in name or len(symbol) <= 4:
        is_etf = "ETF" in name or symbol in ("SPY", "QQQ", "DIA", "IWM", "EEM", "FXI", "KWEB")
        kind = "ETF/指数代理" if is_etf else "代表性个股"
        focus = "板块整体资金流和相对强弱" if is_etf else "公司盈利预期、竞争格局和估值变化"
        return profile(
            f"{name} 是 {category} 方向的{kind}，核心用途是观察{focus}。它需要和同类资产、基准指数以及宏观环境一起判断，避免只因为跌得多就误判为机会。",
            ["行业景气度", "盈利预期", "利率环境", "资金风格", "政策变化", "大盘风险偏好"],
            "上涨通常表示资金重新定价该方向；下跌可能来自盈利预期下修、估值压缩、政策压力或市场风格切换。",
            ["是否重新站回 MA20", "是否相对 SPY/QQQ 转强", "同类资产是否同步企稳", "下跌时成交量是否收敛"],
        )
    return profile(
        f"{name} 是 {category} 方向的监控品种，用来补充观察跨资产环境和资金轮动。它的价值在于和同类品种、基准指数、宏观指标一起形成交叉验证。",
        ["市场风险偏好", "行业景气度", "利率", "美元", "资金流向", "相对强弱"],
        "价格变化反映市场对该方向的风险和修复预期；单独上涨或下跌不构成结论，需要结合相对强弱和宏观环境确认。",
        ["是否止跌", "是否放量修复", "是否相对基准转强", "宏观环境是否配合"],
    )
