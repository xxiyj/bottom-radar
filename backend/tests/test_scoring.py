from datetime import datetime, timedelta, timezone

from app.scoring import load_asset_profiles, research_profile, score_asset


def make_prices(values, volumes=None):
    volumes = volumes or [1_000_000] * len(values)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        {
            "ts": (start + timedelta(days=i)).isoformat(),
            "price": value,
            "volume": volumes[i],
            "source": "test",
        }
        for i, value in enumerate(values)
    ]


def asset():
    return {"id": "x", "symbol": "X", "name": "测试资产", "category": "crypto"}


def test_crash_signal_scores_large_selloff():
    values = [100 + i * 0.4 for i in range(80)] + [118, 115, 108, 96, 88, 82, 80]
    volumes = [1_000_000] * 80 + [2_600_000] * 7

    snapshot = score_asset(asset(), make_prices(values, volumes), {"crash_score": 50})

    assert snapshot["scores"]["crash"] >= 50
    assert snapshot["scores"]["crash"] < 100
    assert any(signal["signal_type"] == "crash" for signal in snapshot["signals"])


def test_undervalued_signal_scores_low_percentile_drawdown():
    values = [100 + i for i in range(60)] + [155, 148, 140, 132, 124, 116, 108, 100, 92, 86, 82, 80, 79, 78, 77]

    snapshot = score_asset(asset(), make_prices(values), {"undervalued_score": 45})

    assert snapshot["scores"]["undervalued"] >= 45
    assert any(signal["signal_type"] == "undervalued" for signal in snapshot["signals"])


def test_stabilizing_signal_after_drop_with_positive_day():
    values = [120 - i * 0.7 for i in range(70)] + [70, 68, 67, 66, 66.5, 67.5]

    snapshot = score_asset(asset(), make_prices(values), {"stabilizing_score": 35})

    assert snapshot["scores"]["stabilizing"] >= 35
    assert any(signal["signal_type"] == "stabilizing" for signal in snapshot["signals"])


def test_macro_and_relative_weakness_reduce_candidate_score():
    values = [100 + i for i in range(60)] + [155, 148, 140, 132, 124, 116, 108, 100, 92, 86, 82, 80, 79, 78, 77]
    benchmark = [100 + i * 0.8 for i in range(len(values))]
    strong_context = {
        "benchmark_values": benchmark,
        "benchmark_symbol": "SPY",
        "macro": {
            "ten_year_yield_change_30d": -0.2,
            "dollar_change_30d": -2,
            "credit_spread_change_30d": -0.2,
        },
        "data_quality": {"status": "ok", "source": "test"},
    }
    weak_context = {
        "benchmark_values": benchmark,
        "benchmark_symbol": "SPY",
        "macro": {
            "ten_year_yield_change_30d": 0.3,
            "dollar_change_30d": 2,
            "credit_spread_change_30d": 0.35,
        },
        "data_quality": {"status": "demo", "source": "demo"},
    }

    strong = score_asset(asset(), make_prices(values), {"undervalued_score": 45}, strong_context)
    weak = score_asset(asset(), make_prices(values), {"undervalued_score": 45}, weak_context)

    assert strong["scores"]["candidate"] > weak["scores"]["candidate"]
    assert weak["scores"]["contrarian_risk"] > strong["scores"]["contrarian_risk"]


def test_research_profile_has_specific_factor_and_stress_text():
    cases = [
        ({"symbol": "VLUE", "name": "价值因子 ETF", "category": "风格因子"}, ["低估值", "价值"]),
        ({"symbol": "MTUM", "name": "动量因子 ETF", "category": "风格因子"}, ["动量", "强趋势"]),
        ({"symbol": "USMV", "name": "低波动因子 ETF", "category": "风格因子"}, ["低波动", "防御"]),
        ({"symbol": "VIXCLS", "name": "VIX 恐慌指数", "category": "恐慌指数", "source": "fred"}, ["恐慌", "不是可交易"]),
        ({"symbol": "STLFSI4", "name": "圣路易斯联储金融压力指数", "category": "金融压力", "source": "fred"}, ["金融压力", "不是价格标的"]),
    ]

    for asset_data, expected_terms in cases:
        profile = research_profile(asset_data)
        text = " ".join(
            [
                profile["description"],
                profile["price_impact"],
                " ".join(profile["drivers"]),
                " ".join(profile["watch"]),
            ]
        )
        assert "????" not in text
        for term in expected_terms:
            assert term in text


def test_asset_profile_library_covers_current_assets_and_stays_clean():
    from app.config import load_config

    load_asset_profiles.cache_clear()
    profiles = load_asset_profiles()
    config = load_config()
    symbols = {asset["symbol"] for asset in config.assets}

    assert symbols.issubset(set(profiles))
    for symbol in symbols:
        item = profiles[symbol]
        description = item["description"]
        assert 40 <= len(description) <= 220
        assert "????" not in description
        assert "\ufffd" not in description
        assert len(item["drivers"]) <= 6
        assert item.get("source_notes")
        assert item.get("updated_at")


def test_asset_profile_library_overrides_template_description():
    load_asset_profiles.cache_clear()

    profile = research_profile({"id": "gold", "symbol": "GLD", "name": "黄金 ETF", "category": "贵金属", "source": "stooq"})

    assert "全球规模较大的黄金 ETF" in profile["description"]
    assert "实际利率" in profile["drivers"]
    assert "代表性品种" not in profile["description"]
