from app.market_data import (
    fetch_alpha_vantage,
    fetch_asset_history,
    fetch_polygon,
    fetch_treasury_yield,
    fetch_tiingo,
    fetchers_for_asset,
    fetch_finnhub,
    fetch_fmp,
    fetch_marketstack,
    parse_treasury_yield_xml,
    fetch_twelvedata,
    fetch_yahoo_chart,
)
from app.config import AppConfig


def config(**kwargs):
    defaults = dict(
        refresh_interval_minutes=30,
        history_days=730,
        ai_enabled=True,
        thresholds={},
        assets=[],
        alpha_vantage_api_key="",
        alpha_vantage_api_keys=[],
        fred_api_key="",
        coingecko_api_key="",
        marketstack_api_keys=["mk"],
        eodhd_api_keys=[],
        twelvedata_api_keys=["td"],
        finnhub_api_keys=["fh"],
        fmp_api_keys=["fmp"],
        tiingo_api_keys=["tiingo"],
        polygon_api_keys=["polygon"],
    )
    defaults.update(kwargs)
    return AppConfig(**defaults)


def asset():
    return {"id": "qqq", "symbol": "QQQ", "name": "纳斯达克100 ETF", "category": "股票指数", "source": "alpha_vantage", "source_id": "QQQ"}


def test_twelvedata_parser(monkeypatch):
    monkeypatch.setattr("app.market_data.get_json", lambda url: {"values": [{"datetime": "2026-01-02", "close": "100.5", "volume": "123"}]})

    rows = fetch_twelvedata(asset(), config())

    assert rows[0]["price"] == 100.5
    assert rows[0]["source"] == "twelvedata"


def test_marketstack_parser(monkeypatch):
    monkeypatch.setattr("app.market_data.get_json", lambda url: {"data": [{"date": "2026-01-02T00:00:00+0000", "close": 101.5, "volume": 456}]})

    rows = fetch_marketstack(asset(), config())

    assert rows[0]["price"] == 101.5
    assert rows[0]["source"] == "marketstack"


def test_fmp_parser(monkeypatch):
    monkeypatch.setattr("app.market_data.get_json", lambda url: {"historical": [{"date": "2026-01-02", "close": 102.5, "volume": 789}]})

    rows = fetch_fmp(asset(), config())

    assert rows[0]["price"] == 102.5
    assert rows[0]["source"] == "fmp"


def test_finnhub_parser(monkeypatch):
    monkeypatch.setattr("app.market_data.get_json", lambda url: {"s": "ok", "t": [1767312000], "c": [103.5], "v": [111]})

    rows = fetch_finnhub(asset(), config())

    assert rows[0]["price"] == 103.5
    assert rows[0]["source"] == "finnhub"


def test_yahoo_chart_parser(monkeypatch):
    payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [1767312000, 1767398400],
                    "indicators": {
                        "quote": [{"close": [100.0, 101.0], "volume": [1000, 2000]}],
                        "adjclose": [{"adjclose": [99.5, 100.5]}],
                    },
                }
            ],
            "error": None,
        }
    }
    monkeypatch.setattr("app.market_data.get_json", lambda url, headers=None: payload)

    rows = fetch_yahoo_chart(asset(), config(), window_days=10)

    assert rows[-1]["price"] == 100.5
    assert rows[-1]["volume"] == 2000
    assert rows[-1]["source"] == "yahoo"


def test_tiingo_parser(monkeypatch):
    payload = [
        {"date": "2026-01-02T00:00:00.000Z", "close": 101.0, "adjClose": 100.25, "volume": 1234},
        {"date": "2026-01-03T00:00:00.000Z", "close": 102.0, "adjClose": None, "volume": 2345},
    ]
    monkeypatch.setattr("app.market_data.get_json", lambda url: payload)

    rows = fetch_tiingo(asset(), config(), window_days=10)

    assert rows[0]["price"] == 100.25
    assert rows[-1]["price"] == 102.0
    assert rows[-1]["source"] == "tiingo"


def test_polygon_parser(monkeypatch):
    payload = {"status": "OK", "results": [{"t": 1767312000000, "c": 103.5, "v": 4567}]}
    monkeypatch.setattr("app.market_data.get_json", lambda url: payload)

    rows = fetch_polygon(asset(), config(), window_days=10)

    assert rows[0]["price"] == 103.5
    assert rows[0]["volume"] == 4567
    assert rows[0]["source"] == "polygon"


def test_treasury_yield_parser():
    payload = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices" xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata" xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <content type="application/xml">
      <m:properties>
        <d:NEW_DATE m:type="Edm.DateTime">2026-06-08T00:00:00</d:NEW_DATE>
        <d:BC_2YEAR m:type="Edm.Double">4.12</d:BC_2YEAR>
        <d:BC_10YEAR m:type="Edm.Double">4.55</d:BC_10YEAR>
      </m:properties>
    </content>
  </entry>
</feed>"""

    dgs10_rows = parse_treasury_yield_xml(payload, "DGS10")
    curve_rows = parse_treasury_yield_xml(payload, "T10Y2Y")

    assert dgs10_rows[0]["price"] == 4.55
    assert dgs10_rows[0]["source"] == "treasury"
    assert curve_rows[0]["price"] == 0.43


def test_treasury_yield_fetcher(monkeypatch):
    payload = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices" xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata" xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <content type="application/xml">
      <m:properties>
        <d:NEW_DATE m:type="Edm.DateTime">2026-06-08T00:00:00</d:NEW_DATE>
        <d:BC_2YEAR m:type="Edm.Double">4.12</d:BC_2YEAR>
        <d:BC_10YEAR m:type="Edm.Double">4.55</d:BC_10YEAR>
      </m:properties>
    </content>
  </entry>
</feed>"""
    monkeypatch.setattr("app.market_data.get_treasury_yield_xml", lambda year: payload)

    rows = fetch_treasury_yield({"id": "ten_year_yield", "source_id": "DGS10"}, config(), window_days=10)

    assert rows[0]["price"] == 4.55
    assert rows[0]["source"] == "treasury"


def test_alpha_vantage_fallback_receives_config(monkeypatch):
    calls = []

    def fake_json(url):
        calls.append(url)
        if len(calls) == 1:
            return {"Note": "rate limited"}
        return {"Time Series (Daily)": {"2026-01-02": {"4. close": "104.5", "5. volume": "222"}}}

    monkeypatch.setattr("app.market_data.get_json", fake_json)

    rows = fetch_alpha_vantage(asset(), config(alpha_vantage_api_keys=["bad", "good"], history_days=730))

    assert len(calls) == 2
    assert "outputsize=full" in calls[1]
    assert rows[0]["price"] == 104.5
    assert rows[0]["source"] == "alpha_vantage"


def test_new_crypto_assets_use_binance_mapping(monkeypatch):
    seen = []

    def fake_json(url, headers=None, timeout=12):
        seen.append(url)
        return [[1767312000000, "0", "0", "0", "15.5", "123"]]

    monkeypatch.setattr("app.market_data.get_json", fake_json)
    link = {"id": "link", "symbol": "LINK", "name": "Chainlink 预言机网络", "category": "加密货币", "source": "binance", "source_id": "chainlink"}

    result = fetch_asset_history(link, config())

    assert result.mode == "live"
    assert result.health["source"] == "binance"
    assert "LINKUSDT" in seen[0]
    assert result.rows[0]["price"] == 15.5


def test_crypto_fallback_excludes_coingecko():
    link = {"id": "link", "symbol": "LINK", "name": "Chainlink 预言机网络", "category": "加密货币", "source": "binance", "source_id": "chainlink"}

    sources = [name for name, _ in fetchers_for_asset(link)]

    assert sources == ["binance", "coinbase"]


def test_traditional_asset_fallback_excludes_alpha_vantage():
    sources = [name for name, _ in fetchers_for_asset(asset())]

    assert sources == ["stooq", "yahoo", "tiingo", "polygon", "marketstack", "twelvedata", "eodhd", "fmp", "finnhub"]


def test_cached_traditional_asset_uses_free_sources_before_cache():
    sources = [name for name, _ in fetchers_for_asset(asset(), has_real_cache=True)]

    assert sources == ["stooq", "yahoo", "tiingo"]


def test_treasury_yields_use_treasury_before_fred():
    asset = {"id": "ten_year_yield", "symbol": "DGS10", "source": "fred", "source_id": "DGS10"}

    sources = [name for name, _ in fetchers_for_asset(asset)]

    assert sources == ["treasury", "fred"]


def test_non_treasury_fred_asset_stays_fred_only():
    asset = {"id": "cpi", "symbol": "CPIAUCSL", "source": "fred", "source_id": "CPIAUCSL"}

    sources = [name for name, _ in fetchers_for_asset(asset)]

    assert sources == ["fred"]
