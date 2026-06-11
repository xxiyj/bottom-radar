import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import date
from html import unescape
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List


ROOT = Path(__file__).resolve().parents[2]
APP_DIR = ROOT / "backend" / "app"
DEFAULT_OUTPUT = APP_DIR / "asset_profiles.draft.json"
CONFIG_PATH = ROOT / "config.json"
EXAMPLE_CONFIG_PATH = ROOT / "config.example.json"


OFFICIAL_URLS = {
    "BTC": ["https://bitcoin.org/en/"],
    "ETH": ["https://ethereum.org/en/what-is-ethereum/"],
    "SOL": ["https://solana.com/"],
    "BNB": ["https://www.bnbchain.org/en"],
    "XRP": ["https://xrpl.org/"],
    "DOGE": ["https://dogecoin.com/"],
    "ADA": ["https://cardano.org/"],
    "LINK": ["https://chain.link/"],
    "AVAX": ["https://www.avax.network/"],
    "DOT": ["https://polkadot.com/"],
    "GLD": ["https://www.ssga.com/us/en/intermediary/etfs/spdr-gold-shares-gld"],
    "SLV": ["https://www.ishares.com/us/products/239855/ishares-silver-trust-fund"],
    "CPER": ["https://www.uscfinvestments.com/holdings/cper"],
    "USO": ["https://www.uscfinvestments.com/holdings/uso"],
    "XLE": ["https://www.ssga.com/us/en/intermediary/etfs/the-energy-select-sector-spdr-fund-xle"],
    "XLK": ["https://www.ssga.com/us/en/intermediary/etfs/the-technology-select-sector-spdr-fund-xlk"],
    "XLF": ["https://www.ssga.com/us/en/intermediary/etfs/the-financial-select-sector-spdr-fund-xlf"],
    "XLV": ["https://www.ssga.com/us/en/intermediary/etfs/the-health-care-select-sector-spdr-fund-xlv"],
    "XLI": ["https://www.ssga.com/us/en/intermediary/etfs/the-industrial-select-sector-spdr-fund-xli"],
    "XLB": ["https://www.ssga.com/us/en/intermediary/etfs/the-materials-select-sector-spdr-fund-xlb"],
    "XLRE": ["https://www.ssga.com/us/en/intermediary/etfs/the-real-estate-select-sector-spdr-fund-xlre"],
    "XLU": ["https://www.ssga.com/us/en/intermediary/etfs/the-utilities-select-sector-spdr-fund-xlu"],
    "XLY": ["https://www.ssga.com/us/en/intermediary/etfs/the-consumer-discretionary-select-sector-spdr-fund-xly"],
    "XLP": ["https://www.ssga.com/us/en/intermediary/etfs/the-consumer-staples-select-sector-spdr-fund-xlp"],
    "SPY": ["https://www.ssga.com/us/en/intermediary/etfs/spdr-sp-500-etf-trust-spy"],
    "DIA": ["https://www.ssga.com/us/en/intermediary/etfs/spdr-dow-jones-industrial-average-etf-trust-dia"],
    "QQQ": ["https://www.invesco.com/qqq-etf/en/home.html"],
    "RSP": ["https://www.invesco.com/us/financial-products/etfs/product-detail?audienceType=Investor&ticker=RSP"],
    "ICLN": ["https://www.ishares.com/us/products/239738/ishares-global-clean-energy-etf"],
    "IWM": ["https://www.ishares.com/us/products/239710/ishares-russell-2000-etf"],
    "EWH": ["https://www.ishares.com/us/products/239621/ishares-msci-hong-kong-etf"],
    "FXI": ["https://www.ishares.com/us/products/239536/ishares-china-largecap-etf"],
    "EEM": ["https://www.ishares.com/us/products/239637/ishares-msci-emerging-markets-etf"],
    "TLT": ["https://www.ishares.com/us/products/239454/ishares-20-year-treasury-bond-etf"],
    "LQD": ["https://www.ishares.com/us/products/239566/ishares-iboxx-investment-grade-corporate-bond-etf"],
    "HYG": ["https://www.ishares.com/us/products/239565/ishares-iboxx-high-yield-corporate-bond-etf"],
    "TIP": ["https://www.ishares.com/us/products/239467/ishares-tips-bond-etf"],
    "SHY": ["https://www.ishares.com/us/products/239452/ishares-13-year-treasury-bond-etf"],
    "IEF": ["https://www.ishares.com/us/products/239456/ishares-710-year-treasury-bond-etf"],
    "KBE": ["https://www.ssga.com/us/en/intermediary/etfs/spdr-sp-bank-etf-kbe"],
    "XBI": ["https://www.ssga.com/us/en/intermediary/etfs/spdr-sp-biotech-etf-xbi"],
    "ITA": ["https://www.ishares.com/us/products/239502/ishares-us-aerospace-defense-etf"],
    "IGV": ["https://www.ishares.com/us/products/239771/ishares-expanded-techsoftware-sector-etf"],
    "MTUM": ["https://www.ishares.com/us/products/251614/ishares-msci-usa-momentum-factor-etf"],
    "QUAL": ["https://www.ishares.com/us/products/256101/ishares-msci-usa-quality-factor-etf"],
    "VLUE": ["https://www.ishares.com/us/products/251616/ishares-msci-usa-value-factor-etf"],
    "USMV": ["https://www.ishares.com/us/products/239695/ishares-msci-usa-min-vol-factor-etf"],
    "BOTZ": ["https://www.globalxetfs.com/funds/botz/"],
    "DBA": ["https://www.invesco.com/us/financial-products/etfs/product-detail?audienceType=Investor&ticker=DBA"],
    "UNG": ["https://www.uscfinvestments.com/holdings/ung"],
    "URA": ["https://www.globalxetfs.com/funds/ura/"],
    "GDX": ["https://www.vaneck.com/us/en/investments/gold-miners-etf-gdx/"],
    "GDXJ": ["https://www.vaneck.com/us/en/investments/junior-gold-miners-etf-gdxj/"],
    "EWJ": ["https://www.ishares.com/us/products/239665/ishares-msci-japan-etf"],
    "EWZ": ["https://www.ishares.com/us/products/239612/ishares-msci-brazil-etf"],
    "INDA": ["https://www.ishares.com/us/products/239659/ishares-msci-india-etf"],
    "EWY": ["https://www.ishares.com/us/products/239681/ishares-msci-south-korea-etf"],
    "EWT": ["https://www.ishares.com/us/products/239686/ishares-msci-taiwan-etf"],
    "VGK": ["https://investor.vanguard.com/investment-products/etfs/profile/vgk"],
    "EWU": ["https://www.ishares.com/us/products/239690/ishares-msci-united-kingdom-etf"],
    "VIXCLS": ["https://fred.stlouisfed.org/series/VIXCLS", "https://www.cboe.com/tradable_products/vix/"],
    "VXNCLS": ["https://fred.stlouisfed.org/series/VXNCLS"],
    "RVXCLS": ["https://fred.stlouisfed.org/series/RVXCLS"],
    "VXDCLS": ["https://fred.stlouisfed.org/series/VXDCLS"],
    "GVZCLS": ["https://fred.stlouisfed.org/series/GVZCLS"],
    "OVXCLS": ["https://fred.stlouisfed.org/series/OVXCLS"],
    "VXEEMCLS": ["https://fred.stlouisfed.org/series/VXEEMCLS"],
    "STLFSI4": ["https://fred.stlouisfed.org/series/STLFSI4"],
    "NFCI": ["https://fred.stlouisfed.org/series/NFCI"],
    "FEDFUNDS": ["https://fred.stlouisfed.org/series/FEDFUNDS"],
    "DGS10": ["https://fred.stlouisfed.org/series/DGS10"],
    "DGS2": ["https://fred.stlouisfed.org/series/DGS2"],
    "T10Y2Y": ["https://fred.stlouisfed.org/series/T10Y2Y"],
    "T10YIE": ["https://fred.stlouisfed.org/series/T10YIE"],
    "M2SL": ["https://fred.stlouisfed.org/series/M2SL"],
    "CPIAUCSL": ["https://fred.stlouisfed.org/series/CPIAUCSL"],
    "UNRATE": ["https://fred.stlouisfed.org/series/UNRATE"],
    "BAMLH0A0HYM2": ["https://fred.stlouisfed.org/series/BAMLH0A0HYM2"],
}


def load_assets() -> List[Dict[str, Any]]:
    path = CONFIG_PATH if CONFIG_PATH.exists() else EXAMPLE_CONFIG_PATH
    return json.loads(path.read_text(encoding="utf-8")).get("assets", [])


def fetch_url(url: str, timeout: int = 12) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 asset-profile-builder"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="ignore")


def clean_text(text: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def extract_reference_text(html: str) -> str:
    meta = re.findall(r'<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]+content=["\']([^"\']+)["\']', html, flags=re.I)
    title = re.findall(r"<title[^>]*>(.*?)</title>", html, flags=re.I | re.S)
    parts = [clean_text(item) for item in (title[:1] + meta[:2])]
    body = clean_text(html)
    if body:
        parts.append(body[:600])
    return " ".join(part for part in parts if part)[:1200]


def urls_for_asset(asset: Dict[str, Any]) -> List[str]:
    symbol = asset["symbol"].upper()
    if symbol in OFFICIAL_URLS:
        return OFFICIAL_URLS[symbol]
    if asset.get("source") == "fred":
        return [f"https://fred.stlouisfed.org/series/{symbol}"]
    if asset["name"].endswith("ETF") or asset["name"].endswith("ETN"):
        return [f"https://www.ishares.com/us/search/{symbol}", f"https://www.ssga.com/us/en/intermediary/etfs/fund-finder?search={symbol}"]
    return []


def source_note(asset: Dict[str, Any], urls: Iterable[str], fetched: List[str]) -> str:
    source_type = "官方/发行商公开资料"
    if asset.get("source") == "fred":
        source_type = "FRED 或 CBOE 指标说明"
    elif asset.get("category") == "加密货币":
        source_type = "项目官网或官方文档"
    elif len(asset.get("symbol", "")) <= 5 and "ETF" not in asset.get("name", "") and "ETN" not in asset.get("name", ""):
        source_type = "公司官网或公开业务介绍"
    status = "已抓取" if fetched else "未抓取，使用本地规则草稿"
    return f"{source_type}；{status}；候选来源：{'; '.join(urls) if urls else '暂无'}"


def fallback_description(asset: Dict[str, Any], reference_text: str = "") -> str:
    name = asset["name"]
    category = asset["category"]
    symbol = asset["symbol"]
    if asset.get("source") == "fred" or category in {"恐慌指数", "跨资产波动率", "金融压力"} or category.startswith("宏观"):
        return f"{name} 是用于判断市场环境的指标，不是普通买卖标的。它帮助解释利率、通胀、信用、波动率或金融条件变化；数值走强或走弱会影响股票、债券、黄金、美元和加密资产的估值环境。"
    if category == "加密货币":
        return f"{name} 是加密资产，适合观察项目生态、链上活跃度、BTC 方向和美元流动性。{symbol} 上涨通常代表风险偏好或项目叙事改善；下跌则可能来自去杠杆、监管压力、流动性收缩或加密市场整体降温。"
    if "ETF" in name or "ETN" in name:
        return f"{name} 是 {category} 方向的 ETF/ETN，用来观察该资产类别或行业的整体价格和资金状态。上涨通常说明相关主题获得重新定价；下跌则可能来自盈利预期、利率、美元、政策或风险偏好恶化。"
    return f"{name} 是 {category} 方向的代表性公司，适合观察公司盈利、行业景气和市场估值偏好。上涨通常来自增长或利润预期改善；下跌则可能来自竞争加剧、需求放缓、政策压力或大盘风险偏好下降。"


def drivers_for_asset(asset: Dict[str, Any]) -> List[str]:
    category = asset["category"]
    if asset.get("source") == "fred" or category.startswith("宏观"):
        return ["美联储政策", "通胀", "就业", "信用环境", "美元流动性", "风险偏好"]
    if category == "加密货币":
        return ["BTC方向", "链上活跃度", "监管消息", "美元流动性", "交易所流动性", "风险偏好"]
    if "贵金属" in category:
        return ["实际利率", "美元指数", "通胀预期", "避险需求", "央行购金", "ETF资金流"]
    if "债券" in category:
        return ["美债收益率", "降息预期", "信用利差", "通胀数据", "避险需求", "流动性"]
    if category in {"恐慌指数", "跨资产波动率", "金融压力", "波动率"}:
        return ["市场波动", "对冲需求", "信用压力", "流动性", "风险偏好", "利率环境"]
    return ["行业景气度", "盈利预期", "利率环境", "资金流向", "政策变化", "大盘风险偏好"]


def build_profiles(assets: List[Dict[str, Any]], fetcher: Callable[[str], str] = fetch_url) -> Dict[str, Dict[str, Any]]:
    profiles: Dict[str, Dict[str, Any]] = {}
    today = date.today().isoformat()
    for asset in assets:
        symbol = asset["symbol"].upper()
        urls = urls_for_asset(asset)
        fetched_refs: List[str] = []
        for url in urls:
            try:
                fetched_refs.append(extract_reference_text(fetcher(url)))
            except (urllib.error.URLError, TimeoutError, OSError, UnicodeError):
                continue
        reference_text = " ".join(fetched_refs)
        profiles[symbol] = {
            "description": fallback_description(asset, reference_text),
            "drivers": drivers_for_asset(asset)[:6],
            "source_notes": source_note(asset, urls, fetched_refs),
            "updated_at": today,
        }
    return profiles


def main() -> int:
    parser = argparse.ArgumentParser(description="Build editable asset profile drafts from public source pages.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Output JSON path. Defaults to backend/app/asset_profiles.draft.json")
    args = parser.parse_args()
    profiles = build_profiles(load_assets())
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(profiles, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(profiles)} draft profiles to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
