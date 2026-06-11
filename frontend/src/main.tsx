import React, { DragEvent, useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  ChevronDown,
  Database,
  Layers,
  RefreshCw,
  ShieldAlert,
  Star,
  TrendingDown,
  Waves,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import './styles.css';

type Snapshot = {
  indicators: Record<string, number | null>;
  scores: Record<'crash' | 'undervalued' | 'stabilizing' | 'candidate' | 'contrarian_risk' | 'relative_strength' | 'macro', number>;
  signal_sources?: Array<{ name: string; value: number; unit: string; level: 'low' | 'medium' | 'high'; description: string }>;
  candidate_tier?: string;
  relative_strength?: { score: number; summary: string; benchmark: string; change_30d: number; change_90d: number; change_180d: number };
  macro_environment?: { score: number; summary: string };
  data_quality?: { score: number; status: string; source: string; summary: string };
  research?: {
    description: string;
    drivers: string[];
    price_impact: string;
    why_selected: string[];
    risks: string[];
    watch_conditions: string[];
  };
  summary: string;
};

type Asset = {
  id: string;
  symbol: string;
  name: string;
  category: string;
  latest_ts?: string;
  latest_price?: number;
  latest_price_source?: string;
  refresh_status?: string;
  refresh_message?: string;
  latest_refresh_at?: string;
  data_source?: string;
  is_demo?: boolean;
  snapshot?: Snapshot;
  summary?: string;
};

type Signal = {
  id: number;
  asset_id: string;
  signal_type: 'crash' | 'undervalued' | 'stabilizing';
  score: number;
  severity: string;
  reason: string;
  created_at: string;
  asset_symbol: string;
  asset_name: string;
  category: string;
};

type Health = { source: string; status: string; message: string; checked_at: string };
type ConfiguredSource = { source: string; label: string };
type RefreshStatus = {
  running: boolean;
  total: number;
  completed: number;
  failed: number;
  queued?: number;
  skipped_cache?: number;
  waiting_source?: string | null;
  next_request_at?: string | null;
  estimated_finish_at?: string | null;
  policy?: string;
  current_asset?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  message: string;
};
type Detail = {
  asset: Asset;
  prices: Array<{ ts: string; price: number; volume: number; source: string }>;
  snapshot?: Snapshot;
  summary?: { summary: string; updated_at: string };
  signals: Signal[];
};
type SortKey = 'favorite' | 'signal' | 'category' | 'symbol' | 'price' | 'change30';
type ChartPeriod = 'day' | 'week' | 'month';
const CUSTOM_ORDER_KEY = 'multi-asset-monitor-custom-order';
const FAVORITE_ORDER_KEY = 'multi-asset-monitor-favorites';
const DEFAULT_FAVORITE_SYMBOLS = ['DGS10', 'QQQ', 'USO', 'GLD', 'SLV', 'BTC', 'ETH'];
const ALL_CATEGORY = '__all__';
const FAVORITE_CATEGORY = '__favorites__';

const api = {
  async assets(): Promise<{ assets: Asset[]; health: Health[]; configured_sources?: ConfiguredSource[] }> {
    return fetch('/api/assets').then((r) => r.json());
  },
  async signals(): Promise<{ signals: Signal[] }> {
    return fetch('/api/signals').then((r) => r.json());
  },
  async detail(id: string): Promise<Detail> {
    return fetch(`/api/assets/${id}`).then((r) => r.json());
  },
  async refresh(): Promise<RefreshStatus> {
    return fetch('/api/refresh', { method: 'POST' }).then((r) => r.json());
  },
  async refreshStatus(): Promise<RefreshStatus> {
    return fetch('/api/refresh/status').then((r) => r.json());
  },
};

function App() {
  const initialFavoriteOrder = readFavoriteOrder();
  const [assets, setAssets] = useState<Asset[]>([]);
  const [signals, setSignals] = useState<Signal[]>([]);
  const [health, setHealth] = useState<Health[]>([]);
  const [availableSources, setAvailableSources] = useState<ConfiguredSource[]>([]);
  const [refreshStatus, setRefreshStatus] = useState<RefreshStatus | null>(null);
  const [selected, setSelected] = useState<string>('');
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [sortKey, setSortKey] = useState<SortKey>('favorite');
  const [sortDesc, setSortDesc] = useState(true);
  const [favoriteOrder, setFavoriteOrder] = useState<string[]>(initialFavoriteOrder);
  const [activeCategory, setActiveCategory] = useState<string>(ALL_CATEGORY);
  const [draggingId, setDraggingId] = useState<string>('');
  const loadRequestRef = useRef(0);
  const detailRequestRef = useRef(0);
  const loadInFlightRef = useRef(false);

  async function load(showLoading = false) {
    if (loadInFlightRef.current && !showLoading) return;
    const requestId = ++loadRequestRef.current;
    loadInFlightRef.current = true;
    if (showLoading) setLoading(true);
    try {
      const [assetData, signalData, statusData] = await Promise.all([
        api.assets(),
        api.signals(),
        api.refreshStatus().catch(() => null),
      ]);
      if (requestId !== loadRequestRef.current) return;
      setAssets(assetData.assets);
      setFavoriteOrder((current) => {
        const merged = mergeFavoriteOrder(current, assetData.assets);
        localStorage.setItem(FAVORITE_ORDER_KEY, JSON.stringify(merged));
        return merged;
      });
      setHealth(assetData.health);
      setAvailableSources(assetData.configured_sources || configuredSources().map((source) => ({ source, label: sourceLabel(source) })));
      setSignals(signalData.signals);
      if (statusData) setRefreshStatus(statusData);
      if (selected && !assetData.assets.some((asset) => asset.id === selected)) {
        setSelected('');
      }
    } finally {
      if (requestId === loadRequestRef.current) {
        setLoading(false);
        loadInFlightRef.current = false;
      }
    }
  }

  useEffect(() => {
    load(true);
  }, []);

  useEffect(() => {
    const requestId = ++detailRequestRef.current;
    if (!selected) {
      setDetail(null);
      return;
    }
    const selectedId = selected;
    api.detail(selectedId)
      .then((nextDetail) => {
        if (requestId === detailRequestRef.current && selectedId === selected) setDetail(nextDetail);
      })
      .catch(() => {
        if (requestId === detailRequestRef.current && selectedId === selected) setDetail(null);
      });
  }, [selected, assets.length]);

  useEffect(() => {
    if (!refreshStatus?.running) return;
    const timer = window.setInterval(() => load(false), 1500);
    return () => window.clearInterval(timer);
  }, [refreshStatus?.running]);

  const topSignals = useMemo(() => signals.slice(0, 20), [signals]);
  const categoryGroups = useMemo(() => buildCategoryGroups(assets, favoriteOrder), [assets, favoriteOrder]);
  const visibleAssets = useMemo(() => filterAssetsByCategory(assets, activeCategory, favoriteOrder), [assets, activeCategory, favoriteOrder]);
  const sortedAssets = useMemo(() => sortAssets(visibleAssets, sortKey, sortDesc, favoriteOrder), [visibleAssets, sortKey, sortDesc, favoriteOrder]);
  const lastRefresh = useMemo(() => {
    const times = assets.map((asset) => asset.latest_refresh_at || asset.latest_ts).filter(Boolean).sort();
    return times.at(-1);
  }, [assets]);
  const categoryCount = new Set(assets.map((asset) => asset.category)).size;
  const isRefreshing = Boolean(refreshStatus?.running);

  async function refreshNow() {
    const status = await api.refresh();
    setRefreshStatus(status);
    await load(false);
  }

  function changeSort(next: SortKey) {
    if (sortKey === next) setSortDesc(!sortDesc);
    else {
      setSortKey(next);
      setSortDesc(next !== 'symbol' && next !== 'category' && next !== 'favorite');
    }
  }

  function selectAsset(assetId: string) {
    setSelected((current) => current === assetId ? '' : assetId);
  }

  function focusAsset(assetId: string) {
    setSelected(assetId);
    requestAnimationFrame(() => window.setTimeout(() => {
      const row = document.querySelector(`[data-asset-id="${assetId}"] .assetRow`);
      if (!row) return;
      row.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 40));
  }

  function toggleFavorite(event: React.MouseEvent, assetId: string) {
    event.stopPropagation();
    setFavoriteOrder((current) => {
      const exists = current.includes(assetId);
      const next = exists ? current.filter((id) => id !== assetId) : [...current, assetId];
      localStorage.setItem(FAVORITE_ORDER_KEY, JSON.stringify(next));
      if (activeCategory === FAVORITE_CATEGORY && exists && selected === assetId) {
        setSelected('');
      }
      return next;
    });
  }

  function handleDragStart(event: DragEvent<HTMLDivElement>, assetId: string) {
    if (sortKey !== 'favorite') return;
    setDraggingId(assetId);
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', assetId);
  }

  function handleDragOver(event: DragEvent<HTMLDivElement>) {
    if (sortKey !== 'favorite' || !draggingId) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  }

  function handleDrop(event: DragEvent<HTMLDivElement>, targetId: string) {
    if (sortKey !== 'favorite') return;
    event.preventDefault();
    const sourceId = event.dataTransfer.getData('text/plain') || draggingId;
    if (!sourceId || sourceId === targetId) return;
    setFavoriteOrder((current) => {
      const next = moveAssetId(mergeFavoriteOrder(current, assets), sourceId, targetId);
      localStorage.setItem(FAVORITE_ORDER_KEY, JSON.stringify(next));
      return next;
    });
    setDraggingId('');
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <h1>多资产抄底雷达</h1>
          <p>用技术位置、相对强弱、宏观环境和数据可信度筛选日线/周线观察候选；仅用于研究，不连接交易。</p>
        </div>
        <button className="iconButton primary" onClick={refreshNow} disabled={isRefreshing} title="按缓存和数据源限流启动一轮后台检查">
          <RefreshCw size={18} className={isRefreshing ? 'spin' : ''} />
          <span>{refreshButtonText(refreshStatus)}</span>
        </button>
      </header>

      {isRefreshing && (
        <section className="refreshBar">
          <div>
            <strong>后台检查中 {refreshStatus?.completed}/{refreshStatus?.total}</strong>
            <span>{refreshProgressText(refreshStatus)}</span>
          </div>
          <div>
            <span>缓存跳过：{refreshStatus?.skipped_cache || 0}</span>
            <span>{refreshStatus?.estimated_finish_at ? `预计完成：${formatTime(refreshStatus.estimated_finish_at)}` : '后台慢队列'}</span>
          </div>
          <progress value={refreshStatus?.completed || 0} max={refreshStatus?.total || 1} />
        </section>
      )}

      <section className="statusStrip">
        <Metric icon={<BarChart3 />} label="监控资产" value={assets.length.toString()} />
        <Metric icon={<ShieldAlert />} label="观察候选" value={signals.length.toString()} />
        <Metric icon={<Activity />} label="最近检查" value={formatTime(lastRefresh)} />
        <Metric icon={<Database />} label="行业/数据源" value={`${categoryCount}/${availableSources.length || health.length || 2}`} />
      </section>

      <section className="categoryPanel">
        <div className="panelHead compactHead">
          <h2><Layers size={18} /> 分类板块</h2>
          <span>点击查看对应品种</span>
        </div>
        <div className="categoryTabs">
          {categoryGroups.map((group) => (
            <button
              key={group.key}
              className={`categoryTab ${activeCategory === group.key ? 'active' : ''} ${group.key === FAVORITE_CATEGORY ? 'favorite' : ''}`}
              onClick={() => setActiveCategory(group.key)}
            >
              {group.key === FAVORITE_CATEGORY && <Star size={14} />}
              <span>{group.label}</span>
              <b>{group.count}</b>
            </button>
          ))}
        </div>
      </section>
      <section className="layout">
        <div className="panel wide">
          <div className="panelHead">
            <h2>{categoryTitle(activeCategory, categoryGroups)}</h2>
            <span>{loading ? '载入中' : `${sortedAssets.length} 个品种，点击展开详情`}</span>
          </div>
          <div className="toolbar">
            <span>排序</span>
            <SortButton active={sortKey === 'favorite'} label="收藏" onClick={() => changeSort('favorite')} desc={sortDesc} showDirection={false} />
            <SortButton active={sortKey === 'signal'} label="候选分" onClick={() => changeSort('signal')} desc={sortDesc} />
            <SortButton active={sortKey === 'change30'} label="30日变化" onClick={() => changeSort('change30')} desc={sortDesc} />
            <SortButton active={sortKey === 'category'} label="行业" onClick={() => changeSort('category')} desc={sortDesc} />
            <SortButton active={sortKey === 'symbol'} label="代码" onClick={() => changeSort('symbol')} desc={sortDesc} />
            <SortButton active={sortKey === 'price'} label="价格" onClick={() => changeSort('price')} desc={sortDesc} />
            {sortKey === 'favorite' && <span>拖动收藏品种调整顺序</span>}
          </div>
          <div className={`assetGrid ${sortKey === 'favorite' ? 'customMode' : ''}`}>
            {sortedAssets.map((asset) => (
              <div
                key={asset.id}
                className={`assetWrap ${selected === asset.id ? 'expanded' : ''} ${draggingId === asset.id ? 'dragging' : ''}`}
                data-asset-id={asset.id}
                draggable={sortKey === 'favorite' && isFavoriteAsset(asset.id, favoriteOrder) && selected !== asset.id}
                onDragStart={(event) => handleDragStart(event, asset.id)}
                onDragOver={handleDragOver}
                onDrop={(event) => handleDrop(event, asset.id)}
                onDragEnd={() => setDraggingId('')}
              >
                <button className="assetRow" onClick={() => selectAsset(asset.id)}>
                  <div className="assetName">
                    <strong>
                      <button
                        type="button"
                        className={`favoriteToggle ${isFavoriteAsset(asset.id, favoriteOrder) ? 'active' : ''}`}
                        onClick={(event) => toggleFavorite(event, asset.id)}
                        title={isFavoriteAsset(asset.id, favoriteOrder) ? '取消收藏' : '加入收藏'}
                      >
                        <Star size={14} />
                      </button>
                      {asset.symbol}
                    </strong>
                    <span>{asset.name}</span>
                  </div>
                  <span className="category">{asset.category}</span>
                  <div className="priceBlock">
                    <strong className="price">{formatAssetValue(asset.latest_price, asset)}</strong>
                    <span>{asset.is_demo ? '演示数据' : sourceLabel(asset.data_source || asset.latest_price_source)}</span>
                  </div>
                  <SignalScoreBadge score={assetSignalScore(asset)} />
                  <ScorePills snapshot={asset.snapshot} />
                  <ChevronDown className="expandIcon" size={18} />
                </button>
                {selected === asset.id && detail && (
                  <ExpandedDetail detail={detail} />
                )}
              </div>
            ))}
          </div>
        </div>

        <div className="panel">
          <div className="panelHead">
            <h2>重点观察榜</h2>
          </div>
          <div className="signalList">
            {topSignals.length === 0 && <p className="muted">暂无高优先级信号。</p>}
            {topSignals.map((signal) => (
              <button key={signal.id} className="signalItem" onClick={() => focusAsset(signal.asset_id)}>
                <SignalIcon type={signal.signal_type} />
                <div>
                  <strong>{signal.asset_symbol} · {signalLabel(signal.signal_type)}</strong>
                  <span>{signal.reason}</span>
                </div>
                <SignalScoreBadge score={signal.score} compact />
              </button>
            ))}
          </div>
          <div className="healthCompact">
            <div className="panelHead compactHead">
              <h2>数据源健康</h2>
              <span>本轮成功源与缓存状态</span>
            </div>
            <div className="healthList">
              {health.map((item) => (
                <div key={item.source} className="healthItem">
                  <strong>{sourceLabel(item.source)}</strong>
                  <span className={`healthBadge ${item.status}`}>{statusLabel(item.status)}</span>
                  <p>{item.message}</p>
                </div>
              ))}
            </div>
            <div className="configuredSources">
              <strong>已接入备用源</strong>
              <div>
                {availableSources.map((item) => (
                  <span key={item.source}>{item.label || sourceLabel(item.source)}</span>
                ))}
              </div>
            </div>
          </div>
        </div>
      </section>
    </main>
  );
}

function ExpandedDetail({ detail }: { detail: Detail }) {
  const [period, setPeriod] = useState<ChartPeriod>('day');
  const chartRows = useMemo(() => chartDataByPeriod(detail.prices, period), [detail.prices, period]);
  return (
    <div className="expandedDetail">
      <div className="detailChart">
        <div className="panelHead">
          <h2>{detail.asset.name}</h2>
          <div className="detailControls">
            <div className="periodTabs" aria-label="图表周期">
              <button className={period === 'day' ? 'active' : ''} onClick={() => setPeriod('day')}>日</button>
              <button className={period === 'week' ? 'active' : ''} onClick={() => setPeriod('week')}>周</button>
              <button className={period === 'month' ? 'active' : ''} onClick={() => setPeriod('month')}>月</button>
            </div>
            <div className="detailMeta">
              <span>{detail.asset.symbol}</span>
              <small>最后更新 {formatTime(detail.asset.latest_refresh_at || detail.asset.latest_ts || detail.prices.at(-1)?.ts)}</small>
            </div>
          </div>
        </div>
        <ResponsiveContainer width="100%" height={260}>
          <AreaChart data={chartRows} margin={{ left: 18, right: 16 }}>
            <defs>
              <linearGradient id="priceFill" x1="0" x2="0" y1="0" y2="1">
                <stop offset="5%" stopColor="#2563eb" stopOpacity={0.35} />
                <stop offset="95%" stopColor="#2563eb" stopOpacity={0.02} />
              </linearGradient>
            </defs>
            <CartesianGrid stroke="#e5e7eb" strokeDasharray="3 3" />
            <XAxis dataKey="date" tick={{ fontSize: 12 }} minTickGap={26} />
            <YAxis tick={{ fontSize: 12 }} tickFormatter={(value) => formatAxisValue(Number(value), detail.asset)} domain={['dataMin', 'dataMax']} width={112} />
            <Tooltip formatter={(value, name, item) => [formatAssetValue(Number(value), detail.asset), tooltipLabel(name, item?.payload?.source)]} labelFormatter={(label) => `${periodLabel(period)} ${label}`} />
            <Area type="monotone" dataKey="price" stroke="#2563eb" fill="url(#priceFill)" strokeWidth={2} />
          </AreaChart>
        </ResponsiveContainer>
        <div className="summary">{detail.summary?.summary || detail.snapshot?.summary}</div>
        <AssetInsight asset={detail.asset} snapshot={detail.snapshot} />
      </div>
      <div className="detailSide">
        <IndicatorGrid snapshot={detail.snapshot} />
        <SignalSourceGrid snapshot={detail.snapshot} />
      </div>
    </div>
  );
}

function Metric({ icon, label, value }: { icon: React.ReactNode; label: string; value: string }) {
  return (
    <div className="metric">
      {icon}
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function SortButton({ active, label, onClick, desc, showDirection = true }: { active: boolean; label: string; onClick: () => void; desc: boolean; showDirection?: boolean }) {
  return <button className={`sortButton ${active ? 'active' : ''}`} onClick={onClick}>{label}{active && showDirection ? (desc ? ' ↓' : ' ↑') : ''}</button>;
}

function ScorePills({ snapshot }: { snapshot?: Snapshot }) {
  if (!snapshot) return <span className="muted">暂无评分</span>;
  return (
    <div className="pills">
      <ScorePill label="低位" icon={positionArrow(snapshot.scores.undervalued)} value={scoreText(snapshot.scores.undervalued, ['不低', '偏低', '很低'])} level={scoreLevel(snapshot.scores.undervalued)} />
      <ScorePill label="企稳" icon={stabilityArrow(snapshot.scores.stabilizing)} value={scoreText(snapshot.scores.stabilizing, ['未稳', '观察', '转强'])} level={scoreLevel(snapshot.scores.stabilizing)} />
      <ScorePill label="风险" icon={riskArrow(snapshot.scores.contrarian_risk)} value={riskText(snapshot.scores.contrarian_risk)} level={riskLevel(snapshot.scores.contrarian_risk)} />
    </div>
  );
}

function ScorePill({ label, icon, value, level }: { label: string; icon: string; value: string; level: string }) {
  return <span className={`scorePill ${level}`}><b>{label}</b><i>{icon}</i><em>{value}</em></span>;
}

function SignalScoreBadge({ score, compact = false, label = '' }: { score: number; compact?: boolean; label?: string }) {
  return <span className={`signalBadge ${scoreLevel(score)} ${compact ? 'compact' : ''}`}>{compact || !label ? Math.round(score) : `${label} ${Math.round(score)}`}</span>;
}

function SignalIcon({ type }: { type: Signal['signal_type'] }) {
  if (type === 'crash') return <AlertTriangle size={20} />;
  if (type === 'undervalued') return <TrendingDown size={20} />;
  return <Waves size={20} />;
}

function IndicatorGrid({ snapshot }: { snapshot?: Snapshot }) {
  const indicators = snapshot?.indicators;
  if (!indicators) return <p className="muted">选择一个资产查看指标。</p>;
  const items = [
    ['1日变化', indicators.change_1d, '%'],
    ['7日变化', indicators.change_7d, '%'],
    ['30日变化', indicators.change_30d, '%'],
    ['近120日价格位置', indicators.price_percentile, '%'],
    ['峰值回撤', indicators.drawdown_from_peak, '%'],
    ['RSI 14', indicators.rsi_14, ''],
    ['MA20偏离', indicators.ma20_gap, '%'],
    ['波动率比', indicators.volatility_ratio, 'x'],
    ['相对强弱', snapshot?.scores.relative_strength, ''],
    ['宏观环境', snapshot?.scores.macro, ''],
    ['反证风险', snapshot?.scores.contrarian_risk, ''],
  ];
  return (
    <>
      <div className="sectionTitle">指标快照</div>
      <div className="indicatorGrid">
        {items.map(([label, value, suffix]) => (
          <div key={label as string}>
            <span>{label}</span>
            <strong>{value == null ? '-' : `${value}${suffix}`}</strong>
          </div>
        ))}
      </div>
      <p className="indicatorNote">近120日价格位置越低，代表当前价格越接近近期低位；它不是基本面估值结论。反证风险越高，越需要防止“跌得多但还没跌完”。</p>
    </>
  );
}

function SignalSourceGrid({ snapshot }: { snapshot?: Snapshot }) {
  const sources = snapshot?.signal_sources || [];
  if (!sources.length) return null;
  return (
    <div className="signalSources">
      <div className="sectionTitle">信号来源</div>
      {sources.map((item) => (
        <div key={item.name} className={`sourceItem ${item.level}`}>
          <strong>{item.name}</strong>
          <span>{item.value}{item.unit}</span>
          <p>{item.description}</p>
        </div>
      ))}
    </div>
  );
}

function chartDataByPeriod(prices: Detail['prices'], period: ChartPeriod) {
  if (period === 'day') {
    return recentRows(prices, 365).map((price) => ({ ...price, date: fullDate(price.ts) }));
  }
  const grouped = new Map<string, Detail['prices'][number]>();
  for (const price of prices) {
    grouped.set(periodKey(price.ts, period), price);
  }
  return Array.from(grouped.entries()).map(([key, price]) => ({
    ...price,
    date: period === 'week' ? `周 ${fullDate(price.ts)}` : key,
  }));
}

function recentRows(prices: Detail['prices'], days: number) {
  const latest = prices.at(-1);
  if (!latest) return prices;
  const latestTime = new Date(latest.ts).getTime();
  const startTime = latestTime - days * 24 * 60 * 60 * 1000;
  return prices.filter((price) => new Date(price.ts).getTime() >= startTime);
}

function periodKey(value: string, period: ChartPeriod) {
  const date = new Date(value);
  if (period === 'month') return `${date.getFullYear()}/${String(date.getMonth() + 1).padStart(2, '0')}`;
  const weekStart = new Date(date);
  const day = weekStart.getDay() || 7;
  weekStart.setDate(weekStart.getDate() - day + 1);
  return `${weekStart.getFullYear()}-${String(weekStart.getMonth() + 1).padStart(2, '0')}-${String(weekStart.getDate()).padStart(2, '0')}`;
}

function periodLabel(period: ChartPeriod) {
  return { day: '日线', week: '周线', month: '月线' }[period];
}

function AssetInsight({ asset, snapshot }: { asset: Asset; snapshot?: Snapshot }) {
  const profile = assetProfile(asset);
  const research = snapshot?.research;
  const indicators = snapshot?.indicators || {};
  const change30 = numberOrNull(indicators.change_30d);
  const percentile = numberOrNull(indicators.price_percentile);
  const rsi = numberOrNull(indicators.rsi_14);
  const drawdown = numberOrNull(indicators.drawdown_from_peak);
  const ma20Gap = numberOrNull(indicators.ma20_gap);
  const read = buildInvestmentRead(asset, snapshot, { change30, percentile, rsi, drawdown, ma20Gap });
  const description = research?.description || profile.description;
  const drivers = (research?.drivers || profile.drivers).slice(0, 6);
  return (
    <div className="assetInsight">
      <div className="assetPosition">
        <span>品种定位</span>
        <p>{description}</p>
        <div className="driverTags">
          {drivers.map((driver) => <em key={driver}>{driver}</em>)}
        </div>
      </div>
      <div className="insightGrid">
        <div>
          <span>价格影响</span>
          <p>{research?.price_impact || `${profile.upMeaning} ${profile.downMeaning}`}</p>
        </div>
        <div>
          <span>相对强弱</span>
          <p>{snapshot?.relative_strength?.summary || '暂无相对强弱参考。'}</p>
        </div>
        <div>
          <span>主要影响因素</span>
          <p>{drivers.join('、')}。</p>
        </div>
      </div>
      <div className="researchColumns">
        <ResearchList title="为什么值得看" items={research?.why_selected || [snapshot?.summary || '暂无研究说明。']} />
        <ResearchList title="为什么可能是陷阱" items={research?.risks || ['价格处于低位不代表基本面低估，仍需等待走势确认。']} />
      </div>
      <div className="currentRead">
        <div className="readHeader">
          <span className={`readVerdict ${read.level}`}>{read.verdict}</span>
          <strong>{read.title}</strong>
        </div>
        <p>{read.summary}</p>
        <div className="readGrid">
          <div>
            <span>为什么</span>
            <p>{read.why}</p>
          </div>
          <div>
            <span>最大风险</span>
            <p>{read.risk}</p>
          </div>
          <div>
            <span>更值得关注的触发</span>
            <p>{read.trigger}</p>
          </div>
        </div>
      </div>
      <div className="watchList">
        <strong>接下来重点观察</strong>
        {(research?.watch_conditions || profile.watch).map((item) => <span key={item}>{item}</span>)}
      </div>
    </div>
  );
}

function ResearchList({ title, items }: { title: string; items: string[] }) {
  return (
    <div className="researchList">
      <strong>{title}</strong>
      {items.map((item) => <p key={item}>{item}</p>)}
    </div>
  );
}

function assetProfile(asset: Asset) {
  const bySymbol: Record<string, ReturnType<typeof baseProfile>> = {
    ADA: baseProfile(
      'Cardano 是一个权益证明公链资产，价格主要反映市场对其公链生态、开发进展、链上活跃度和加密风险偏好的预期。',
      '资金重新愿意承担山寨币和公链生态风险，通常也意味着市场对链上应用、开发路线或加密流动性的预期改善。',
      '资金从高波动公链资产撤离，可能来自 BTC/ETH 弱势、监管压力、生态增长放缓、流动性收缩或山寨币整体去杠杆。',
      ['BTC 与 ETH 走势', '链上活跃度', '开发进展', '山寨币资金轮动', '监管消息', '美元流动性'],
      ['BTC 是否停止创新低', 'ADA 是否重新站回 MA20', 'RSI 是否从极端超卖区回升', '成交量是否放大但价格不再破低']
    ),
    BTC: baseProfile(
      '比特币是加密市场的核心风险资产和流动性锚，常被用于观察全球风险偏好、美元流动性和加密资金方向。',
      '加密市场风险偏好改善，资金更愿意进入高波动资产，也可能反映降息预期、ETF 资金流入或避险叙事升温。',
      '加密市场去杠杆或风险偏好下降，可能压制 ETH、SOL、ADA 等更高 beta 资产。',
      ['美元流动性', 'ETF 资金流', '实际利率', '监管政策', '杠杆清算', '全球风险偏好'],
      ['ETF 净流入是否恢复', '是否守住前低', '恐慌下跌后成交量是否衰减', '美债实际利率是否回落']
    ),
    ETH: baseProfile(
      '以太坊是智能合约生态核心资产，价格同时反映加密风险偏好、链上应用活跃度、质押收益和 Layer2 生态预期。',
      '市场重新押注智能合约生态和链上应用复苏，通常也会带动 DeFi、Layer2 与部分山寨币。',
      '链上风险资产承压，可能来自 BTC 弱势、费用收入下降、监管不确定性或资金从高 beta 资产撤出。',
      ['BTC 方向', '链上手续费', 'ETF 资金', '质押收益', 'Layer2 活跃度', '监管消息'],
      ['ETH/BTC 汇率是否企稳', '链上收入是否改善', '是否站回 MA20', 'RSI 是否脱离超卖']
    ),
    VLUE: baseProfile(
      'VLUE 是价值因子 ETF，偏向低估值股票，适合观察低市盈率、低市净率资产是否重新占优。它更像风格温度计：当 VLUE 转强，说明资金可能从高估值成长股切向便宜资产。',
      '价值风格走强通常意味着低估值股票获得重估，金融、工业、能源等周期价值板块可能同步受益。',
      '如果 VLUE 持续弱于 QQQ 或 SPY，说明市场仍不愿意给低估值资产重估，便宜可能继续便宜。',
      ['低估值股票', '成长/价值切换', '利率方向', '金融与周期股', '盈利修复', '市场广度'],
      ['VLUE/QQQ 是否转强', '金融与工业是否企稳', '收益率是否支持价值风格', '低估值板块盈利是否上修']
    ),
    MTUM: baseProfile(
      'MTUM 是动量因子 ETF，用来观察资金是否继续追逐近期强趋势资产。它不是单一行业，而是把市场里趋势最强的一组股票打包，适合判断市场是否还在偏好强者恒强。',
      'MTUM 转强说明资金愿意追逐强趋势资产，市场风险偏好通常较好。',
      'MTUM 转弱可能意味着动量交易退潮，强势股补跌风险上升。',
      ['趋势延续', '资金追涨', '成长风格', '市场风险偏好', '调仓周期', '利率变化'],
      ['是否强于 SPY/QQQ', '强势股是否开始补跌', '市场波动率是否回落', '行业轮动是否扩散']
    ),
    USMV: baseProfile(
      'USMV 是低波动因子 ETF，偏向历史波动较低、回撤较小的股票。它适合观察资金是否转向防御和低回撤资产，尤其在市场不确定性上升时很有参考价值。',
      'USMV 走强通常说明资金偏保守，市场更看重稳定性和回撤控制。',
      '如果高 beta 资产上涨而 USMV 落后，通常代表风险偏好正在恢复。',
      ['防御资金', '低回撤资产', '波动率', '公用事业/消费', '风险偏好', '利率环境'],
      ['是否强于 SPY', 'VIX 是否抬升', '防御板块是否同步走强', '高 beta 资产是否继续承压']
    ),
    VIXCLS: baseProfile(
      'VIXCLS 是 CBOE VIX 指数，衡量标普500期权隐含波动率，是美股恐慌温度计。它不是可交易 ETF，本身不适合当普通资产抄底，而是用来判断市场是否进入恐慌、恐慌是否缓和。',
      'VIX 快速上升通常意味着避险和对冲需求升温，股票承压概率更高。',
      'VIX 从高位回落，常见于恐慌缓和和风险资产修复窗口。',
      ['标普500期权', '恐慌情绪', '对冲需求', '市场波动', '流动性', '风险偏好'],
      ['是否冲高后回落', 'SPY 是否止跌', '信用利差是否同步缓和', '恐慌是否扩散到小盘和科技股']
    ),
    STLFSI4: baseProfile(
      'STLFSI4 是圣路易斯联储金融压力指数，综合利率、信用、波动率等变量判断金融系统压力。它不是价格标的，而是风险环境指标，适合判断市场压力是否已经从价格波动升级为金融条件紧张。',
      '指数上升代表金融压力加大，风险资产抄底容错率下降。',
      '指数回落说明压力缓和，更有利于股票、信用债和加密资产修复。',
      ['信用利差', '利率波动', '市场波动率', '流动性', '融资压力', '系统性风险'],
      ['是否连续回落', '信用利差是否同步收窄', 'VIX 是否回落', 'HYG 与小盘股是否企稳']
    ),
  };
  if (bySymbol[asset.symbol]) return bySymbol[asset.symbol];
  if (asset.source === 'fred' || ['恐慌指数', '跨资产波动率', '金融压力'].includes(asset.category)) return macroProfile(asset);
  if (asset.category === '加密货币') {
    return baseProfile(
      `${asset.name} 是加密资产，价格通常同时受到项目自身基本面、加密市场整体风险偏好和美元流动性的影响。`,
      '资金风险偏好改善，市场更愿意承担高波动资产风险，可能带来山寨币轮动。',
      '市场风险偏好下降或加密市场去杠杆，价格容易出现快速下跌和流动性折价。',
      ['BTC 走势', '美元流动性', '项目消息', '链上活跃度', '监管政策', '交易所流动性'],
      ['是否跟随 BTC 企稳', '是否站回短期均线', '成交量是否放大但不再破低', 'RSI 是否修复到 30 以上']
    );
  }
  if (asset.category.includes('宏观')) return macroProfile(asset);
  if (asset.category.includes('风格因子')) {
    return baseProfile(
      `${asset.name} 是风格因子 ETF，用来观察市场偏好正在流向哪类股票。它的意义不是单个行业涨跌，而是帮助判断资金偏好价值、成长、动量、质量还是低波动防御。`,
      '该风格跑赢大盘时，说明资金正在认可这类资产特征。',
      '该风格持续落后时，说明它暂时不是市场主线，低位反弹也可能缺少资金接力。',
      ['风格轮动', '估值偏好', '利率变化', '市场广度', '资金流向', '风险偏好'],
      ['是否相对 SPY 转强', '同类因子是否同步改善', '利率环境是否配合', '行业分布是否支持该风格']
    );
  }
  if (asset.symbol.length <= 4 && !asset.symbol.endsWith('Y') && !asset.name.includes('ETF')) {
    return baseProfile(
      `${asset.name} 是${asset.category}方向的代表性个股，价格更多反映公司盈利预期、行业景气度和市场估值偏好。`,
      '市场上调公司增长或利润预期，或行业风险偏好改善，资金愿意给予更高估值。',
      '公司盈利预期、估值倍数或行业景气度承压，也可能受大盘风险偏好和利率上行拖累。',
      ['财报与指引', '行业景气度', '估值水平', '利率变化', '资金风格切换', '监管与竞争'],
      ['财报前后预期变化', '是否跌破关键均线后快速收回', '行业 ETF 是否同步企稳', '成交量是否从恐慌转为缩量']
    );
  }
  return baseProfile(
    `${asset.name} 是${asset.category}方向的 ETF/指数代理，适合观察该板块整体资金流向和风险偏好。`,
    '该行业或资产类别获得资金流入，市场愿意提高相关板块估值或押注景气修复。',
    '资金流出该行业或资产类别，可能说明盈利预期、利率环境、政策环境或风险偏好正在恶化。',
    ['行业景气度', '利率与美元', '资金流向', '成分股盈利预期', '政策变化', '大盘风险偏好'],
    ['是否回到近120日低位后止跌', '行业龙头是否同步企稳', '成交量是否从放大转为收缩', 'MA20 偏离是否开始收敛']
  );
}

function macroProfile(asset: Asset) {
  if (asset.id === 'ten_year_yield') {
    return baseProfile(
      '美国10年期国债收益率是全球资产定价的重要锚，影响股票估值、黄金、美元、债券和成长股风险偏好。',
      '市场可能在定价通胀粘性、财政供给压力或更高实际利率，成长股和黄金通常会承压。',
      '市场可能在定价降息、避险买债或经济放缓，长期债和部分成长资产可能受益。',
      ['通胀预期', '美联储政策', '财政发债', '经济增长', '避险需求', '实际利率'],
      ['是否持续高于近期均值', 'CPI 与就业数据是否降温', '美元是否同步走强', '黄金和 QQQ 是否承压']
    );
  }
  if (asset.id === 'credit_spread') {
    return baseProfile(
      '高收益债信用利差衡量低评级企业债相对国债的风险补偿，是风险偏好和信用压力的重要温度计。',
      '信用风险溢价扩大，市场更担心违约和经济下行，股票、小盘和高 beta 资产通常承压。',
      '信用压力缓和，资金风险偏好改善，股票和高收益债可能受益。',
      ['经济衰退预期', '企业融资环境', '违约率', '银行信贷', '流动性', '风险偏好'],
      ['利差是否继续扩大', '小盘股和银行股是否同步走弱', '高收益债 ETF 是否企稳', '失业率是否上行']
    );
  }
  if (asset.id === 'cpi') {
    return baseProfile(
      'CPI 是美国通胀水平核心指标之一，会直接影响美联储政策预期、实际利率和资产估值。',
      '通胀压力偏强，可能推迟降息并抬高利率压力，债券和成长股容易承压。',
      '通胀降温，市场更容易交易降息和估值修复，债券、黄金及成长股可能受益。',
      ['能源价格', '住房通胀', '工资增长', '供应链', '美元', '美联储政策'],
      ['核心 CPI 是否连续降温', '10年期收益率是否回落', '美元是否走弱', '黄金是否获得支撑']
    );
  }
  if (asset.id === 'unemployment') {
    return baseProfile(
      '失业率反映劳动力市场松紧，是判断经济周期和美联储政策路径的重要指标。',
      '失业率上行可能意味着经济放缓，降息预期升温，但若上升过快也会压制风险资产。',
      '失业率下降说明就业强劲，支撑消费和盈利，但也可能让利率维持高位。',
      ['就业数据', '企业裁员', '工资增速', '消费需求', '美联储政策', '经济周期'],
      ['是否连续上行', '初请失业金是否同步走高', '信用利差是否扩大', '股指是否对坏消息敏感']
    );
  }
  return baseProfile(
    `${asset.name} 是宏观背景指标，主要用于解释风险资产、债券、黄金、美元和行业轮动背后的环境变化。`,
    '宏观压力或政策预期发生变化，可能改变市场对利率、通胀和风险偏好的判断。',
    '宏观压力缓和或政策预期转向，可能推动资产估值和资金流向重新定价。',
    ['美联储政策', '经济增长', '通胀', '就业', '美元', '信用环境'],
    ['与股指、黄金和美元是否同向变化', '是否突破近120日区间', '是否引发利率预期变化', '相关 ETF 是否同步响应']
  );
}

function baseProfile(description: string, upMeaning: string, downMeaning: string, drivers: string[], watch: string[]) {
  return { description, upMeaning, downMeaning, drivers, watch };
}

function buildInvestmentRead(
  asset: Asset,
  snapshot: Snapshot | undefined,
  values: { change30: number | null; percentile: number | null; rsi: number | null; drawdown: number | null; ma20Gap: number | null },
) {
  const candidate = snapshot?.scores.candidate ?? 0;
  const risk = snapshot?.scores.contrarian_risk ?? 0;
  const relative = snapshot?.scores.relative_strength ?? 50;
  const macro = snapshot?.scores.macro ?? 50;
  const tier = snapshot?.candidate_tier || candidateTier(candidate);
  const type = assetReadType(asset);
  const trendWeak = (values.change30 ?? 0) < -10 || (values.ma20Gap ?? 0) < -6;
  const lowPosition = (values.percentile ?? 50) <= 15;
  const oversold = (values.rsi ?? 50) <= 32;
  const macroBad = macro < 45;
  const relativeBad = relative < 45;

  if (asset.source === 'fred' || asset.category.includes('宏观')) {
    return {
      level: macro >= 60 ? 'good' : macro <= 40 ? 'bad' : 'neutral',
      verdict: macro >= 60 ? '环境改善' : macro <= 40 ? '环境逆风' : '背景观察',
      title: `${asset.name} 主要用于判断市场环境，不应当按普通资产抄底。`,
      summary: `${macroTheme(asset, values)}它更像是给其他资产打背景分：影响股票估值、黄金、债券、美元或加密风险偏好。`,
      why: snapshot?.macro_environment?.summary || '宏观指标变化不明显，暂按中性环境处理。',
      risk: '宏观指标通常滞后，单个指标不能直接推出资产会涨或会跌，需要和价格行为、信用利差、美元及收益率一起看。',
      trigger: '当该指标连续变化，并且 SPY、QQQ、GLD、TLT 或 BTC 等相关资产同步响应时，才更有参考价值。',
    };
  }

  if (candidate >= 65 && risk < 35 && !macroBad && !relativeBad) {
    return {
      level: 'good',
      verdict: '强观察',
      title: `${asset.name} 目前值得放进重点观察，但仍要等价格确认。`,
      summary: `${type}当前候选分 ${Math.round(candidate)}，属于${tier}；低位/超卖/修复环境相对配合，不是单纯因为跌得多才入选。`,
      why: reasonSentence(values, relative, macro),
      risk: trendWeak ? '虽然候选分高，但短期趋势还没有完全修复，追进去容易遇到二次下探。' : '主要风险是宏观或行业预期突然反转，导致刚出现的修复信号失效。',
      trigger: triggerSentence(asset, values),
    };
  }

  if (candidate >= 45) {
    return {
      level: 'watch',
      verdict: '先观察',
      title: `${asset.name} 有研究价值，但还不到“明显值得出手”的状态。`,
      summary: `${type}当前候选分 ${Math.round(candidate)}，属于${tier}；它有低位或回撤特征，但仍有一两个关键条件没有配合。`,
      why: reasonSentence(values, relative, macro),
      risk: risk >= 35
        ? `反证风险 ${Math.round(risk)} 偏高，说明它可能只是下跌途中的技术反弹。`
        : macroBad
          ? '宏观环境暂时不配合，利率、美元或信用压力可能压制修复。'
          : relativeBad
            ? '相对强弱偏弱，说明资金还没有明显回流。'
            : '信号还不够强，更多是进入观察区而不是确定机会。',
      trigger: triggerSentence(asset, values),
    };
  }

  return {
    level: 'bad',
    verdict: '暂缓',
    title: `${asset.name} 现在不适合作为优先抄底候选。`,
    summary: `${type}当前候选分只有 ${Math.round(candidate)}，系统更倾向把它放在记录区；要么位置不够低，要么修复证据不足，要么环境不配合。`,
    why: reasonSentence(values, relative, macro),
    risk: lowPosition || oversold ? '即使看起来低位或超卖，也缺少相对强弱/宏观/趋势修复的共同确认。' : '当前既没有明显低位优势，也没有足够的企稳修复证据。',
    trigger: triggerSentence(asset, values),
  };
}

function assetReadType(asset: Asset) {
  if (asset.category === '加密货币') return '这是高波动风险资产，最看重 BTC 方向、杠杆清算和美元流动性。';
  if (asset.category.includes('贵金属')) return '这是贵金属资产，最看重实际利率、美元方向、避险需求和通胀预期。';
  if (asset.category.includes('债券')) return '这是债券资产，最看重收益率方向、信用环境和降息预期。';
  if (asset.category.includes('能源') || asset.category.includes('材料')) return '这是周期/商品相关资产，最看重供需、美元和全球增长预期。';
  if (asset.name.includes('ETF')) return '这是行业或指数 ETF，最看重板块资金流、相对大盘强弱和行业景气。';
  return '这是个股资产，最看重盈利预期、行业景气、估值和大盘风险偏好。';
}

function reasonSentence(values: { change30: number | null; percentile: number | null; rsi: number | null; drawdown: number | null; ma20Gap: number | null }, relative: number, macro: number) {
  const parts = [];
  if (values.percentile != null) parts.push(`近120日价格位置 ${values.percentile}%`);
  if (values.change30 != null) parts.push(`近30日 ${formatSigned(values.change30)}%`);
  if (values.rsi != null) parts.push(`RSI ${values.rsi}`);
  if (values.drawdown != null) parts.push(`回撤 ${Math.abs(values.drawdown)}%`);
  parts.push(`相对强弱 ${Math.round(relative)}`);
  parts.push(`宏观环境 ${Math.round(macro)}`);
  return `${parts.join('，')}。这些指标共同决定它是“值得看”、还是只是“跌得多”。`;
}

function triggerSentence(asset: Asset, values: { ma20Gap: number | null; rsi: number | null }) {
  if (asset.category.includes('贵金属')) return '更好的确认是美元和10年美债收益率回落，同时价格站回 MA20，黄金/白银同步企稳。';
  if (asset.category === '加密货币') return '更好的确认是 BTC 不再破低，目标资产站回 MA20，RSI 回到 30 以上，成交量放大但价格不再下破。';
  if (asset.category.includes('债券')) return '更好的确认是收益率停止上行，信用利差不再扩大，价格重新站回短期均线。';
  if (asset.name.includes('ETF')) return '更好的确认是板块 ETF 相对 SPY/QQQ 转强，行业龙头同步企稳，MA20 偏离开始收敛。';
  return `更好的确认是价格重新站回 MA20${(values.rsi ?? 50) < 30 ? '，RSI 脱离极端超卖' : ''}，并且行业 ETF 或大盘没有继续走弱。`;
}

function macroTheme(asset: Asset, values: { change30: number | null }) {
  const change = values.change30;
  if (asset.id === 'ten_year_yield') return `近30日变化 ${change == null ? '-' : `${formatSigned(change)}%`}，收益率上行通常压制成长股、债券价格和黄金估值；回落则有利于估值修复。`;
  if (asset.id === 'credit_spread') return `信用利差走阔代表风险偏好变差，走窄代表信用压力缓和。`;
  if (asset.id === 'cpi') return `通胀降温通常有利于降息预期和估值修复，通胀粘性则会压制债券和成长资产。`;
  if (asset.id === 'unemployment') return `失业率温和上行可能强化降息预期，但快速上行会转化为经济衰退风险。`;
  return `近30日变化 ${change == null ? '-' : `${formatSigned(change)}%`}。`;
}

function numberOrNull(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function formatSigned(value: number) {
  return value > 0 ? `+${value}` : `${value}`;
}

function sortAssets(assets: Asset[], key: SortKey, desc: boolean, favoriteOrder: string[]) {
  if (key === 'favorite') {
    const order = new Map(favoriteOrder.map((id, index) => [id, index]));
    return [...assets].sort((a, b) => {
      const aFav = order.has(a.id);
      const bFav = order.has(b.id);
      if (aFav !== bFav) return aFav ? -1 : 1;
      if (aFav && bFav) return (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0);
      return String(a.category).localeCompare(String(b.category), 'zh-CN') || assetSignalScore(b) - assetSignalScore(a);
    });
  }
  const sorted = [...assets].sort((a, b) => {
    const av = sortValue(a, key);
    const bv = sortValue(b, key);
    if (typeof av === 'string' || typeof bv === 'string') return String(av).localeCompare(String(bv), 'zh-CN');
    return Number(av) - Number(bv);
  });
  return desc ? sorted.reverse() : sorted;
}

function readFavoriteOrder() {
  try {
    const parsed = JSON.parse(localStorage.getItem(FAVORITE_ORDER_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

function readCustomOrder() {
  try {
    const parsed = JSON.parse(localStorage.getItem(CUSTOM_ORDER_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

function mergeFavoriteOrder(order: string[], assets: Asset[]) {
  const assetIds = new Set(assets.map((asset) => asset.id));
  const symbolToId = new Map(assets.map((asset) => [asset.symbol, asset.id]));
  const validOrder = order.filter((id) => assetIds.has(id));
  const looksLikeOldFullCustomOrder = validOrder.length > Math.max(DEFAULT_FAVORITE_SYMBOLS.length * 2, assets.length * 0.5);
  const seeded = validOrder.length && !looksLikeOldFullCustomOrder
    ? validOrder
    : DEFAULT_FAVORITE_SYMBOLS.map((symbol) => symbolToId.get(symbol)).filter(Boolean) as string[];
  return seeded.filter((id, index) => assetIds.has(id) && seeded.indexOf(id) === index);
}

function moveAssetId(order: string[], sourceId: string, targetId: string) {
  const next = order.filter((id) => id !== sourceId);
  const targetIndex = next.indexOf(targetId);
  if (targetIndex < 0) return order;
  next.splice(targetIndex, 0, sourceId);
  return next;
}

function isFavoriteAsset(assetId: string, favoriteOrder: string[]) {
  return favoriteOrder.includes(assetId);
}

function buildCategoryGroups(assets: Asset[], favoriteOrder: string[]) {
  const counts = new Map<string, number>();
  assets.forEach((asset) => counts.set(asset.category, (counts.get(asset.category) || 0) + 1));
  const groups = [
    { key: ALL_CATEGORY, label: '全部', count: assets.length },
    { key: FAVORITE_CATEGORY, label: '收藏', count: favoriteOrder.filter((id) => assets.some((asset) => asset.id === id)).length },
    ...Array.from(counts.entries())
      .sort((a, b) => a[0].localeCompare(b[0], 'zh-CN'))
      .map(([category, count]) => ({ key: category, label: category, count })),
  ];
  return groups;
}

function filterAssetsByCategory(assets: Asset[], activeCategory: string, favoriteOrder: string[]) {
  if (activeCategory === FAVORITE_CATEGORY) {
    const favoriteIds = new Set(favoriteOrder);
    return assets.filter((asset) => favoriteIds.has(asset.id));
  }
  if (activeCategory === ALL_CATEGORY) return assets;
  return assets.filter((asset) => asset.category === activeCategory);
}

function categoryTitle(activeCategory: string, groups: Array<{ key: string; label: string; count: number }>) {
  const group = groups.find((item) => item.key === activeCategory);
  return group ? `${group.label} · ${group.count}` : '资产总览';
}

function sortValue(asset: Asset, key: SortKey): string | number {
  if (key === 'signal') return assetSignalScore(asset);
  if (key === 'category') return asset.category;
  if (key === 'symbol') return asset.symbol;
  if (key === 'price') return asset.latest_price || 0;
  return asset.snapshot?.indicators.change_30d ?? -999;
}

function assetSignalScore(asset: Asset) {
  if (!asset.snapshot) return 0;
  return asset.snapshot.scores.candidate ?? Math.max(asset.snapshot.scores.crash, asset.snapshot.scores.undervalued, asset.snapshot.scores.stabilizing);
}

function candidateTier(score?: number) {
  if ((score || 0) >= 65) return '强观察';
  if ((score || 0) >= 45) return '观察';
  return '仅记录';
}

function scoreLevel(score: number) {
  if (score >= 80) return 'hot';
  if (score >= 60) return 'warm';
  if (score >= 35) return 'watch';
  return 'quiet';
}

function scoreText(score: number, labels: [string, string, string]) {
  if (score >= 65) return labels[2];
  if (score >= 40) return labels[1];
  return labels[0];
}

function riskText(score: number) {
  if (score >= 60) return '高';
  if (score >= 35) return '中';
  return '低';
}

function riskLevel(score: number) {
  if (score >= 60) return 'hot';
  if (score >= 35) return 'warm';
  return 'quiet';
}

function positionArrow(score: number) {
  if (score >= 65) return '↓↓';
  if (score >= 40) return '↓';
  return '→';
}

function stabilityArrow(score: number) {
  if (score >= 65) return '↗';
  if (score >= 40) return '→';
  return '↘';
}

function riskArrow(score: number) {
  if (score >= 60) return '↑';
  if (score >= 35) return '→';
  return '↓';
}

function signalLabel(type: Signal['signal_type']) {
  return { crash: '黑天鹅暴跌', undervalued: '低估候选', stabilizing: '企稳观察' }[type];
}

function refreshButtonText(status: RefreshStatus | null) {
  if (!status?.running) return '开始后台检查';
  return `检查中 ${status.completed}/${status.total}`;
}

function translateRefreshMessage(message?: string) {
  if (!message) return '';
  if (message === 'Refresh queued') return '后台检查已排队';
  if (message === 'Refreshing assets') return '正在后台检查资产';
  if (message === 'Refresh complete') return '后台检查完成';
  return message.replace('Refreshing ', '正在检查 ');
}

function refreshProgressText(status: RefreshStatus | null) {
  if (!status) return '';
  if (status.waiting_source) {
    const next = status.next_request_at ? `，下次请求：${formatTime(status.next_request_at)}` : '';
    return `等待数据源：${sourceLabel(status.waiting_source)}${next}`;
  }
  if (status.current_asset) return `当前：${status.current_asset}`;
  return translateRefreshMessage(status.message);
}

function sourceLabel(source?: string) {
  return {
    alpha_vantage: 'Alpha Vantage',
    coingecko: 'CoinGecko',
    demo: '演示数据',
    cache: '缓存数据',
    cached: '缓存数据',
    cache_fresh: '缓存有效',
    cache_fallback: '回退缓存',
    binance: 'Binance',
    coinbase: 'Coinbase',
    stooq: 'Stooq',
    yahoo: 'Yahoo Finance',
    tiingo: 'Tiingo',
    polygon: 'Polygon',
    marketstack: 'Marketstack',
    twelvedata: 'Twelve Data',
    eodhd: 'EODHD',
    fmp: 'FMP',
    finnhub: 'Finnhub',
    treasury: 'Treasury.gov',
    fred: 'FRED',
  }[source || ''] || source || '-';
}

function configuredSources() {
  return ['binance', 'coinbase', 'stooq', 'yahoo', 'tiingo', 'polygon', 'marketstack', 'twelvedata', 'eodhd', 'fmp', 'finnhub', 'treasury', 'fred'];
}

function statusLabel(status?: string) {
  return {
    ok: '正常',
    degraded: '降级',
    cached: '缓存',
    cache_fresh: '缓存有效',
    cache_fallback: '回退缓存',
    waiting: '等待',
    quota_guard: '额度保护',
    demo: '演示',
    missing_key: '缺少密钥',
    failed: '失败',
  }[status || ''] || status || '-';
}

function tooltipLabel(name: unknown, source?: string) {
  return source ? `${String(name)} · ${sourceLabel(source)}` : String(name);
}

function formatAssetValue(value: number | undefined, asset?: Asset) {
  if (value == null || Number.isNaN(value)) return '-';
  if (isPercentMacro(asset)) return `${formatNumber(value, 2)}%`;
  if (isIndexMacro(asset)) return formatNumber(value, 3);
  return formatPrice(value);
}

function formatPrice(value?: number) {
  if (value == null || Number.isNaN(value)) return '-';
  return `$${formatNumber(value, value > 1000 ? 0 : 2)}`;
}

function formatAxisValue(value: number, asset?: Asset) {
  if (Number.isNaN(value)) return '-';
  return formatAssetValue(value, asset);
}

function formatNumber(value: number, maximumFractionDigits: number) {
  return new Intl.NumberFormat('en-US', { maximumFractionDigits }).format(value);
}

function isPercentMacro(asset?: Asset) {
  if (!asset || asset.source !== 'fred') return false;
  return ['fed_funds', 'ten_year_yield', 'unemployment', 'credit_spread'].includes(asset.id);
}

function isIndexMacro(asset?: Asset) {
  return Boolean(asset?.source === 'fred' && !isPercentMacro(asset));
}

function formatTime(value?: string) {
  if (!value) return '-';
  return new Date(value).toLocaleString('zh-CN', { hour12: false });
}

function shortDate(value: string) {
  return new Date(value).toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
}

function fullDate(value: string) {
  return new Date(value).toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' });
}

createRoot(document.getElementById('root')!).render(<App />);


