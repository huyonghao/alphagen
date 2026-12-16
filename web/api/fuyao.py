"""
同花顺金融数据服务（fuyao / hithink-finance）取数适配层。

把 fuyao 的 REST API 封装成平台内部的纯函数，供 Web 数据管理页调用：
  - 标的检索：GET /api/meta/tickers/search?q=...&limit=...
  - A股历史K线：GET /api/a-share/prices/historical?thscode=...&interval=1d&start=<ms>&end=<ms>&adjust=forward

设计约束（遵守项目铁律与安全要求）：
  1. 零新增依赖：用 Python 标准库 urllib，不引入 requests。
  2. API Key（以及所有用户参数/常量）一律由前端传入：后端绝不读取环境变量、
     绝不提供隐藏默认值、绝不写日志、绝不落盘、绝不作为响应回显。
  3. 响应信封统一为 {code, message, request_id, data}，code!=0 即业务错误。
  4. HTTP 访问点收敛到 _http_get 单函数，单测用 monkeypatch 替换，永不真连外网。
  5. 毫秒时间戳按 Asia/Shanghai（UTC+8）解释为 yyyy-MM-dd，与平台日期列一致。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

BASE_URL = "https://fuyao.aicubes.cn"
PATH_SEARCH = "/api/meta/tickers/search"
PATH_TICKER_LIST = "/api/meta/tickers/list"
PATH_HISTORICAL = "/api/a-share/prices/historical"
PATH_HISTORICAL_BATCH = "/api/a-share/prices/historical-batch"
PATH_SNAPSHOT = "/api/a-share/prices/snapshot"
PATH_INDEX_HISTORICAL = "/api/a-share-index/prices/historical"
PATH_INDEX_HISTORICAL_BATCH = "/api/a-share-index/prices/historical-batch"
PATH_INDEX_SNAPSHOT = "/api/a-share-index/prices/snapshot"
PATH_FUND_HISTORICAL = "/api/fund/market/historical"
PATH_FUND_HISTORICAL_BATCH = "/api/fund/market/historical-batch"
PATH_FUND_SNAPSHOT = "/api/fund/market/snapshot"
PATH_FUTURES_DAILY = "/api/futures/prices/daily"
PATH_FUTURES_INTRADAY = "/api/futures/prices/intraday"
PATH_OPTIONS_DAILY = "/api/options/prices/daily"
PATH_OPTIONS_INTRADAY = "/api/options/prices/intraday"

# 与 fuyao 文档对齐的资产类型枚举（行情能力覆盖范围）
ASSET_TYPES = (
    "a-share", "a-share-index", "fund-etf", "fund-lof",
    "futures", "futures-commodity-index", "options",
)
HISTORY_ASSET_TYPES = {
    "a-share", "a-share-index", "fund-etf",
    "futures", "futures-commodity-index", "options",
}
SNAPSHOT_ASSET_TYPES = {"a-share", "a-share-index", "fund-etf", "fund-lof"}
INTRADAY_ASSET_TYPES = {"futures", "futures-commodity-index", "options"}
SEARCH_ASSET_TYPES = (
    "a-share", "a-share-index", "fund-otc", "fund-etf", "fund-lof",
    "fund-reits", "forex", "futures", "futures-commodity-index", "options",
)
EXCHANGES = ("SH", "SZ", "BJ", "CFFEX", "SHFE", "INE", "DCE", "CZCE", "GFEX", "SSE", "SZSE")

# 中国 A 股统一 UTC+8，无夏令时；用固定偏移避免 zoneinfo 时区库依赖。
CST = timezone(timedelta(hours=8))

# 单个上游响应的最大字节数（防异常/超大响应拖垮内存），与请求体上限思路一致。
MAX_RESPONSE_BYTES = 16 * 1024 * 1024

# 可注入的 HTTP GET 函数签名：(url, headers, timeout) -> dict
HttpGet = Callable[[str, Dict[str, str], int], Dict[str, Any]]


class FuyaoError(RuntimeError):
    """fuyao 取数的统一异常：对外只暴露 message 与上游 code，不含任何 key。"""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


def normalize_api_key(explicit: Optional[str]) -> Optional[str]:
    """规范化前端传入的 API Key。唯一读取源是前端参数，绝无环境变量/默认值回退。

    空值返回 None；调用方应据此返回 400，由用户在前端填入 Key 后重试。
    """
    if explicit and str(explicit).strip():
        return str(explicit).strip()
    return None


def mask_key(key: Optional[str]) -> str:
    """给前端展示的掩码，首尾各留 3 位；空 key 返回空串。绝不返回完整 key。"""
    if not key:
        return ""
    s = str(key)
    if len(s) <= 6:
        return "***"
    return s[:3] + "***" + s[-3:]


def date_to_ms(date_str: str, *, end_of_day: bool = False) -> int:
    """yyyy-MM-dd -> 毫秒 Unix 时间戳（Asia/Shanghai 零点；end_of_day 取当日 23:59:59.999）。"""
    d = datetime.strptime(str(date_str).strip()[:10], "%Y-%m-%d")
    if end_of_day:
        d = d.replace(hour=23, minute=59, second=59, microsecond=999000)
    return int(d.replace(tzinfo=CST).timestamp() * 1000)


def ms_to_date(ms: Optional[int]) -> str:
    """毫秒 Unix 时间戳 -> yyyy-MM-dd（Asia/Shanghai）。None 返回空串。"""
    if ms is None:
        return ""
    return datetime.fromtimestamp(int(ms) / 1000, tz=CST).strftime("%Y-%m-%d")


def ms_to_datetime(ms: Optional[int]) -> str:
    """毫秒 Unix 时间戳 -> yyyy-MM-dd HH:MM:SS（Asia/Shanghai）。None 返回空串。"""
    if ms is None:
        return ""
    return datetime.fromtimestamp(int(ms) / 1000, tz=CST).strftime("%Y-%m-%d %H:%M:%S")


def _today_str() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d")


def _safe_date_to_ms(date_str: str, *, end_of_day: bool = False, field: str = "日期") -> int:
    try:
        return date_to_ms(date_str, end_of_day=end_of_day)
    except (ValueError, TypeError) as ex:
        raise FuyaoError(f"{field}格式错误（应为 yyyy-MM-dd）: {date_str!r}") from ex


def _code_list(thscodes: str | Sequence[str]) -> List[str]:
    if isinstance(thscodes, str):
        raws = thscodes.split(",")
    else:
        raws = list(thscodes)
    return [str(c).strip().upper() for c in raws if str(c).strip()]


def _http_get(url: str, headers: Dict[str, str], timeout: int) -> Dict[str, Any]:
    """唯一的真实 HTTP 出口。单测通过 monkeypatch 本函数避免联网。"""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # 分块读取并累计，超限立即中止，避免一次性 read() 把超大响应读进内存
            chunks: List[bytes] = []
            total = 0
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise FuyaoError(
                        f"上游响应超过 {MAX_RESPONSE_BYTES // (1024 * 1024)}MB 上限，已中止"
                    )
                chunks.append(chunk)
            raw = b"".join(chunks).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as ex:
        raise FuyaoError(f"HTTP {ex.code}: {ex.reason}") from ex
    except urllib.error.URLError as ex:
        raise FuyaoError(f"网络错误: {ex.reason}") from ex
    try:
        parsed = json.loads(raw)
    except Exception as ex:  # noqa: BLE001 - 上游可能返回 HTML 错误页
        raise FuyaoError(f"响应非 JSON: {raw[:120]}") from ex
    if not isinstance(parsed, dict):
        raise FuyaoError("响应信封格式错误（非对象）")
    return parsed


def _call(
    path: str,
    params: Dict[str, Any],
    api_key: Optional[str],
    http_get: HttpGet,
    timeout: int = 30,
) -> Dict[str, Any]:
    """带鉴权调用一个 REST 端点，解信封并返回 data；code!=0 抛 FuyaoError。"""
    if not api_key:
        raise FuyaoError("未配置 API Key：请在页面填入 API Key 后重试（本次使用，不会保存）")
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = f"{BASE_URL}{path}?{query}"
    # key 只放在请求头，绝不拼进 URL/日志/异常消息
    env = http_get(url, {"X-api-key": api_key, "Accept": "application/json"}, timeout)
    code = env.get("code")
    if code not in (0, "0", None):
        raise FuyaoError(f"上游业务错误 code={code}: {env.get('message', '')}", code=code)
    data = env.get("data")
    return data if isinstance(data, dict) else {}


def search_tickers(
    q: str,
    api_key: Optional[str],
    limit: int = 10,
    http_get: Optional[HttpGet] = None,
    timeout: int = 30,
    *,
    exchange: str = "",
    asset_type: str = "",
) -> List[Dict[str, Any]]:
    """标的检索：按名称 / ticker / thscode 跨市场消歧，支持交易所与资产类型过滤。"""
    if not q or not str(q).strip():
        return []
    params: Dict[str, Any] = {"q": str(q).strip(), "limit": max(1, min(50, int(limit)))}
    ex = str(exchange or "").strip().upper()
    if ex:
        if ex not in EXCHANGES:
            raise FuyaoError(f"不支持的交易所过滤 {exchange!r}，可选: {', '.join(EXCHANGES)}")
        params["exchange"] = ex
    at = ",".join(x.strip() for x in str(asset_type or "").split(",") if x.strip())
    if at:
        bad = [x for x in at.split(",") if x not in SEARCH_ASSET_TYPES]
        if bad:
            raise FuyaoError(f"不支持的资产类型 {bad!r}，可选: {', '.join(SEARCH_ASSET_TYPES)}")
        params["asset_type"] = at
    getter = http_get or _http_get
    data = _call(PATH_SEARCH, params, api_key, getter, timeout)
    out: List[Dict[str, Any]] = []
    for it in data.get("item") or []:
        if not isinstance(it, dict):
            continue
        out.append({
            "thscode": it.get("thscode", ""),
            "ticker": it.get("ticker", ""),
            "name": it.get("name", ""),
            "exchange": it.get("exchange") or "",
            "asset_type": it.get("asset_type", ""),
            "currency": it.get("currency") or "CNY",
            "list_date": it.get("list_date") or "",
            "end_date": it.get("end_date") or "",
            "last_trade_date": it.get("last_trade_date") or "",
            "last_delivery_date": it.get("last_delivery_date") or "",
        })
    return out


def _bar_row(
    it: Dict[str, Any],
    *,
    date_key: str = "date_ms",
    intraday: bool = False,
) -> Optional[Dict[str, Any]]:
    """把 fuyao K 线记录映射成平台标准 OHLCV 行；空收盘价（停牌）返回 None。"""
    close = it.get("close_price")
    if close is None:
        return None
    o = it.get("open_price")
    h = it.get("high_price")
    low = it.get("low_price")
    volume = it.get("volume")
    amount = it.get("turnover")
    vwap: Optional[float] = None
    try:
        if amount is not None and volume and float(volume) > 0:
            vwap = float(amount) / float(volume)
    except (TypeError, ValueError):
        vwap = None
    if vwap is None:
        triple = [x for x in (o, h, low) if x is not None]
        vwap = sum(float(x) for x in triple) / len(triple) if triple else float(close)
    raw_date = it.get(date_key)
    row: Dict[str, Any] = {
        "date": ms_to_datetime(raw_date) if intraday else ms_to_date(raw_date),
        "open": o, "high": h, "low": low, "close": close,
        "volume": volume, "amount": amount, "vwap": round(float(vwap), 6),
    }
    if it.get("open_interest") is not None:
        row["open_interest"] = it.get("open_interest")
    return row


def _map_bars(items: Any, *, date_key: str = "date_ms") -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        row = _bar_row(it, date_key=date_key)
        if row is not None:
            rows.append(row)
    return rows


def _parse_window(start: str, end: str, *, asset_type: str) -> tuple[Optional[int], Optional[int]]:
    """解析起止日期。期货/期权允许同时留空（上游返回最近 100 根）。"""
    start_s = str(start or "").strip()
    end_s = str(end or "").strip()
    if asset_type in {"futures", "futures-commodity-index", "options"}:
        if not start_s and not end_s:
            return None, None
        if start_s and not end_s:
            end_s = _today_str()
        if end_s and not start_s:
            raise FuyaoError("期货/期权 K 线：起始日期与结束日期需同时提供或同时留空（同时留空取最近 100 根）")
    else:
        if not start_s:
            raise FuyaoError(f"{asset_type} 历史行情必须填写起始日期")
        if not end_s:
            end_s = _today_str()
    start_ms = _safe_date_to_ms(start_s, field="起始日期")
    end_ms = _safe_date_to_ms(end_s, end_of_day=True, field="结束日期")
    if end_ms < start_ms:
        raise FuyaoError("结束日期不能早于起始日期")
    return start_ms, end_ms


def _call_history_single(
    asset_type: str,
    thscode: str,
    start: str,
    end: str,
    api_key: Optional[str],
    *,
    adjust: str = "forward",
    interval: str = "1d",
    getter: HttpGet,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    code = str(thscode or "").strip().upper()
    if not code:
        raise FuyaoError("thscode 不能为空")
    if "," in code:
        raise FuyaoError("单标的拉取 thscode 不能包含逗号；多标的请开启批量模式（batch）")
    if interval not in ("1d", "1w", "1mo"):
        raise FuyaoError(f"不支持的 K 线周期 {interval!r}，可选 1d/1w/1mo")

    if asset_type == "a-share":
        if adjust not in ("none", "forward", "backward"):
            raise FuyaoError(f"不支持的复权方式 {adjust!r}，可选 none/forward/backward")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        # 单标的接口上游仅支持 1d；周/月线走批量接口（单代码）以真正支持 1w/1mo
        if interval != "1d":
            data = _call(PATH_HISTORICAL_BATCH, {
                "thscodes": code, "interval": interval,
                "start": start_ms, "end": end_ms, "adjust": adjust,
            }, api_key, getter, timeout)
            rows = [{k: v for k, v in r.items() if k != "instrument"}
                    for r in _map_batch_groups(data.get("item"))]
        else:
            data = _call(PATH_HISTORICAL, {
                "thscode": code, "interval": interval,
                "start": start_ms, "end": end_ms, "adjust": adjust,
            }, api_key, getter, timeout)
            rows = _map_bars(data.get("item"))
        if not rows:
            raise FuyaoError(f"标的 {code} 在 {start}~{end} 区间无 K 线数据")
        return rows

    if asset_type == "a-share-index":
        if interval != "1d":
            raise FuyaoError("A 股/同花顺指数历史 K 线仅支持 1d 日线（上游限制）")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        data = _call(PATH_INDEX_HISTORICAL, {
            "thscode": code, "interval": "1d", "start": start_ms, "end": end_ms,
        }, api_key, getter, timeout)
        rows = _map_bars(data.get("item"))
        if not rows:
            raise FuyaoError(f"指数 {code} 在 {start}~{end} 区间无 K 线数据（最多近 5 年）")
        return rows

    if asset_type == "fund-etf":
        if interval != "1d":
            raise FuyaoError("场内 ETF 历史日线仅支持 1d（上游限制）")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        data = _call(PATH_FUND_HISTORICAL, {
            "thscode": code, "interval": "1d", "start": start_ms, "end": end_ms,
        }, api_key, getter, timeout)
        rows = _map_bars(data.get("item"))
        if not rows:
            raise FuyaoError(f"ETF {code} 在 {start}~{end} 区间无 K 线数据（仅支持 ETF，最多近 5 年）")
        return rows

    if asset_type in {"futures", "futures-commodity-index"}:
        if interval != "1d":
            raise FuyaoError("期货 K 线端外仅支持日线（day_1）")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        params: Dict[str, Any] = {"thscode": code, "time_period": "day_1"}
        if start_ms is not None and end_ms is not None:
            params.update({"start": start_ms, "end": end_ms})
        data = _call(PATH_FUTURES_DAILY, params, api_key, getter, timeout)
        rows = _map_bars(data.get("item"), date_key="timestamp")
        if not rows:
            raise FuyaoError(f"期货标的 {code} 无 K 线数据")
        return rows

    if asset_type == "options":
        if interval != "1d":
            raise FuyaoError("期权 K 线端外仅支持日线（day_1）")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        params = {"thscode": code, "time_period": "day_1"}
        if start_ms is not None and end_ms is not None:
            params.update({"start": start_ms, "end": end_ms})
        data = _call(PATH_OPTIONS_DAILY, params, api_key, getter, timeout)
        rows = _map_bars(data.get("item"), date_key="timestamp")
        if not rows:
            raise FuyaoError(f"期权标的 {code} 无 K 线数据")
        return rows

    raise FuyaoError(f"资产类型 {asset_type!r} 不支持历史 K 线，可选: {', '.join(sorted(HISTORY_ASSET_TYPES))}")


def _map_batch_groups(groups: Any) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        code = str(group.get("thscode") or "").strip()
        for row in _map_bars(group.get("item")):
            row = dict(row)
            row["instrument"] = code
            rows.append(row)
    return rows


def fetch_ohlcv(
    thscode: str,
    start: str,
    end: str,
    api_key: Optional[str],
    adjust: str = "forward",
    interval: str = "1d",
    http_get: Optional[HttpGet] = None,
    timeout: int = 30,
    *,
    asset_type: str = "a-share",
) -> List[Dict[str, Any]]:
    """按资产类型拉单只标的历史 K 线，转成平台标准 OHLCV 行（含 amount/vwap）。

    支持：a-share / a-share-index / fund-etf / futures / futures-commodity-index / options。
    """
    getter = http_get or _http_get
    return _call_history_single(
        asset_type, thscode, start, end, api_key,
        adjust=adjust, interval=interval, getter=getter, timeout=timeout,
    )


def fetch_ohlcv_batch(
    asset_type: str,
    thscodes: str | Sequence[str],
    start: str,
    end: str,
    api_key: Optional[str],
    *,
    adjust: str = "forward",
    interval: str = "1d",
    http_get: Optional[HttpGet] = None,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    """批量历史 K 线 → 横截面面板行（含 instrument 列），单次最多 10 个代码。"""
    codes = _code_list(thscodes)
    if not codes:
        raise FuyaoError("批量历史 K 线至少需要一个 thscode")
    if len(codes) > 10:
        raise FuyaoError(f"批量历史 K 线单次最多 10 个代码，当前 {len(codes)} 个")
    if interval not in ("1d", "1w", "1mo"):
        raise FuyaoError(f"不支持的 K 线周期 {interval!r}，可选 1d/1w/1mo")
    joined = ",".join(codes)
    getter = http_get or _http_get

    if asset_type == "a-share":
        if adjust not in ("none", "forward", "backward"):
            raise FuyaoError(f"不支持的复权方式 {adjust!r}，可选 none/forward/backward")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        data = _call(PATH_HISTORICAL_BATCH, {
            "thscodes": joined, "interval": interval,
            "start": start_ms, "end": end_ms, "adjust": adjust,
        }, api_key, getter, timeout)
    elif asset_type == "a-share-index":
        if interval != "1d":
            raise FuyaoError("A 股/同花顺指数批量历史 K 线仅支持 1d")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        data = _call(PATH_INDEX_HISTORICAL_BATCH, {
            "thscodes": joined, "interval": "1d", "start": start_ms, "end": end_ms,
        }, api_key, getter, timeout)
    elif asset_type == "fund-etf":
        if interval != "1d":
            raise FuyaoError("场内 ETF 批量历史日线仅支持 1d")
        start_ms, end_ms = _parse_window(start, end, asset_type=asset_type)
        data = _call(PATH_FUND_HISTORICAL_BATCH, {
            "thscodes": joined, "interval": "1d", "start": start_ms, "end": end_ms,
        }, api_key, getter, timeout)
    else:
        raise FuyaoError(
            f"资产类型 {asset_type!r} 不支持批量历史 K 线，可选: a-share / a-share-index / fund-etf"
        )
    rows = _map_batch_groups(data.get("item"))
    if not rows:
        raise FuyaoError(f"{asset_type} 批量标的在 {start}~{end} 区间无 K 线数据")
    return rows


def fetch_snapshot(
    asset_type: str,
    thscodes: str | Sequence[str],
    api_key: Optional[str],
    *,
    http_get: Optional[HttpGet] = None,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    """行情快照 → 标准 OHLCV 单行（多标的自动带 instrument 列）。

    支持：a-share / a-share-index / fund-etf / fund-lof（ETF/LOF 快照同一上游接口）。
    """
    if asset_type not in SNAPSHOT_ASSET_TYPES:
        raise FuyaoError(
            f"资产类型 {asset_type!r} 不支持快照，可选: {', '.join(sorted(SNAPSHOT_ASSET_TYPES))}"
        )
    codes = _code_list(thscodes)
    if not codes:
        raise FuyaoError("快照查询至少需要一个 thscode")
    if len(codes) > 100:
        raise FuyaoError(f"快照单次最多 100 个代码，当前 {len(codes)} 个")
    joined = ",".join(codes)
    getter = http_get or _http_get
    if asset_type == "a-share":
        data = _call(PATH_SNAPSHOT, {"thscodes": joined}, api_key, getter, timeout)
    elif asset_type == "a-share-index":
        data = _call(PATH_INDEX_SNAPSHOT, {"thscodes": joined}, api_key, getter, timeout)
    else:
        data = _call(PATH_FUND_SNAPSHOT, {"thscode": joined}, api_key, getter, timeout)

    snap_date = ms_to_date(data.get("timestamp")) or _today_str()
    rows: List[Dict[str, Any]] = []
    for it in data.get("item") or []:
        if not isinstance(it, dict):
            continue
        close = it.get("last_price")
        if close is None:
            continue
        o = it.get("open_price")
        h = it.get("high_price")
        low = it.get("low_price")
        volume = it.get("volume")
        amount = it.get("turnover")
        triple = [float(x) for x in (o, h, low, close) if x is not None]
        vwap = None
        try:
            if amount is not None and volume and float(volume) > 0:
                vwap = float(amount) / float(volume)
        except (TypeError, ValueError):
            vwap = None
        if vwap is None:
            vwap = sum(triple) / len(triple) if triple else float(close)
        row: Dict[str, Any] = {
            "date": snap_date,
            "open": o if o is not None else close,
            "high": h if h is not None else close,
            "low": low if low is not None else close,
            "close": close,
            "volume": volume,
            "amount": amount,
            "vwap": round(float(vwap), 6),
        }
        if len(codes) > 1:
            row["instrument"] = str(it.get("thscode") or "")
        for src, dst in (
            ("prev_price", "prev_close"),
            ("price_change", "price_change"),
            ("price_change_ratio_pct", "price_change_ratio_pct"),
            ("turnover_ratio_pct", "turnover_ratio_pct"),
            ("price_amplitude_ratio_pct", "price_amplitude_ratio_pct"),
        ):
            if it.get(src) is not None:
                row[dst] = it.get(src)
        rows.append(row)
    if not rows:
        raise FuyaoError(f"{asset_type} 快照无有效报价（请检查 thscode 是否属于该资产类型）")
    return rows


def fetch_intraday(
    asset_type: str,
    thscode: str,
    api_key: Optional[str],
    *,
    session: str = "intraday",
    trade_date: str = "0",
    http_get: Optional[HttpGet] = None,
    timeout: int = 30,
) -> List[Dict[str, Any]]:
    """期货/期权分时行情 → 单点 OHLC 序列（O=H=L=C=price，date 带时分秒）。"""
    if asset_type not in INTRADAY_ASSET_TYPES:
        raise FuyaoError(
            f"资产类型 {asset_type!r} 不支持分时行情，可选: {', '.join(sorted(INTRADAY_ASSET_TYPES))}"
        )
    code = str(thscode or "").strip().upper()
    if not code:
        raise FuyaoError("thscode 不能为空")
    if "," in code:
        raise FuyaoError("分时行情仅支持单个 thscode")
    if session not in ("pre_market", "intraday", "post_market"):
        raise FuyaoError(f"不支持的分时阶段 {session!r}，可选 pre_market/intraday/post_market")
    td = str(trade_date if trade_date is not None else "0").strip()
    if td not in ("", "0"):
        raise FuyaoError("fuyao 端外分时仅支持当前交易日（trade_date=0）")
    params: Dict[str, Any] = {"thscode": code, "session": session}
    if td:
        params["trade_date"] = td
    path = PATH_FUTURES_INTRADAY if asset_type in {"futures", "futures-commodity-index"} else PATH_OPTIONS_INTRADAY
    getter = http_get or _http_get
    data = _call(path, params, api_key, getter, timeout)
    rows: List[Dict[str, Any]] = []
    for it in data.get("item") or []:
        if not isinstance(it, dict):
            continue
        price = it.get("price")
        if price is None:
            continue
        ts = it.get("timestamp")
        rows.append({
            "date": ms_to_datetime(ts),
            "open": price, "high": price, "low": price, "close": price,
            "volume": it.get("volume"),
            "amount": it.get("turnover"),
            "vwap": round(float(price), 6),
        })
    if not rows:
        raise FuyaoError(f"{code} 无分时数据（fuyao 端外仅支持当前交易日）")
    return rows
