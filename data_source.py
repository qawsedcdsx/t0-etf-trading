#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一数据获取层
==============

把原来散落在 stock_updater.py 与 routes/stock.py 里的数据抓取逻辑收敛到一处：

  * 统一 HTTP 客户端（共享 Session、超时、瞬态错误自动重试）
  * 统一 TTL 缓存工具（替代 search / kline 各自手写的 dict + lock）
  * 纯函数 parse_tencent_quote，腾讯行情字段只解析一遍，行情接口与搜索共用
  * K 线多源降级（腾讯 ifzq 被限流时切新浪）集中维护
  * 搜索、自选股分组、行情编排都在这里

对外契约（返回字段 / URL）保持不变，stock_updater.py 与 routes/stock.py
只做 re-export / 路由层调用。本模块不依赖任何新增第三方库（requests 已存在）。
"""

import os
import re
import json
import time
import threading
from datetime import datetime

import requests

# 项目根目录（stock_updater.py 也在根目录，两者保持一致）
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_env():
    """读取项目根目录下的 .env 文件，把配置写入环境变量（不覆盖已存在的）"""
    env_path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


load_env()

# =========================================================================
# 品种池
# =========================================================================

# 自选股列表：T+0 ETF（当日买入可当日卖出，整体按 T+0 交易）
STOCKS = [
    # ===== 跨境 ETF / QDII（T+0）=====
    {"code": "513050", "name": "中概互联网ETF易方达", "category": "跨境"},
    {"code": "513100", "name": "纳指ETF国泰", "category": "跨境"},
    {"code": "159941", "name": "纳指ETF广发", "category": "跨境"},
    {"code": "159509", "name": "纳指科技ETF景顺", "category": "跨境"},
    {"code": "513500", "name": "标普500ETF博时", "category": "跨境"},
    {"code": "513300", "name": "纳斯达克ETF华夏", "category": "跨境"},
    {"code": "513180", "name": "恒生科技ETF华夏", "category": "跨境"},
    {"code": "159740", "name": "恒生科技ETF大成", "category": "跨境"},
    {"code": "159920", "name": "恒生ETF华夏", "category": "跨境"},
    {"code": "513660", "name": "恒生ETF华夏", "category": "跨境"},
    {"code": "513600", "name": "恒生指数ETF南方", "category": "跨境"},
    {"code": "513330", "name": "恒生互联网ETF华夏", "category": "跨境"},
    {"code": "159792", "name": "港股通互联网ETF富国", "category": "跨境"},
    {"code": "513090", "name": "香港证券ETF易方达", "category": "跨境"},
    {"code": "513880", "name": "日经225ETF华安", "category": "跨境"},
    {"code": "159866", "name": "日经ETF工银", "category": "跨境"},
    {"code": "513520", "name": "日经ETF华夏", "category": "跨境"},
    {"code": "513000", "name": "日经225ETF易方达", "category": "跨境"},
    {"code": "513030", "name": "德国ETF华安", "category": "跨境"},
    {"code": "513080", "name": "法国ETF华安", "category": "跨境"},
    {"code": "513310", "name": "中韩半导体ETF华泰柏瑞", "category": "跨境"},
    {"code": "159605", "name": "中概互联ETF广发", "category": "跨境"},
    {"code": "159607", "name": "中概互联网ETF嘉实", "category": "跨境"},
    {"code": "513130", "name": "恒生科技ETF华泰柏瑞", "category": "跨境"},
    {"code": "513380", "name": "恒生科技ETF广发", "category": "跨境"},
    {"code": "513890", "name": "恒生科技ETF摩根", "category": "跨境"},
    {"code": "159741", "name": "恒生科技ETF嘉实", "category": "跨境"},
    {"code": "159742", "name": "恒生科技ETF博时", "category": "跨境"},
    {"code": "513320", "name": "港股通新经济ETF易方达", "category": "跨境"},
    {"code": "159688", "name": "恒生互联网ETF华安", "category": "跨境"},
    {"code": "159954", "name": "恒生中国企业ETF南方", "category": "跨境"},
    {"code": "513280", "name": "恒生生物科技ETF汇添富", "category": "跨境"},
    {"code": "159726", "name": "港股通红利ETF华夏", "category": "跨境"},
    {"code": "159691", "name": "港股红利ETF工银", "category": "跨境"},
    {"code": "513630", "name": "港股低波红利ETF摩根", "category": "跨境"},
    {"code": "513070", "name": "港股通消费ETF易方达", "category": "跨境"},
    {"code": "513230", "name": "港股通消费ETF华夏", "category": "跨境"},
    {"code": "159735", "name": "港股消费ETF银华", "category": "跨境"},
    {"code": "159750", "name": "港股科技50ETF招商", "category": "跨境"},
    {"code": "159632", "name": "纳斯达克ETF华安", "category": "跨境"},
    {"code": "513110", "name": "纳指ETF华泰柏瑞", "category": "跨境"},
    {"code": "159501", "name": "纳指ETF嘉实", "category": "跨境"},
    {"code": "159696", "name": "纳指ETF易方达", "category": "跨境"},
    {"code": "513390", "name": "纳指100ETF博时", "category": "跨境"},
    {"code": "513870", "name": "纳指ETF富国", "category": "跨境"},
    {"code": "159687", "name": "亚太精选ETF南方", "category": "跨境"},
    {"code": "164824", "name": "印度基金LOF", "category": "跨境"},
    # ===== 商品 ETF / LOF（T+0）=====
    {"code": "518880", "name": "黄金ETF华安", "category": "商品"},
    {"code": "159934", "name": "黄金ETF易方达", "category": "商品"},
    {"code": "159937", "name": "黄金ETF博时", "category": "商品"},
    {"code": "518800", "name": "黄金ETF国泰", "category": "商品"},
    {"code": "518860", "name": "上海金ETF建信", "category": "商品"},
    {"code": "159830", "name": "金ETF天弘", "category": "商品"},
    {"code": "518680", "name": "金ETF富国", "category": "商品"},
    {"code": "159834", "name": "金ETF南方", "category": "商品"},
    {"code": "159985", "name": "豆粕ETF华夏", "category": "商品"},
    {"code": "159980", "name": "有色ETF大成", "category": "商品"},
    {"code": "159981", "name": "能源化工ETF建信", "category": "商品"},
    {"code": "161226", "name": "国投白银LOF", "category": "商品"},
    {"code": "501018", "name": "南方原油LOF", "category": "商品"},
    {"code": "161129", "name": "原油LOF易方达", "category": "商品"},
    {"code": "160723", "name": "嘉实原油LOF", "category": "商品"},
    {"code": "160416", "name": "石油基金LOF", "category": "商品"},
    {"code": "162411", "name": "华宝油气LOF", "category": "商品"},
    {"code": "162719", "name": "石油LOF", "category": "商品"},
    {"code": "159518", "name": "标普油气ETF嘉实", "category": "商品"},
    {"code": "513350", "name": "标普油气ETF富国", "category": "商品"},
    # ===== 债券 ETF（T+0）=====
    {"code": "511010", "name": "国债ETF国泰", "category": "债券"},
    {"code": "511260", "name": "十年国债ETF国泰", "category": "债券"},
    {"code": "511020", "name": "国债ETF平安", "category": "债券"},
    {"code": "511090", "name": "30年国债ETF鹏扬", "category": "债券"},
    {"code": "511130", "name": "30年国债ETF博时", "category": "债券"},
    {"code": "511220", "name": "城投债ETF海富通", "category": "债券"},
    {"code": "511270", "name": "10年地方债ETF海富通", "category": "债券"},
    {"code": "511060", "name": "5年地方债ETF海富通", "category": "债券"},
    {"code": "159972", "name": "5年地方债ETF鹏华", "category": "债券"},
    {"code": "159816", "name": "0-4年地方债ETF鹏华", "category": "债券"},
    {"code": "511380", "name": "可转债ETF博时", "category": "债券"},
    {"code": "511180", "name": "可转债ETF海富通", "category": "债券"},
    {"code": "511360", "name": "短融ETF海富通", "category": "债券"},
    {"code": "511520", "name": "政金债ETF富国", "category": "债券"},
    {"code": "511580", "name": "国债政金债ETF招商", "category": "债券"},
    {"code": "159649", "name": "国开债ETF华安", "category": "债券"},
    {"code": "159650", "name": "国开债ETF博时", "category": "债券"},
    {"code": "511280", "name": "中期信用ETF", "category": "债券"},
    {"code": "511210", "name": "上证企业债30ETF", "category": "债券"},
    {"code": "511030", "name": "公司债ETF平安", "category": "债券"},
    {"code": "159926", "name": "国债ETF", "category": "债券"},
    # ===== 货币 ETF（T+0）=====
    {"code": "511880", "name": "银华日利ETF", "category": "货币"},
    {"code": "511990", "name": "华宝添益ETF", "category": "货币"},
    {"code": "511660", "name": "货币ETF建信", "category": "货币"},
    {"code": "511700", "name": "货币ETF平安", "category": "货币"},
    {"code": "511810", "name": "货币ETF南方", "category": "货币"},
    {"code": "511900", "name": "富国货币ETF", "category": "货币"},
    {"code": "511620", "name": "货币ETF国泰", "category": "货币"},
    {"code": "511930", "name": "货币ETF国联", "category": "货币"},
    {"code": "511800", "name": "易方达货币ETF", "category": "货币"},
    {"code": "511680", "name": "安信货币", "category": "货币"},
    {"code": "511600", "name": "华安日日鑫ETF", "category": "货币"},
    {"code": "511850", "name": "招商财富宝ETF", "category": "货币"},
    {"code": "159001", "name": "货币ETF易方达", "category": "货币"},
    {"code": "159003", "name": "招商快线ETF", "category": "货币"},
    {"code": "159005", "name": "快钱ETF汇添富", "category": "货币"},
]

# 请求头
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://finance.sina.com.cn",
}

TUSHARE_URL = "https://api.tushare.pro"
REQUEST_TIMEOUT = 8

# Tushare token（留空则跳过 Tushare 数据源）
TUSHARE_TOKEN = os.environ.get("TUSHARE_TOKEN", "").strip()

# 股票名称映射，便于接口没返回名称时兜底
NAME_MAP = {s["code"]: s["name"] for s in STOCKS}
# 品种类型映射（跨境 / 商品 / 债券 / 货币）
CATEGORY_MAP = {s["code"]: s.get("category", "") for s in STOCKS}


# =========================================================================
# 统一 HTTP 客户端：共享 Session + 超时 + 瞬态错误重试
# =========================================================================

_session = requests.Session()
_session.headers.update(HEADERS)

_RETRIES = 2               # 失败后最多重试 2 次（共 3 次尝试）
_RETRY_BACKOFF = 0.4       # 退避基数（秒），第 n 次重试等待 n * 基数
_TRANSIENT = (requests.exceptions.ConnectionError, requests.exceptions.Timeout)


def _is_retryable(exc):
    """连接/超时错误，或 5xx 服务端错误才重试；4xx 客户端错误不重试"""
    if isinstance(exc, _TRANSIENT):
        return True
    if isinstance(exc, requests.exceptions.HTTPError):
        resp = getattr(exc, "response", None)
        return resp is not None and resp.status_code >= 500
    return False


def _request(method, url, *, params=None, json=None, timeout=REQUEST_TIMEOUT,
             retries=_RETRIES):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = _session.request(method, url, params=params, json=json, timeout=timeout)
            resp.raise_for_status()
            return resp
        except requests.exceptions.RequestException as exc:
            last_exc = exc
            if attempt < retries and _is_retryable(exc):
                time.sleep(_RETRY_BACKOFF * (attempt + 1))
                continue
            raise
    # 理论上不会走到这里
    raise last_exc  # pragma: no cover


def http_get(url, *, params=None, timeout=REQUEST_TIMEOUT, retries=_RETRIES):
    return _request("GET", url, params=params, timeout=timeout, retries=retries)


def http_post(url, *, json=None, timeout=REQUEST_TIMEOUT, retries=_RETRIES):
    return _request("POST", url, json=json, timeout=timeout, retries=retries)


def decode_gbk(resp):
    """腾讯 / 新浪行情接口返回 gbk 编码"""
    return resp.content.decode("gbk", errors="ignore")


# =========================================================================
# 统一 TTL 缓存（替代各处手写的 dict + threading.Lock）
# =========================================================================

class TTLCache:
    """带过期时间与容量上限的线程安全缓存。

    get 命中且未过期返回值；set 时可指定本条记录的 ttl（覆盖默认值）。
    写满时先淘汰已过期项，仍满则整体清空（与原有行为一致，简单可预期）。
    """

    def __init__(self, default_ttl=60, max_size=128):
        self._default_ttl = default_ttl
        self._max = max_size
        self._store = {}
        self._lock = threading.Lock()

    def get(self, key):
        now = time.time()
        with self._lock:
            item = self._store.get(key)
            if item and now < item[0]:
                return item[1]
            if item:
                self._store.pop(key, None)
            return None

    def set(self, key, value, ttl=None):
        expire = time.time() + (self._default_ttl if ttl is None else ttl)
        with self._lock:
            if len(self._store) >= self._max:
                now = time.time()
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    self._store.pop(k, None)
                if len(self._store) >= self._max:
                    self._store.clear()
            self._store[key] = (expire, value)

    def clear(self):
        with self._lock:
            self._store.clear()


# =========================================================================
# 代码 / 时间 / 盘口 解析工具
# =========================================================================

def to_symbol(code):
    """把代码转换成带交易所前缀的 symbol。已带前缀（sh/sz/bj/hk/us）直接返回。"""
    code = str(code).strip()
    if code.lower().startswith(("sh", "sz", "bj", "hk", "us")):
        return code
    if code.startswith(("5", "6", "9")):
        return "sh" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sz" + code


def to_ts_code(code):
    """转换成 Tushare 格式，如 600519 -> 600519.SH、513050 -> 513050.SH"""
    if code.startswith(("5", "6", "9")):
        return code + ".SH"
    if code.startswith(("4", "8")):
        return code + ".BJ"
    return code + ".SZ"


def parse_quote_time(raw):
    """把接口返回的 20261208161447 转换成 2026-12-08 16:14:47"""
    raw = (raw or "").strip()
    if len(raw) == 14 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]} {raw[8:10]}:{raw[10:12]}:{raw[12:14]}"
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _format_intraday_time(raw):
    """202611301130 -> 2026-11-30 11:30"""
    if len(raw) < 12 or not raw.isdigit():
        return raw
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]} {raw[8:10]}:{raw[10:12]}"


def parse_levels(fields, start, count=5):
    """解析五档盘口，每档为 [价格, 挂单手数]，从 start 开始每档占两个字段"""
    levels = []
    for i in range(count):
        price_idx = start + i * 2
        volume_idx = price_idx + 1
        if volume_idx >= len(fields):
            break
        try:
            price = float(fields[price_idx] or 0)
            volume = int(float(fields[volume_idx] or 0))
        except (TypeError, ValueError):
            price, volume = 0.0, 0
        if price <= 0:
            break
        levels.append([round(price, 3), volume])
    return levels


def parse_sina_levels(fields, start, count=5):
    """解析新浪五档盘口，每档顺序为 [挂单量(股), 价格]，换算成手"""
    levels = []
    for i in range(count):
        volume_idx = start + i * 2
        price_idx = volume_idx + 1
        if price_idx >= len(fields):
            break
        try:
            volume = int(float(fields[volume_idx] or 0) / 100)
            price = float(fields[price_idx] or 0)
        except (TypeError, ValueError):
            volume, price = 0, 0.0
        if price <= 0:
            break
        levels.append([round(price, 3), volume])
    return levels


# =========================================================================
# 腾讯行情解析：单一真相源，行情接口与搜索共用
# =========================================================================

def _f(fields, idx, cast=float, default=0):
    """安全取字段并转型，越界或格式错返回 default"""
    if idx >= len(fields):
        return default
    try:
        return cast(fields[idx] or 0)
    except (ValueError, TypeError):
        return default


def parse_tencent_quote(fields):
    """把腾讯 qt.gtimg.cn 返回的 ~ 分隔字段解析成完整行情 dict。

    字段不足返回 None。字段索引含义：
      1=名称 2=代码 3=现价 4=昨收 5=今开 7=外盘 8=内盘
      9/19 起为买/卖五档  10=买一量 20=卖一量
      30=行情时间 31=涨跌额 32=涨跌幅 33=最高 34=最低
      36=成交量 37=成交额 39=市盈率 43=换手率 44=总市值
    """
    if not fields or len(fields) < 33:
        return None

    code = fields[2]
    price = _f(fields, 3)
    prev_close = _f(fields, 4)

    # 非交易时段当前价为 0，用昨收兜底
    if price == 0 and prev_close > 0:
        price = prev_close

    # 成交量 / 成交额：A 股 field[36] 单位是手，港股/美股是股
    raw_volume = _f(fields, 36)
    raw_amount = _f(fields, 37)
    if code.startswith(("6", "5", "9", "0", "1", "2", "3")) and len(code) == 6:
        volume_hands = int(raw_volume)                       # A 股本来就是手
        amount_wan = round(raw_amount, 2)                    # A 股本来就是万元
    else:
        volume_hands = int(raw_volume / 100)                  # 港股/美股股数→手
        amount_wan = round(raw_amount / 10000, 2) if raw_amount else 0

    return {
        "code": code,
        "name": (fields[1] or NAME_MAP.get(code, "未知")).replace(" ", ""),
        "price": round(price, 3),
        "change": round(_f(fields, 31), 3),
        "change_percent": round(_f(fields, 32), 2),
        "open": round(_f(fields, 5), 3),
        "high": round(_f(fields, 33), 3),
        "low": round(_f(fields, 34), 3),
        "prev_close": round(prev_close, 3),
        "volume": volume_hands,
        "amount": amount_wan,
        "turnover": round(_f(fields, 43), 2),
        "pe": round(_f(fields, 39), 2),
        "market_cap": round(_f(fields, 44), 2),
        "bid_volume": int(_f(fields, 10)),   # 买一量（手）
        "ask_volume": int(_f(fields, 20)),   # 卖一量（手）
        "outer_volume": int(_f(fields, 7)),  # 外盘（主动买）
        "inner_volume": int(_f(fields, 8)),  # 内盘（主动卖）
        "bids": parse_levels(fields, 9),             # 买一~买五
        "asks": parse_levels(fields, 19),            # 卖一~卖五
        "update_time": parse_quote_time(fields[30]),
    }


def fetch_quotes_tencent(codes):
    """腾讯实时行情接口，一次请求可获取多只股票"""
    symbols = ",".join(to_symbol(c) for c in codes)
    resp = http_get("https://qt.gtimg.cn/q=" + symbols)
    text = decode_gbk(resp)

    results = []
    for line in text.split(";"):
        line = line.strip()
        if "=" not in line or '"' not in line:
            continue
        payload = line.split('"')[1]
        fields = payload.split("~")
        quote = parse_tencent_quote(fields)
        if quote:
            results.append(quote)
    return results


# =========================================================================
# K 线：腾讯 ifzq 为主，被限流时降级到新浪
# =========================================================================

KLINE_URL = "https://ifzq.gtimg.cn/appstock/app/fqkline/get"
MKLINE_URL = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
MINUTE_URL = "https://ifzq.gtimg.cn/appstock/app/minute/query"
SINA_KLINE_URL = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"

# 腾讯 K 线被限流时，临时切到新浪，避免后台扫描反复撞墙
_tencent_kline_block = {"day": 0, "m5": 0}

# 周期配置：day=日K，m5=5分钟K，minute=分时
KLINE_RANGES = {
    "1y": {"period": "day", "count": 250},
    "6m": {"period": "day", "count": 130},
    "1m": {"period": "day", "count": 22},
    "1w": {"period": "day", "count": 5},
    "3d": {"period": "m5", "days": 3},
    "1d": {"period": "m5", "days": 1},
    "min": {"period": "minute"},
}

# K线短期缓存，降低后台扫描与页面刷新对上游接口的压力
_kline_cache = TTLCache(default_ttl=60, max_size=512)
_KLINE_TTL = {"day": 120, "m5": 60, "minute": 30}


def _fetch_sina_kline(symbol, scale, count):
    """新浪 K 线：scale=240 日线，scale=5 五分钟线"""
    resp = http_get(
        SINA_KLINE_URL,
        params={"symbol": symbol, "scale": scale, "ma": "no", "datalen": count},
    )
    rows = resp.json() or []

    result = []
    for row in rows:
        try:
            raw_date = str(row["day"])
            result.append({
                "date": raw_date[:16] if len(raw_date) > 16 else raw_date,
                "open": float(row["open"]),
                "close": float(row["close"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "volume": float(row["volume"] or 0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return result


def _fetch_daily_kline(symbol, count):
    if time.time() < _tencent_kline_block["day"]:
        return _fetch_sina_kline(symbol, 240, count)

    try:
        resp = http_get(
            KLINE_URL,
            params={"param": f"{symbol},day,,,{count},qfq"},
        )
        body = resp.json()

        node = (body.get("data") or {}).get(symbol) or {}
        # 前复权数据在 qfqday，普通数据在 day
        rows = node.get("qfqday") or node.get("day") or []

        result = []
        for row in rows:
            if len(row) < 5:
                continue
            try:
                result.append({
                    "date": row[0],
                    "open": float(row[1]),
                    "close": float(row[2]),
                    "high": float(row[3]),
                    "low": float(row[4]),
                    "volume": float(row[5]) if len(row) > 5 and row[5] else 0.0,
                })
            except (TypeError, ValueError):
                continue
        if not result:
            raise ValueError("腾讯日K返回为空")
        return result[-count:] if count else result
    except Exception:
        # 腾讯被限流时，5 分钟内改走新浪
        _tencent_kline_block["day"] = time.time() + 300
        return _fetch_sina_kline(symbol, 240, count)


def _fetch_m5_kline(symbol, days):
    if time.time() < _tencent_kline_block["m5"]:
        return _filter_recent_days(_fetch_sina_kline(symbol, 5, 320), days)

    try:
        resp = http_get(
            MKLINE_URL,
            params={"param": f"{symbol},m5,,320"},
        )
        body = resp.json()

        node = (body.get("data") or {}).get(symbol) or {}
        raw_rows = node.get("m5") or []

        result = []
        for row in raw_rows:
            if len(row) < 6:
                continue
            try:
                result.append({
                    "date": _format_intraday_time(str(row[0])),
                    "open": float(row[1]),
                    "close": float(row[2]),
                    "high": float(row[3]),
                    "low": float(row[4]),
                    "volume": float(row[5]) if row[5] else 0.0,
                })
            except (TypeError, ValueError):
                continue
        if not result:
            raise ValueError("腾讯五分钟K返回为空")
        return _filter_recent_days(result, days)
    except Exception:
        _tencent_kline_block["m5"] = time.time() + 300
        return _filter_recent_days(_fetch_sina_kline(symbol, 5, 320), days)


def _filter_recent_days(rows, days):
    """只保留最近 days 个交易日"""
    dates = []
    for item in rows:
        day = item["date"][:10]
        if day not in dates:
            dates.append(day)
    keep = set(dates[-days:]) if days else set()
    return [item for item in rows if item["date"][:10] in keep]


def _fetch_minute_line(symbol):
    resp = http_get(MINUTE_URL, params={"code": symbol})
    body = resp.json()

    node = (body.get("data") or {}).get(symbol) or {}
    inner = node.get("data") or {}
    raw_rows = inner.get("data") or []
    day = str(inner.get("date") or "")
    date_prefix = f"{day[:4]}-{day[4:6]}-{day[6:8]}" if len(day) == 8 else ""

    qt = (node.get("qt") or {}).get(symbol) or []
    prev_close = None
    if len(qt) > 4:
        try:
            prev_close = float(qt[4] or 0) or None
        except (TypeError, ValueError):
            prev_close = None

    result = []
    for row in raw_rows:
        parts = str(row).split()
        if len(parts) < 2:
            continue
        try:
            price = float(parts[1])
        except (TypeError, ValueError):
            continue
        if price <= 0 or len(parts[0]) != 4:
            continue
        volume = 0.0
        amount = 0.0
        if len(parts) >= 4:
            try:
                volume = float(parts[2])
                amount = float(parts[3])
            except (TypeError, ValueError):
                pass
        result.append({
            "date": f"{date_prefix} {parts[0][:2]}:{parts[0][2:]}" if date_prefix else parts[0],
            "close": price,
            "volume": volume,
            "amount": amount,
        })
    return result, prev_close


def fetch_kline(code, range_key="1m"):
    """按周期获取K线，返回 {mode, rows, prev_close}（带短期缓存）"""
    cfg = KLINE_RANGES.get(range_key)
    if not cfg:
        raise ValueError(f"未知周期: {range_key}")

    cache_key = (code, range_key)
    ttl = _KLINE_TTL.get(cfg["period"], 60)
    cached = _kline_cache.get(cache_key)
    if cached is not None:
        return cached

    symbol = to_symbol(code)
    period = cfg["period"]

    if period == "day":
        payload = {
            "mode": "candle",
            "rows": _fetch_daily_kline(symbol, cfg["count"]),
            "prev_close": None,
        }
    elif period == "m5":
        payload = {
            "mode": "candle",
            "rows": _fetch_m5_kline(symbol, cfg.get("days", 1)),
            "prev_close": None,
        }
    else:
        try:
            rows, prev_close = _fetch_minute_line(symbol)
        except Exception:
            rows, prev_close = [], None
        payload = {"mode": "line", "rows": rows, "prev_close": prev_close}

    _kline_cache.set(cache_key, payload, ttl=ttl)
    return payload


# =========================================================================
# 备用实时源：新浪 / Tushare
# =========================================================================

def fetch_quotes_sina(codes):
    """新浪实时行情接口，作为腾讯接口的备用源"""
    symbols = ",".join(to_symbol(c) for c in codes)
    resp = http_get("https://hq.sinajs.cn/list=" + symbols)
    text = decode_gbk(resp)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    results = []
    for line in text.split(";"):
        line = line.strip()
        if "=" not in line or '"' not in line:
            continue
        symbol = line.split("hq_str_")[1].split("=")[0]
        fields = line.split('"')[1].split(",")
        if len(fields) < 4:
            continue

        code = symbol[2:]
        name = fields[0].replace(" ", "")
        open_price = float(fields[1] or 0)
        prev_close = float(fields[2] or 0)
        price = float(fields[3] or 0)

        price = price or open_price or prev_close
        change = price - prev_close if prev_close else 0
        change_percent = (change / prev_close * 100) if prev_close else 0

        # 新浪报单量单位是股，统一换算成手；该接口不提供外盘/内盘
        bid_volume = int(float(fields[10] or 0) / 100) if len(fields) > 10 else 0
        ask_volume = int(float(fields[20] or 0) / 100) if len(fields) > 20 else 0

        results.append({
            "code": code,
            "name": name or NAME_MAP.get(code, "未知"),
            "price": round(price, 2),
            "bids": parse_sina_levels(fields, 10),
            "asks": parse_sina_levels(fields, 20),
            "change": round(change, 2),
            "change_percent": round(change_percent, 2),
            "bid_volume": bid_volume,
            "ask_volume": ask_volume,
            "outer_volume": 0,
            "inner_volume": 0,
            "update_time": now,
        })
    return results


def fetch_tushare_daily(codes):
    """Tushare 日线行情接口，需要 token，免费账号 120 积分可用"""
    if not TUSHARE_TOKEN:
        return []

    resp = http_post(
        TUSHARE_URL,
        json={
            "api_name": "daily",
            "token": TUSHARE_TOKEN,
            "params": {"ts_code": ",".join(to_ts_code(c) for c in codes)},
            "fields": "ts_code,trade_date,close,pre_close,change,pct_chg",
        },
    )
    body = resp.json()

    if body.get("code") != 0:
        raise RuntimeError(body.get("msg") or "Tushare 接口返回错误")

    data = body.get("data") or {}
    fields = data.get("fields") or []
    items = data.get("items") or []

    # 每只股票取最新一个交易日
    latest = {}
    for item in items:
        row = dict(zip(fields, item))
        ts_code = row["ts_code"]
        trade_date = row.get("trade_date") or ""
        if ts_code not in latest or trade_date > latest[ts_code].get("trade_date", ""):
            latest[ts_code] = row

    results = []
    for ts_code, row in latest.items():
        code = ts_code.split(".")[0]
        trade_date = row.get("trade_date") or ""
        update_time = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:8]}" if len(trade_date) == 8 else trade_date
        results.append({
            "code": code,
            "name": NAME_MAP.get(code, "未知"),
            "price": round(float(row.get("close") or 0), 2),
            "change": round(float(row.get("change") or 0), 2),
            "change_percent": round(float(row.get("pct_chg") or 0), 2),
            "bid_volume": 0,
            "ask_volume": 0,
            "outer_volume": 0,
            "inner_volume": 0,
            "bids": [],
            "asks": [],
            "update_time": update_time,
        })
    return results


# =========================================================================
# 自选股分组持久化
# =========================================================================

WATCHLIST_FILE = os.path.join(BASE_DIR, "watchlist.json")
DEFAULT_GROUP_ID = "default"
WATCH_VERSION = 2


def _empty_watch_data():
    return {
        "version": WATCH_VERSION,
        "groups": [{"id": DEFAULT_GROUP_ID, "name": "默认分组", "order": 0}],
        "stocks": [],
    }


def _group_ids(data):
    return {g["id"] for g in data.get("groups", [])}


def _normalize_watch_data(raw):
    """把读到的原始数据规范化成 {version, groups, stocks}，返回 (data, dirty)。
    dirty=True 表示结构被修正过，需要回写（迁移 / 补默认组 / 补 group_id）。"""
    dirty = False
    # 旧格式：顶层是 list → 迁移成新结构
    if isinstance(raw, list):
        data = _empty_watch_data()
        data["stocks"] = [
            {"code": it.get("code", ""), "name": it.get("name", ""), "group_id": DEFAULT_GROUP_ID}
            for it in raw if isinstance(it, dict) and it.get("code")
        ]
        return data, True

    if not isinstance(raw, dict):
        return _empty_watch_data(), True

    data = raw
    if data.get("version") != WATCH_VERSION:
        data["version"] = WATCH_VERSION
        dirty = True

    groups = data.get("groups")
    if not isinstance(groups, list):
        groups = []
        data["groups"] = groups
        dirty = True
    # 保证默认组存在
    if not any(g.get("id") == DEFAULT_GROUP_ID for g in groups):
        groups.insert(0, {"id": DEFAULT_GROUP_ID, "name": "默认分组", "order": 0})
        dirty = True
    # 给缺 order 的组补 order
    for idx, g in enumerate(groups):
        if not isinstance(g, dict):
            continue
        if "order" not in g:
            g["order"] = idx
            dirty = True

    valid_ids = _group_ids(data)
    stocks = data.get("stocks")
    if not isinstance(stocks, list):
        stocks = []
        data["stocks"] = stocks
        dirty = True
    for s in stocks:
        if not isinstance(s, dict):
            continue
        gid = s.get("group_id")
        if gid not in valid_ids:
            s["group_id"] = DEFAULT_GROUP_ID
            dirty = True
    return data, dirty


def load_watch_data():
    """读取完整自选股数据 {groups, stocks}，自动迁移旧格式并回写。"""
    if not os.path.exists(WATCHLIST_FILE):
        return _empty_watch_data()
    try:
        with open(WATCHLIST_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return _empty_watch_data()
    data, dirty = _normalize_watch_data(raw)
    if dirty:
        save_watch_data(data)
    return data


def save_watch_data(data):
    """保存完整自选股数据 {groups, stocks}。"""
    with open(WATCHLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_watchlist():
    """读取自选股列表（兼容旧接口，只返回 stocks 数组）。"""
    return load_watch_data()["stocks"]


def save_watchlist(items):
    """保存自选股列表（兼容旧接口：传 list 时只替换 stocks，保留分组）。"""
    if isinstance(items, list):
        data = load_watch_data()
        valid_ids = _group_ids(data)
        data["stocks"] = [
            {
                "code": it.get("code", ""),
                "name": it.get("name", ""),
                "group_id": it.get("group_id") if it.get("group_id") in valid_ids else DEFAULT_GROUP_ID,
            }
            for it in items if isinstance(it, dict) and it.get("code")
        ]
        save_watch_data(data)
    else:
        save_watch_data(items)


def add_to_watchlist(code, name="", group_id=DEFAULT_GROUP_ID):
    """添加自选股，可指定分组，返回添加后的 stocks 列表。"""
    data = load_watch_data()
    if any(item["code"] == code for item in data["stocks"]):
        return data["stocks"]
    gid = group_id if group_id in _group_ids(data) else DEFAULT_GROUP_ID
    data["stocks"].append({"code": code, "name": name, "group_id": gid})
    save_watch_data(data)
    return data["stocks"]


def remove_from_watchlist(code):
    """删除自选股，返回删除后的 stocks 列表。"""
    data = load_watch_data()
    data["stocks"] = [item for item in data["stocks"] if item["code"] != code]
    save_watch_data(data)
    return data["stocks"]


def add_group(name):
    """新建分组，返回该分组 {id, name, order}。"""
    name = (name or "").strip()
    if not name:
        raise ValueError("分组名不能为空")
    data = load_watch_data()
    if any(g.get("name", "").strip() == name for g in data["groups"]):
        raise ValueError("分组名已存在")
    new_id = f"g_{int(time.time() * 1000)}"
    while new_id in _group_ids(data):
        time.sleep(0.001)
        new_id = f"g_{int(time.time() * 1000)}"
    max_order = max((g.get("order", 0) for g in data["groups"]), default=-1)
    group = {"id": new_id, "name": name, "order": max_order + 1}
    data["groups"].append(group)
    save_watch_data(data)
    return group


def rename_group(gid, name):
    """重命名分组，返回完整 data。"""
    name = (name or "").strip()
    if not name:
        raise ValueError("分组名不能为空")
    data = load_watch_data()
    for g in data["groups"]:
        if g.get("id") == gid:
            g["name"] = name
            save_watch_data(data)
            return data
    raise ValueError(f"分组不存在: {gid}")


def delete_group(gid, mode="morph"):
    """删除分组。mode='morph' 组内股票移到默认组；mode='purge' 连股票一起删。
    默认分组不可删除。返回完整 data。"""
    if gid == DEFAULT_GROUP_ID:
        raise ValueError("默认分组不能删除")
    data = load_watch_data()
    if not any(g.get("id") == gid for g in data["groups"]):
        raise ValueError(f"分组不存在: {gid}")
    if mode == "purge":
        data["stocks"] = [s for s in data["stocks"] if s.get("group_id") != gid]
    else:  # morph
        for s in data["stocks"]:
            if s.get("group_id") == gid:
                s["group_id"] = DEFAULT_GROUP_ID
    data["groups"] = [g for g in data["groups"] if g.get("id") != gid]
    save_watch_data(data)
    return data


def set_stock_group(code, group_id):
    """把某只自选股改到指定分组，返回完整 data。"""
    data = load_watch_data()
    gid = group_id if group_id in _group_ids(data) else DEFAULT_GROUP_ID
    for s in data["stocks"]:
        if s.get("code") == code:
            s["group_id"] = gid
            save_watch_data(data)
            return data
    raise ValueError(f"自选股不存在: {code}")


def get_group_stocks(group):
    """按分组名返回品种列表：etf = 预置 T+0 ETF，watch = 自选股（带 group_id）。"""
    if group == "watch":
        return [{**item, "category": "自选"} for item in load_watch_data()["stocks"]]
    return STOCKS


# =========================================================================
# 全网搜索：A股 / B股 / 港股 / 美股 / ETF
# =========================================================================

SMARTBOX_URL = "https://smartbox.gtimg.cn/s3/"
SEARCH_CACHE_TTL = 5
_search_cache = TTLCache(default_ttl=SEARCH_CACHE_TTL, max_size=100)

SEARCH_TYPE_LABELS = {
    "GP-A": "A股",
    "GP-B": "B股",
    "ETF": "ETF",
    "LOF": "LOF",
    "ZS": "指数",
    "ZQ": "债券",
    "QZ": "权证",
}

# 搜索结果只需行情子集（与历史返回结构保持一致，不把 bids/asks 等塞进搜索结果）
_SEARCH_QUOTE_FIELDS = (
    "price", "change", "change_percent", "open", "high", "low",
    "prev_close", "volume", "amount", "turnover", "pe", "market_cap",
    "update_time",
)


def _search_type_label(market, raw_type):
    """把腾讯的品种类型翻译成中文市场标签"""
    if raw_type == "GP":
        return "港股" if market == "hk" else "美股"
    return SEARCH_TYPE_LABELS.get(raw_type, raw_type or "")


def search_securities(keyword, limit=20):
    """全网搜索证券，返回带实时价格的候选（不含已在列表里的品种）"""
    keyword = (keyword or "").strip()
    if not keyword:
        return []

    cache_key = keyword.lower()
    cached = _search_cache.get(cache_key)
    if cached is not None:
        return cached

    resp = http_get(
        SMARTBOX_URL,
        params={"v": 2, "q": keyword, "t": "all", "c": 1, "logno": 30},
    )
    text = decode_gbk(resp)
    match = re.search(r'v_hint="([^"]*)"', text)
    if not match:
        return []

    try:
        hint = json.loads('"' + match.group(1) + '"')
    except ValueError:
        hint = match.group(1)

    local_symbols = {to_symbol(item["code"]) for item in STOCKS}
    local_symbols |= {to_symbol(item["code"]) for item in load_watchlist()}

    results = []
    seen = set()
    for part in hint.split("^"):
        fields = part.split("~")
        if len(fields) < 5:
            continue
        market, code, name, _, raw_type = fields[:5]
        if market not in ("sh", "sz", "hk", "us"):
            continue
        if raw_type in ("KJ", "KJ-CX"):
            continue

        if market == "us":
            symbol = "us" + code.split(".")[0].upper()
            shown_code = code.split(".")[0].upper()
        else:
            symbol = market + code
            shown_code = code

        if symbol in seen or symbol in local_symbols:
            continue
        seen.add(symbol)

        results.append({
            "symbol": symbol,
            "code": shown_code,
            "name": name,
            "type": _search_type_label(market, raw_type),
            "price": None,
            "change_percent": None,
        })
        if len(results) >= limit:
            break

    if results:
        try:
            quote_resp = http_get(
                "https://qt.gtimg.cn/q=" + ",".join(item["symbol"] for item in results),
            )
            payload = decode_gbk(quote_resp)

            quotes = {}
            for line in payload.split(";"):
                line = line.strip()
                if "=" not in line or '"' not in line:
                    continue
                key = line.split("=")[0].replace("v_", "").strip()
                fields = line.split('"')[1].split("~")
                if len(fields) < 33:
                    continue
                # 与历史行为一致：现价为 0 的候选不补行情
                try:
                    if float(fields[3] or 0) <= 0:
                        continue
                except ValueError:
                    continue
                quote = parse_tencent_quote(fields)
                if quote:
                    quotes[key] = {k: quote[k] for k in _SEARCH_QUOTE_FIELDS}

            for item in results:
                item.update(quotes.get(item["symbol"], {}))
        except Exception:
            pass

    _search_cache.set(cache_key, results)
    return results


# =========================================================================
# 行情编排：腾讯 -> 新浪 -> Tushare，带分组短缓存
# =========================================================================

# 行情缓存：多个页面同时刷新时只实际抓取一次（按分组分别缓存）
_CACHE_TTL = 1.5  # 秒
_cache = {}
_cache_lock = threading.Lock()


def get_stock_data(group="etf", use_cache=True):
    """按分组获取行情，返回股票数据列表

    use_cache=True 时 1.5 秒内的重复请求直接复用缓存，
    多个页面同时轮询不会重复抓取上游接口。
    """
    stocks = get_group_stocks(group)
    if not stocks:
        return []

    if not use_cache:
        return fetch_from_sources(stocks)

    with _cache_lock:
        cached = _cache.get(group)
        if cached and time.time() - cached["ts"] < _CACHE_TTL:
            return cached["data"]
        # 缓存失效，持锁抓取，避免并发请求同时打上游
        data = fetch_from_sources(stocks)
        _cache[group] = {"data": data, "ts": time.time()}
        return data


def fetch_from_sources(stocks):
    """真正的抓取逻辑：腾讯 -> 新浪 -> Tushare"""
    codes = [s["code"] for s in stocks]
    errors = []

    for name, fetcher in (("腾讯", fetch_quotes_tencent), ("新浪", fetch_quotes_sina)):
        try:
            data = fetcher(codes)
            if data:
                print(f"[{datetime.now()}] 数据来源：{name}实时行情")
                return fill_category(data, stocks)
            errors.append(f"{name}: 返回空数据")
        except Exception as e:
            errors.append(f"{name}: {e}")

    try:
        data = fetch_tushare_daily(codes)
        if data:
            print(f"[{datetime.now()}] 数据来源：Tushare 日线行情")
            return fill_category(data, stocks)
        errors.append("Tushare: 未配置 TUSHARE_TOKEN")
    except Exception as e:
        errors.append(f"Tushare: {e}")

    raise RuntimeError("所有数据源均获取失败 -> " + " | ".join(errors))


def fill_category(data, stocks):
    """为每条行情补上品种类型，并按该分组的列表顺序排列"""
    category_map = {s["code"]: s.get("category", "") for s in stocks}
    for item in data:
        item["category"] = category_map.get(item["code"], "")
    order = {stock["code"]: index for index, stock in enumerate(stocks)}
    data.sort(key=lambda item: order.get(item["code"], len(order)))
    return data
