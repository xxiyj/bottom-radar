# 多品种监控

本地多资产低估与暴跌监控仪表盘。首版覆盖加密货币、黄金/白银/原油代理、主要指数 ETF 和美元代理，使用免费数据源优先，并在没有 API key 或网络失败时自动生成演示数据，保证仪表盘可运行。

## 快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r backend\requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app --reload --app-dir backend
```

另开一个终端：

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

访问 `http://localhost:5174`。

## 配置

复制 `config.example.json` 为 `config.json` 后可修改资产池、刷新间隔和评分阈值。可选环境变量：

- `ALPHAVANTAGE_API_KEY`
- `FRED_API_KEY`
- `COINGECKO_API_KEY`

没有密钥时，CoinGecko 公共接口会优先尝试；其余传统资产会使用本地演示数据。

## API

- `GET /api/assets`
- `GET /api/signals`
- `GET /api/assets/{id}`
- `POST /api/refresh`
- `GET /api/health`

本工具只做研究与监控，不提供交易下单能力。
