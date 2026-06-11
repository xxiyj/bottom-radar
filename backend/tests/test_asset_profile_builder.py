from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = ROOT / "backend" / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.append(str(SCRIPT_DIR))

from build_asset_profiles import build_profiles, urls_for_asset  # noqa: E402


def test_profile_builder_outputs_stable_shape_when_fetch_succeeds():
    assets = [
        {"id": "qqq", "symbol": "QQQ", "name": "纳斯达克100 ETF", "category": "股票指数", "source": "stooq", "source_id": "QQQ"}
    ]

    profiles = build_profiles(assets, fetcher=lambda _url: "<html><title>QQQ ETF</title><meta name='description' content='Official product page'></html>")

    assert set(profiles) == {"QQQ"}
    assert profiles["QQQ"]["description"]
    assert len(profiles["QQQ"]["drivers"]) <= 6
    assert "已抓取" in profiles["QQQ"]["source_notes"]
    assert profiles["QQQ"]["updated_at"]


def test_profile_builder_does_not_abort_when_fetch_fails():
    assets = [
        {"id": "vix", "symbol": "VIXCLS", "name": "CBOE VIX 恐慌指数", "category": "恐慌指数", "source": "fred", "source_id": "VIXCLS"}
    ]

    def fail(_url):
        raise TimeoutError("network down")

    profiles = build_profiles(assets, fetcher=fail)

    assert profiles["VIXCLS"]["description"]
    assert "未抓取" in profiles["VIXCLS"]["source_notes"]
    assert "普通买卖标的" in profiles["VIXCLS"]["description"]


def test_urls_for_fred_asset_defaults_to_fred_series_page():
    asset = {"id": "custom", "symbol": "DUMMY", "name": "测试宏观", "category": "宏观利率", "source": "fred", "source_id": "DUMMY"}

    assert urls_for_asset(asset) == ["https://fred.stlouisfed.org/series/DUMMY"]
