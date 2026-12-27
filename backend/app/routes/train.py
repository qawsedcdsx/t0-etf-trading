import concurrent.futures
import json
import os
import random
import threading
import time
from datetime import datetime, timedelta
from typing import Optional

import requests
from fastapi import APIRouter, Body
from fastapi.responses import FileResponse

from . import stock

try:
    import openpyxl
    from openpyxl.styles import Font, Alignment
    from openpyxl.utils import get_column_letter
    _HAS_XLSX = True
except Exception:
    _HAS_XLSX = False

router = APIRouter()

OLLAMA_CHAT_URL = stock.OLLAMA_CHAT_URL
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
DEFAULT_MODEL = getattr(stock, "QUANT_MODEL", "qwen3.5:4b")
TRAIN_FILE = os.path.join(stock.project_root, "train_state.json")
EXPORT_FILE = os.path.join(stock.project_root, "train_best.xlsx")

ROUND_PAUSE = 1.5
MAX_HISTORY = 60
MIN_TRADES = 20
FEE = 0.03

# ===== AI 分时推荐标注：质量门槛与分级 =====
MIN_AVG_FOR_PICK = 0.0      # 仅标注回测均笔(扣手续费后) > 0 的品种
MIN_TRADES_PER_CODE = 5     # 单品种回测信号数下限，避免样本太少
MAX_PICKS = 5               # 最多标注数量
STRONG_PICK_AVG = 0.2       # 均笔 ≥ 此值为「强推」，0~此值为「关注」

STRATEGY_TEXT = {
    "revert": "均值回归：收盘价跌破近 20 日均线一定幅度，次日开盘买、当日收盘卖",
    "trend": "趋势跟随：5 日线 > 10 日线 > 20 日线且收盘站上 5 日线，次日开盘买、当日收盘卖",
    "breakout": "突破新高：收盘创近 20 日新高，次日开盘买、当日收盘卖",
    "oversold": "超跌反弹：RSI(14) 低于阈值，次日开盘买、当日收盘卖",
}

DEFAULT_PARAMS = {
    "strategy": "revert",
    "dev_threshold": -2.0,
    "ma_fast": 5,
    "ma_slow": 10,
    "rsi_buy": 30.0,
    "stop_loss": 1.5,
    "take_profit": 1.5,
    "reason": "初始参数",
}

_lock = threading.RLock()
_stop_event = threading.Event()
_snapshot = []
_market_context = None

CONTEXT_REFRESH_ROUNDS = 10   # 每多少轮刷新一次实时行情+资讯
NEWS_TOP_CODES = 4            # 给成交额前几名拉资讯
NEWS_PER_CODE = 2
NEWS_DAYS = 30

# ===== 多 Ollama 节点（Mac + Win 一起并行推理）=====
NODES_FILE = os.path.join(stock.project_root, "ollama_nodes.json")
DEFAULT_NODES = [
    {"id": "mac", "name": "Mac 本机", "base_url": "http://127.0.0.1:11434",
     "model": DEFAULT_MODEL, "enabled": True}
]
_nodes_lock = threading.RLock()
_probe_cache = {}          # base_url -> (online, models, ts)
PROBE_TTL = 20.0           # 节点在线状态缓存秒数，避免每轮/每次前端轮询都打 HTTP


def _load_nodes():
    try:
        with open(NODES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        nodes = data.get("nodes") or []
        if not isinstance(nodes, list) or not nodes:
            return list(DEFAULT_NODES)
        return nodes
    except Exception:
        return list(DEFAULT_NODES)


def _save_nodes(nodes):
    with _nodes_lock:
        with open(NODES_FILE, "w", encoding="utf-8") as f:
            json.dump({"nodes": nodes}, f, ensure_ascii=False, indent=2)


def _node_probe(base_url, timeout=5):
    """单次 /api/tags 同时得到 在线状态 + 模型列表，带 TTL 缓存"""
    base_url = base_url.rstrip("/")
    now = time.time()
    cached = _probe_cache.get(base_url)
    if cached and now - cached[2] < PROBE_TTL:
        return cached[0], cached[1]
    try:
        resp = requests.get(base_url + "/api/tags", timeout=timeout)
        resp.raise_for_status()
        models = [m.get("name") for m in (resp.json().get("models") or []) if m.get("name")]
        online, result = True, models
    except Exception:
        online, result = False, []
    _probe_cache[base_url] = (online, result, now)
    return online, result


def _node_models(base_url, timeout=5):
    return _node_probe(base_url, timeout)[1]


def _node_online(base_url, timeout=4):
    return _node_probe(base_url, timeout)[0]


def _invalidate_probe(base_url=None):
    """节点配置变更后清缓存，让下次探测走真实请求"""
    if base_url:
        _probe_cache.pop(base_url.rstrip("/"), None)
    else:
        _probe_cache.clear()


def _enabled_nodes():
    """返回启用且在线的节点列表"""
    return [n for n in _load_nodes() if n.get("enabled") and _node_probe(n["base_url"])[0]]

_state = {
    "running": False,
    "rounds": 0,
    "started_at": None,
    "stopped_at": None,
    "model": DEFAULT_MODEL,
    "logic": "",
    "best": None,
    "baseline": None,
    "history": [],
    "last_error": "",
}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load_state():
    if not os.path.exists(TRAIN_FILE):
        return
    try:
        with open(TRAIN_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
    except Exception:
        return
    if not isinstance(saved, dict):
        return
    saved["running"] = False
    with _lock:
        for key in _state:
            if key in saved:
                _state[key] = saved[key]


def _save_state():
    with _lock:
        snapshot = dict(_state)
    try:
        with open(TRAIN_FILE, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False)
    except Exception:
        pass


def _clamp(value, low, high, fallback):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, v))


def _simulate(rows, params):
    n = len(rows)
    if n < 25:
        return []

    opens = [r["open"] for r in rows]
    closes = [r["close"] for r in rows]
    highs = [r["high"] for r in rows]
    lows = [r["low"] for r in rows]

    strategy = params.get("strategy", "revert")
    dev = float(params.get("dev_threshold", -2.0)) / 100.0
    fast = int(max(2, min(20, params.get("ma_fast", 5))))
    slow = int(max(fast + 1, min(60, params.get("ma_slow", 10))))
    rsi_buy = float(params.get("rsi_buy", 30.0))
    stop = float(params.get("stop_loss", 1.5)) / 100.0
    take = float(params.get("take_profit", 1.5)) / 100.0

    start = max(slow, 20) + 1
    rets = []

    for i in range(start, n):
        prev = i - 1
        if opens[i] <= 0 or closes[i] <= 0:
            continue

        ma_fast = sum(closes[prev - fast + 1:prev + 1]) / fast
        ma_slow = sum(closes[prev - slow + 1:prev + 1]) / slow
        if ma_slow <= 0:
            continue

        signal = False
        if strategy == "revert":
            signal = (closes[prev] - ma_slow) / ma_slow <= dev
        elif strategy == "trend":
            signal = ma_fast > ma_slow and closes[prev] > ma_fast
        elif strategy == "breakout":
            signal = closes[prev] >= max(highs[prev - 19:prev + 1])
        elif strategy == "oversold":
            deltas = [closes[k] - closes[k - 1] for k in range(prev - 14, prev + 1)]
            gains = sum(d for d in deltas if d > 0) / 14
            losses = sum(-d for d in deltas if d < 0) / 14
            rsi = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
            signal = rsi < rsi_buy

        if not signal:
            continue

        entry = opens[i]
        exit_price = closes[i]
        if stop > 0 and lows[i] <= entry * (1 - stop):
            exit_price = entry * (1 - stop)
        elif take > 0 and highs[i] >= entry * (1 + take):
            exit_price = entry * (1 + take)

        rets.append((exit_price - entry) / entry * 100 - FEE)

    return rets


def _evaluate(params):
    all_rets = []
    per_code = []

    for item in _snapshot:
        rets = _simulate(item["rows"], params)
        if not rets:
            continue
        all_rets.extend(rets)
        per_code.append({
            "code": item["code"],
            "name": item["name"],
            "trades": len(rets),
            "avg": round(sum(rets) / len(rets), 3),
        })

    if len(all_rets) < MIN_TRADES:
        return None

    wins = [r for r in all_rets if r > 0]
    losses = [r for r in all_rets if r <= 0]
    avg = sum(all_rets) / len(all_rets)
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
    if avg_loss > 0:
        pl = avg_win / avg_loss
    else:
        pl = 999.0 if avg_win > 0 else 0.0

    per_code.sort(key=lambda x: x["avg"], reverse=True)
    # 质量门槛：只保留均笔>0 且信号数足够的品种，最多 MAX_PICKS 个
    qualified = [
        c for c in per_code
        if c["avg"] > MIN_AVG_FOR_PICK and c["trades"] >= MIN_TRADES_PER_CODE
    ]

    return {
        "params": params,
        "trades": len(all_rets),
        "win_rate": round(len(wins) / len(all_rets) * 100, 2),
        "avg_return": round(avg, 3),
        "pl_ratio": round(pl, 2),
        "worst": round(min(all_rets), 2),
        "best_codes": qualified[:MAX_PICKS],
    }


def _score(result):
    if not result:
        return -999.0
    return result["win_rate"] + result["avg_return"] * 8 + min(result["pl_ratio"], 5) * 2


def _pick_qualified(best):
    """从 best 中筛出达标的分时推荐品种，兼容旧 state 并打上分级标签。
    返回新的 dict 列表，不修改原 state。"""
    if not best:
        return []
    out = []
    for c in (best.get("best_codes") or []):
        try:
            avg = float(c.get("avg") or 0)
            trades = int(c.get("trades") or 0)
        except (TypeError, ValueError):
            continue
        if avg <= MIN_AVG_FOR_PICK or trades < MIN_TRADES_PER_CODE:
            continue
        item = dict(c)
        item["tier"] = "strong" if avg >= STRONG_PICK_AVG else "watch"
        out.append(item)
    out.sort(key=lambda x: float(x.get("avg") or 0), reverse=True)
    return out[:MAX_PICKS]


# ===== 导出最优数据到 xlsx（给 WPS 用）=====
_export_lock = threading.Lock()


def _export_status():
    if not _HAS_XLSX or not os.path.exists(EXPORT_FILE):
        return {"exists": False, "exported_at": None}
    try:
        ts = os.path.getmtime(EXPORT_FILE)
        return {"exists": True,
                "exported_at": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")}
    except Exception:
        return {"exists": False, "exported_at": None}


def _style_header(ws, ncol):
    bold = Font(bold=True)
    for c in range(1, ncol + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = bold
        cell.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "A2"


def _autosize(ws, widths):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _export_xlsx():
    """把当前最优打法 + 历史尝试 + 个股表现写进 train_best.xlsx。
    训练中每次刷新最优都会调用；文件被 WPS 占用时吞掉异常，不中断训练。"""
    if not _HAS_XLSX:
        return False
    with _lock:
        best = _state.get("best")
        baseline = _state.get("baseline")
        history = list(_state.get("history") or [])
        logic = _state.get("logic", "")
    if not best:
        return False

    bp = best.get("params") or {}
    try:
        with _export_lock:
            wb = openpyxl.Workbook()

            # ---- Sheet1 最优打法 ----
            ws = wb.active
            ws.title = "最优打法"
            rows1 = [
                ("项目", "内容"),
                ("策略", STRATEGY_TEXT.get(bp.get("strategy"), bp.get("strategy", ""))),
                ("偏离阈值(%)", bp.get("dev_threshold")),
                ("快线(MA)", bp.get("ma_fast")),
                ("慢线(MA)", bp.get("ma_slow")),
                ("RSI买入阈值", bp.get("rsi_buy")),
                ("止损(%)", bp.get("stop_loss")),
                ("止盈(%)", bp.get("take_profit")),
                ("推理逻辑", logic or bp.get("reason", "")),
                ("", ""),
                ("胜率(%)", best.get("win_rate")),
                ("平均每笔(%)", best.get("avg_return")),
                ("盈亏比", best.get("pl_ratio")),
                ("最差单笔(%)", best.get("worst")),
                ("交易笔数", best.get("trades")),
                ("突破轮次", best.get("round")),
                ("", ""),
                ("基线胜率(%)", baseline.get("win_rate") if baseline else None),
                ("基线平均每笔(%)", baseline.get("avg_return") if baseline else None),
                ("基线盈亏比", baseline.get("pl_ratio") if baseline else None),
                ("导出时间", _now()),
            ]
            for r in rows1:
                ws.append(r)
            _style_header(ws, 2)
            _autosize(ws, [18, 60])

            # ---- Sheet2 历史尝试 ----
            ws2 = wb.create_sheet("历史尝试")
            ws2.append(["轮次", "节点", "策略", "偏离阈值", "快线", "慢线", "RSI",
                        "止损", "止盈", "胜率%", "平均每笔%", "盈亏比", "最差单笔%",
                        "交易笔数", "是否突破", "原因"])
            for h in reversed(history):
                p = h.get("params") or {}
                ws2.append([
                    h.get("round"), h.get("node"), p.get("strategy"),
                    p.get("dev_threshold"), p.get("ma_fast"), p.get("ma_slow"),
                    p.get("rsi_buy"), p.get("stop_loss"), p.get("take_profit"),
                    h.get("win_rate"), h.get("avg_return"), h.get("pl_ratio"),
                    h.get("worst"), h.get("trades"),
                    "是" if h.get("improved") else "", h.get("reason"),
                ])
            _style_header(ws2, 16)
            _autosize(ws2, [6, 10, 8, 9, 6, 6, 6, 6, 6, 8, 10, 8, 10, 8, 8, 40])

            # ---- Sheet3 个股表现 ----
            ws3 = wb.create_sheet("个股表现")
            ws3.append(["代码", "名称", "交易笔数", "平均每笔%"])
            for c in (best.get("best_codes") or []):
                ws3.append([c.get("code"), c.get("name"), c.get("trades"), c.get("avg")])
            _style_header(ws3, 4)
            _autosize(ws3, [12, 20, 10, 12])

            # 先写临时文件再原子替换，避免 WPS 占用时把原文件写坏
            tmp = EXPORT_FILE + ".tmp"
            wb.save(tmp)
            os.replace(tmp, EXPORT_FILE)
        return True
    except Exception as exc:
        try:
            with _lock:
                _state["last_error"] = f"导出表格失败（WPS 可能正占用该文件，请关闭后重试）：{exc}"
        except Exception:
            pass
        return False


def _parse_params(text, base):
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        raw = json.loads(text[start:end + 1])
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None

    params = dict(base)
    strategy = str(raw.get("strategy", params.get("strategy", "revert"))).strip()
    if strategy not in STRATEGY_TEXT:
        strategy = params.get("strategy", "revert")
    params["strategy"] = strategy
    params["dev_threshold"] = _clamp(raw.get("dev_threshold"), -8.0, -0.5, params["dev_threshold"])
    params["ma_fast"] = int(_clamp(raw.get("ma_fast"), 2, 20, params["ma_fast"]))
    params["ma_slow"] = int(_clamp(raw.get("ma_slow"), params["ma_fast"] + 1, 60, params["ma_slow"]))
    params["rsi_buy"] = _clamp(raw.get("rsi_buy"), 10, 45, params["rsi_buy"])
    params["stop_loss"] = _clamp(raw.get("stop_loss"), 0.3, 5.0, params["stop_loss"])
    # 止盈下限 0.8%：防止模型把止盈压到极小（如 0.3%）导致每笔收益被钉死、品种间无区分度
    params["take_profit"] = _clamp(raw.get("take_profit"), 0.8, 5.0, params["take_profit"])
    reason = str(raw.get("reason") or "").strip()
    if reason:
        params["reason"] = reason[:200]
    return params


def _mutate(base):
    params = dict(base)
    key = random.choice(["dev_threshold", "ma_fast", "ma_slow", "rsi_buy", "stop_loss", "take_profit"])
    if key == "dev_threshold":
        params[key] = round(max(-8.0, min(-0.5, params[key] + random.uniform(-0.8, 0.8))), 2)
    elif key == "ma_fast":
        params[key] = int(max(2, min(20, params[key] + random.choice([-2, -1, 1, 2]))))
    elif key == "ma_slow":
        params[key] = int(max(params["ma_fast"] + 1, min(60, params[key] + random.choice([-5, -3, 3, 5]))))
    elif key == "rsi_buy":
        params[key] = round(max(10, min(45, params[key] + random.uniform(-5, 5))), 1)
    elif key == "stop_loss":
        params[key] = round(max(0.3, min(5.0, params[key] + random.uniform(-0.4, 0.4))), 2)
    else:  # take_profit：下限 0.8，避免微止盈钉死收益
        params[key] = round(max(0.8, min(5.0, params[key] + random.uniform(-0.4, 0.4))), 2)
    if random.random() < 0.35:
        params["strategy"] = random.choice(list(STRATEGY_TEXT))
    params["reason"] = "模型输出无法解析，随机微调探索"
    return params


def _ask_node(node, messages, timeout=300):
    """对指定 Ollama 节点流式调用，逐块接收；点停止时立即放弃"""
    base = node["base_url"].rstrip("/")
    url = f"{base}/api/chat"
    payload = {
        "model": node.get("model") or DEFAULT_MODEL,
        "messages": messages,
        "stream": True,
        "think": False,  # 关闭 qwen3 的思考过程，避免思考吃光 token 预算导致内容为空
        "options": {"temperature": 0.7, "num_predict": 1024},
    }
    with requests.post(url, json=payload, stream=True, timeout=(15, timeout)) as resp:
        resp.raise_for_status()
        parts = []
        for line in resp.iter_lines(decode_unicode=True):
            if _stop_event.is_set():
                return ""  # 已点停止，立即中断本轮
            if not line:
                continue
            try:
                chunk = json.loads(line)
            except Exception:
                continue
            content = (chunk.get("message") or {}).get("content") or ""
            if content:
                parts.append(content)
            if chunk.get("done"):
                break
        return "".join(parts).strip()


def _ask(model, messages, timeout=300):
    """兼容旧调用：用第一个启用节点"""
    nodes = _enabled_nodes()
    if not nodes:
        nodes = _load_nodes()[:1]
    return _ask_node(nodes[0], messages, timeout)


def _build_snapshot():
    """并行拉取全部品种 6 个月 K 线（102 只顺序拉 ~10s → 并行 ~1.5s）"""
    def _one(item):
        try:
            rows = stock.fetch_kline(item["code"], "6m")["rows"]
            if len(rows) >= 30:
                return {"code": item["code"], "name": item["name"], "rows": rows}
        except Exception:
            pass
        return None

    data = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        for res in ex.map(_one, stock.STOCKS):
            if res:
                data.append(res)
    return data


def _fetch_realtime_quotes():
    codes = [item["code"] for item in stock.STOCKS]
    try:
        return stock.fetch_quotes_tencent(codes)
    except Exception:
        return []


def _fetch_recent_news(codes, per_code=NEWS_PER_CODE):
    cutoff = (datetime.now() - timedelta(days=NEWS_DAYS)).strftime("%Y-%m-%d")

    def _one(code):
        out = []
        try:
            total, rows = stock._fetch_announcements(code, "A", 1, per_code)
            if total == 0:
                total, rows = stock._fetch_announcements(code, "FUND", 1, per_code)
        except Exception:
            return out
        for a in (rows or [])[:per_code]:
            date = (a.get("notice_date") or "")[:10]
            if date and date < cutoff:
                continue
            title = a.get("title") or a.get("title_ch") or ""
            if not title or stock._is_noise_announcement(title):
                continue
            out.append({"code": code, "date": date, "title": title})
        return out

    merged = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(codes)))) as ex:
        for res in ex.map(_one, codes):
            merged.extend(res)

    out = merged
    seen = set()
    dedup = []
    for n in out:
        if n["title"] in seen:
            continue
        seen.add(n["title"])
        dedup.append(n)
    return dedup[:15]


def _outer_inner(q):
    o = q.get("outer_volume") or 0
    i = q.get("inner_volume") or 0
    return round(o / i, 2) if i else 0.0


def _first_level(levels):
    if not levels:
        return [None, None]
    first = levels[0]
    if isinstance(first, (list, tuple)) and len(first) >= 2:
        return [first[0], first[1]]
    return [None, None]


def _build_market_context():
    """采集当前实时行情（价/量/额/换手率/内外盘/五档）+ 活跃品种资讯，供模型感知市场环境"""
    quotes = _fetch_realtime_quotes()
    if not quotes:
        return {"quotes": [], "summary": {}, "news": [], "updated_at": _now()}

    valid = [q for q in quotes if q.get("price")]
    up = sum(1 for q in valid if (q.get("change_percent") or 0) > 0)
    down = sum(1 for q in valid if (q.get("change_percent") or 0) < 0)
    avg_chg = round(sum((q.get("change_percent") or 0) for q in valid) / len(valid), 2) if valid else 0
    total_amount = round(sum((q.get("amount") or 0) for q in valid), 0)

    enriched = []
    for q in valid:
        bid = _first_level(q.get("bids"))
        ask = _first_level(q.get("asks"))
        enriched.append({
            "code": q.get("code"),
            "name": q.get("name"),
            "price": q.get("price"),
            "change_percent": q.get("change_percent"),
            "open": q.get("open"),
            "high": q.get("high"),
            "low": q.get("low"),
            "volume": q.get("volume"),          # 手
            "amount": q.get("amount"),          # 万元
            "turnover": q.get("turnover"),      # 换手率 %
            "outer_inner": _outer_inner(q),     # 外盘/内盘，>1 偏主动买
            "bid1": bid[0], "bid1_vol": bid[1],
            "ask1": ask[0], "ask1_vol": ask[1],
        })

    by_amount = sorted(enriched, key=lambda x: x["amount"] or 0, reverse=True)
    gainers = sorted(enriched, key=lambda x: x["change_percent"] or 0, reverse=True)[:5]
    losers = sorted(enriched, key=lambda x: x["change_percent"] or 0)[:5]
    leaders = by_amount[:NEWS_TOP_CODES]

    news = _fetch_recent_news([c["code"] for c in leaders])

    def brief(items, keys):
        return [{k: c.get(k) for k in keys} for c in items]

    summary = {
        "count": len(valid),
        "up": up, "down": down, "flat": len(valid) - up - down,
        "avg_change_percent": avg_chg,
        "total_amount_wan": total_amount,
        "top_by_amount": brief(leaders, ["code", "name", "price", "change_percent", "amount", "turnover", "outer_inner"]),
        "top_gainers": brief(gainers, ["code", "name", "price", "change_percent", "amount"]),
        "top_losers": brief(losers, ["code", "name", "price", "change_percent", "amount"]),
    }
    return {"quotes": enriched, "summary": summary, "news": news, "updated_at": _now()}


def _format_context_for_prompt(ctx):
    """把市场环境压成简洁文本喂给模型，避免 token 爆炸"""
    if not ctx or not ctx.get("summary"):
        return "（暂无实时行情）"
    s = ctx["summary"]
    lines = [
        f"【当前市场环境 · {ctx.get('updated_at')}】",
        f"覆盖 {s['count']} 只 T+0 品种：上涨 {s['up']}、下跌 {s['down']}、平 {s['flat']}，平均涨跌 {s['avg_change_percent']}%，总成交额 {s['total_amount_wan']} 万元。",
    ]
    if s.get("top_by_amount"):
        lines.append("成交最活跃：" + "；".join(
            f"{c['name']}({c['code']}) 价{c['price']} 涨跌{c['change_percent']}% 额{c['amount']}万 换手{c['turnover']}% 内外盘比{c['outer_inner']}"
            for c in s["top_by_amount"]))
    if s.get("top_gainers"):
        lines.append("涨幅居前：" + "；".join(f"{c['name']} {c['change_percent']}%" for c in s["top_gainers"]))
    if s.get("top_losers"):
        lines.append("跌幅居前：" + "；".join(f"{c['name']} {c['change_percent']}%" for c in s["top_losers"]))
    news = ctx.get("news") or []
    if news:
        lines.append(f"近 {NEWS_DAYS} 天活跃品种资讯（共 {len(news)} 条）：")
        for n in news[:8]:
            lines.append(f"- [{n['date']}] {n['title']}")
    return "\n".join(lines)


def _fmt_params(p):
    if not p:
        return "{}"
    return json.dumps({k: p.get(k) for k in (
        "strategy", "dev_threshold", "ma_fast", "ma_slow",
        "rsi_buy", "stop_loss", "take_profit"
    )}, ensure_ascii=False)


def _fmt_result(r):
    if not r:
        return "（样本不足，未形成有效回测）"
    def g(k, default="-"):
        v = r.get(k)
        return default if v is None else v
    return (f"胜率 {g('win_rate')}%、平均每笔 {g('avg_return')}%、"
            f"盈亏比 {g('pl_ratio')}、最差单笔 {g('worst')}%、"
            f"{g('trades', 0)} 笔")


def _param_key(p):
    """用于判断两组参数是否实质相同（去重）"""
    return (
        p.get("strategy"),
        round(float(p.get("dev_threshold", 0) or 0), 2),
        int(p.get("ma_fast", 0) or 0),
        int(p.get("ma_slow", 0) or 0),
        round(float(p.get("rsi_buy", 0) or 0), 1),
        round(float(p.get("stop_loss", 0) or 0), 2),
        round(float(p.get("take_profit", 0) or 0), 2),
    )


def _dedupe_params(params, recent):
    """若新参数与最近几轮完全相同，随机微调逼它探索新方向，避免原地打转"""
    if not recent:
        return None
    key = _param_key(params)
    for h in recent:
        if _param_key(h.get("params") or {}) == key:
            mutated = _mutate(params)
            mutated["reason"] = (params.get("reason", "") + "；与最近重复，自动微调探索").strip("；")
            return mutated
    return None


def _build_prompt(last_round, best, recent_rounds, context=None):
    lines = [
        "你要在 T+0 ETF 日内短线里找出一套胜率最高的打法。",
        "规则：信号次日开盘买入、当日收盘卖出，可设止损/止盈提前离场，手续费按 0.03% 扣。",
        "先读当前市场环境判断行情；再看你自己上一轮试了什么、结果如何，在此基础上改进，不要原地打转。",
        "",
        _format_context_for_prompt(context),
        "",
        "可选打法：",
    ]
    for key, desc in STRATEGY_TEXT.items():
        lines.append(f"- {key}：{desc}")
    lines.append("")

    # 紧邻上一轮：你刚试了什么、结果如何
    if last_round:
        lr_params = last_round.get("params") or {}
        lines.append("【你上一轮的推理】")
        lines.append("上一轮试的参数：" + _fmt_params(lr_params))
        lines.append("上一轮回测：" + _fmt_result(last_round))
        if lr_params.get("reason"):
            lines.append("你当时的思路：" + lr_params["reason"])
        lines.append("")

    # 最近几轮轨迹：让它看到自己的走势
    if recent_rounds:
        lines.append("【你最近几轮的轨迹】")
        for h in recent_rounds[-6:]:
            p = h.get("params") or {}
            tag = " ←刷新最优" if h.get("improved") else ""
            lines.append(f"- 第{h.get('round')}轮：{_fmt_params(p)} → 胜率 {h.get('win_rate')}%{tag}")
        lines.append("")

    # 历史最优：要超越的目标
    if best:
        lines.append("【你目前找到的历史最优（本轮要超越的目标）】")
        lines.append("参数：" + _fmt_params(best.get("params") or {}))
        lines.append("结果：" + _fmt_result(best))
        lines.append("")

    lines.append("本轮要求：")
    if last_round:
        lines.append("- 必须基于上一轮的结果改进：上一轮变差就分析原因、换方向或回调参数；上一轮变好就沿方向微调继续探索。")
    else:
        lines.append("- 这是第一轮，先给出你认为在当前行情下最可能赢的初始打法。")
    lines.append("- 不要重复最近几轮已经试过的同一组参数。")
    if best:
        lines.append("- 不要原样照搬历史最优，要做出新的尝试去超越它。")
    lines.append(
        "只输出一个 JSON 对象，不要解释、不要代码块："
        '{"strategy":"revert|trend|breakout|oversold","dev_threshold":-2.0,'
        '"ma_fast":5,"ma_slow":10,"rsi_buy":30,"stop_loss":1.5,"take_profit":1.5,'
        '"reason":"一句话说明这次为什么这么改"}'
    )
    return "\n".join(lines)


def _run(model):
    global _snapshot, _market_context

    # 保留上一次训练的推理结论，本轮接着它继续改进（不清空 best/logic/history）
    with _lock:
        prev_best = _state.get("best")
        prev_logic = _state.get("logic", "")
        prev_history = list(_state.get("history") or [])[-30:]
        _state.update({
            "running": True,
            "rounds": 0,
            "model": model,
            "started_at": _now(),
            "stopped_at": None,
            "last_error": "",
        })
    _save_state()

    try:
        _snapshot = _build_snapshot()
    except Exception as exc:
        with _lock:
            _state["running"] = False
            _state["last_error"] = f"拉取历史行情失败: {exc}"
        _save_state()
        return

    if not _snapshot:
        with _lock:
            _state["running"] = False
            _state["last_error"] = "没有可用的历史行情"
        _save_state()
        return

    # 采集当前实时行情 + 资讯（市场环境快照），失败不影响训练
    try:
        _market_context = _build_market_context()
    except Exception:
        _market_context = None

    # 起点参数：优先用上次找到的最优参数，接着上次继续推理
    start_params = dict((prev_best or {}).get("params") or DEFAULT_PARAMS)
    base_params = start_params
    # 基线始终用默认参数在当前快照上算，作为对比锚点
    baseline = _evaluate(DEFAULT_PARAMS)
    # 把上次最优在最新快照上重评一次，保证数值是最新的
    re_eval = _evaluate(start_params)
    with _lock:
        _state["baseline"] = baseline
        if re_eval:
            _state["best"] = re_eval
        elif prev_best:
            _state["best"] = prev_best
        elif baseline:
            _state["best"] = baseline
        if not _state.get("logic"):
            _state["logic"] = prev_logic or ("延续上一次最优参数" if re_eval else "初始参数基准")
        _state["history"] = prev_history
    _save_state()
    _export_xlsx()   # 训练一开始就把当前最优同步到表格

    fails = 0
    round_no = 0

    while not _stop_event.is_set():
        round_no += 1
        with _lock:
            best = _state["best"]
            history = list(_state["history"])
        # 紧邻上一轮 + 最近几轮轨迹，喂给模型让它接着上一次的推理继续改进
        last_round = history[-1] if history else None
        recent = history[-6:]

        # 每隔若干轮刷新一次实时行情与资讯，让模型感知最新市场环境
        if round_no == 1 or round_no % CONTEXT_REFRESH_ROUNDS == 0:
            try:
                _market_context = _build_market_context()
            except Exception:
                pass

        # 取所有启用且在线的节点，并行推理（Mac + Win 一起算）
        nodes = _enabled_nodes()
        if not nodes:
            with _lock:
                _state["running"] = False
                _state["last_error"] = "没有可用的 Ollama 节点（都离线了），请检查节点配置"
            _save_state()
            return

        base_prompt = _build_prompt(last_round, best, recent, _market_context)
        candidates = []   # [(node, text)]
        node_errs = []

        def _one(node, idx):
            # 差异化探索方向：偶数节点精修、奇数节点探索，避免多节点重复劳动
            prompt = base_prompt
            if idx % 2 == 0:
                prompt += "\n\n（你是精修节点：这一轮在当前最优附近做精细微调，争取小步提升。）"
            else:
                prompt += "\n\n（你是探索节点：这一轮大胆换一种打法或大幅调整参数，去发现全新方向，不要只做微小微调。）"
            return _ask_node(node, [
                {"role": "system", "content": "你是量化策略研究员，只输出 JSON。"},
                {"role": "user", "content": prompt},
            ])

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(nodes))) as ex:
                fut_map = {ex.submit(_one, n, i): (n, i) for i, n in enumerate(nodes)}
                for fut in concurrent.futures.as_completed(fut_map):
                    if _stop_event.is_set():
                        break
                    node, _ = fut_map[fut]
                    try:
                        text = fut.result(timeout=300)
                        if text:
                            candidates.append((node, text))
                    except Exception as exc:
                        node_errs.append(f"{node.get('name')}: {exc}")
            if _stop_event.is_set():
                break  # 停止信号到达，立即结束训练
            fails = 0
        except Exception as exc:
            if _stop_event.is_set():
                break
            fails += 1
            with _lock:
                _state["rounds"] = round_no
                _state["last_error"] = f"第 {round_no} 轮模型调用失败: {exc}"
            _save_state()
            if fails >= 5:
                break
            time.sleep(min(ROUND_PAUSE * fails, 10))
            continue

        if not candidates:
            with _lock:
                _state["rounds"] = round_no
                _state["last_error"] = "；".join(node_errs) or "本轮所有节点无输出"
            _save_state()
            time.sleep(ROUND_PAUSE)
            continue

        # 汇总所有节点的候选：各自解析 + 回测，取本轮最优
        round_best = None
        round_best_params = None
        export_due = False
        for node, text in candidates:
            params = _parse_params(text, base_params) or _mutate(base_params)
            params = _dedupe_params(params, recent) or params
            result = _evaluate(params)
            if result is not None and (round_best is None or _score(result) > _score(round_best)):
                round_best = result
                round_best_params = params
            with _lock:
                best_now = _state["best"]
                improved = result is not None and (best_now is None or _score(result) > _score(best_now))
                if improved and result is not None:
                    result["round"] = round_no
                    _state["best"] = result
                    export_due = True
                _state["history"].append({
                    "round": round_no,
                    "node": node.get("name"),
                    "params": params,
                    "win_rate": result["win_rate"] if result else None,
                    "avg_return": result["avg_return"] if result else None,
                    "pl_ratio": result["pl_ratio"] if result else None,
                    "worst": result["worst"] if result else None,
                    "trades": result["trades"] if result else 0,
                    "reason": params.get("reason", ""),
                    "improved": improved,
                })
                _state["history"] = _state["history"][-MAX_HISTORY:]

        with _lock:
            _state["rounds"] = round_no
            _state["last_error"] = "；".join(node_errs) if node_errs else ""
            if round_best_params and round_best_params.get("reason"):
                _state["logic"] = round_best_params["reason"]
        _save_state()
        if export_due:
            _export_xlsx()   # 本轮刷新了最优，立刻把新数据同步到表格

        # 下一轮沿本轮最优候选继续
        if round_best_params:
            base_params = round_best_params

        time.sleep(ROUND_PAUSE)

    with _lock:
        _state["running"] = False
        _state["stopped_at"] = _now()
    _save_state()


def _pick_default(models):
    if DEFAULT_MODEL in models:
        return DEFAULT_MODEL
    return models[0] if models else DEFAULT_MODEL


@router.get("/models")
def train_models():
    """聚合所有在线节点的模型列表（兼容旧前端下拉）"""
    seen = []
    ok = False
    for node in _load_nodes():
        if not node.get("enabled"):
            continue
        online, models = _node_probe(node["base_url"])
        if online and models:
            ok = True
        for m in models:
            if m not in seen:
                seen.append(m)
    return {"ok": ok or len(seen) > 0, "models": seen, "default": _pick_default(seen) or DEFAULT_MODEL}


@router.get("/nodes")
def train_nodes():
    """返回所有节点的详细状态：在线 / 模型列表 / 启用"""
    result = []
    for node in _load_nodes():
        online, available = _node_probe(node["base_url"])
        result.append({
            "id": node.get("id") or node.get("name"),
            "name": node.get("name"),
            "base_url": node.get("base_url"),
            "model": node.get("model"),
            "enabled": bool(node.get("enabled", True)),
            "online": online,
            "available_models": available,
        })
    return {"ok": True, "nodes": result}


@router.post("/nodes")
def train_nodes_update(payload: dict = Body(...)):
    """新增 / 修改 / 删除 / 启用节点。payload: {"action":"add|update|delete|set", "node":{...}}"""
    action = (payload or {}).get("action")
    data = (payload or {}).get("node") or {}
    nodes = _load_nodes()

    if action == "set":
        # 整体替换（前端保存全部配置）
        new_nodes = payload.get("nodes")
        if isinstance(new_nodes, list):
            nodes = new_nodes
    elif action == "update":
        # 按 id 覆盖已有节点
        base_url = str(data.get("base_url") or "").strip()
        if not base_url:
            return {"ok": False, "message": "缺少 base_url"}
        if not base_url.startswith("http"):
            base_url = "http://" + base_url
        node_id = str(data.get("id") or "").strip() or ("node_" + base_url.replace("://", "_").replace("/", "_").replace(":", "_"))
        entry = {
            "id": node_id,
            "name": str(data.get("name") or node_id).strip(),
            "base_url": base_url.rstrip("/"),
            "model": str(data.get("model") or DEFAULT_MODEL).strip(),
            "enabled": bool(data.get("enabled", True)),
        }
        replaced = False
        for i, n in enumerate(nodes):
            if n.get("id") == node_id:
                nodes[i] = entry
                replaced = True
                break
        if not replaced:
            nodes.append(entry)
    elif action == "add":
        base_url = str(data.get("base_url") or "").strip()
        if not base_url:
            return {"ok": False, "message": "缺少 base_url"}
        if not base_url.startswith("http"):
            base_url = "http://" + base_url
        base_url = base_url.rstrip("/")
        node_id = str(data.get("id") or "").strip() or ("node_" + base_url.replace("://", "_").replace("/", "_").replace(":", "_"))
        # 同地址不允许重复添加：避免误把主节点覆盖掉（旧逻辑 add 按 base_url 覆盖会丢失原节点配置）
        for n in nodes:
            if n.get("base_url").rstrip("/") == base_url:
                return {"ok": False, "message": f"该地址已有节点「{n.get('name')}」，请勿重复添加"}
        nodes.append({
            "id": node_id,
            "name": str(data.get("name") or node_id).strip(),
            "base_url": base_url,
            "model": str(data.get("model") or DEFAULT_MODEL).strip(),
            "enabled": bool(data.get("enabled", True)),
        })
    elif action == "delete":
        node_id = str(data.get("id") or "").strip()
        nodes = [n for n in nodes if n.get("id") != node_id]
    else:
        return {"ok": False, "message": "未知 action"}

    # 至少保留一个节点
    if not nodes:
        nodes = list(DEFAULT_NODES)
    _save_nodes(nodes)
    _invalidate_probe()   # 配置变了，清掉在线探测缓存，让前端立刻看到真实状态
    return {"ok": True, "nodes": _load_nodes()}


@router.get("/status")
def train_status():
    with _lock:
        best = _state["best"]
        elapsed = 0
        if _state["running"] and _state["started_at"]:
            try:
                elapsed = int((datetime.now() - datetime.strptime(_state["started_at"], "%Y-%m-%d %H:%M:%S")).total_seconds())
            except Exception:
                elapsed = 0
        return {
            "running": _state["running"],
            "stopping": _stop_event.is_set() and _state["running"],
            "rounds": _state["rounds"],
            "elapsed": elapsed,
            "model": _state["model"],
            "best_win_rate": best["win_rate"] if best else None,
            "best_avg_return": best.get("avg_return") if best else None,
            "best_strategy": (best.get("params") or {}).get("strategy") if best else None,
            "best_codes": _pick_qualified(best),
            "pick_thresholds": {"strong_avg": STRONG_PICK_AVG, "min_avg": MIN_AVG_FOR_PICK},
            "stopped_at": _state["stopped_at"],
            "last_error": _state["last_error"],
            "exported_at": _export_status()["exported_at"],
        }


@router.get("/picks")
def train_picks():
    """AI 当前最看好的 T+0 分时品种 + 实时行情，供前端表格实时展示。"""
    with _lock:
        best = _state["best"]
        rounds = _state["rounds"]
    picks = []
    best_meta = None
    if best:
        best_meta = {
            "win_rate": best.get("win_rate"),
            "avg_return": best.get("avg_return"),
            "pl_ratio": best.get("pl_ratio"),
            "round": best.get("round"),
            "strategy": (best.get("params") or {}).get("strategy"),
            "reason": (best.get("params") or {}).get("reason"),
        }
        picks_list = _pick_qualified(best)
        codes = [c.get("code") for c in picks_list if c.get("code")]
        quote_map = {}
        if codes:
            try:
                for q in stock.fetch_quotes_tencent(codes):
                    if q and q.get("code"):
                        quote_map[q["code"]] = q
            except Exception:
                quote_map = {}
        for c in picks_list:
            code = c.get("code")
            q = quote_map.get(code) or {}
            picks.append({
                "code": code,
                "name": c.get("name") or q.get("name") or code,
                "price": q.get("price"),
                "change": q.get("change"),
                "change_percent": q.get("change_percent"),
                "outer_volume": q.get("outer_volume"),
                "inner_volume": q.get("inner_volume"),
                "update_time": q.get("update_time"),
                "avg": c.get("avg"),
                "trades": c.get("trades"),
                "tier": c.get("tier"),
            })
    return {"ok": True, "picks": picks, "best": best_meta, "rounds": rounds, "updated_at": _now()}


@router.get("/export")
def train_export():
    """下载当前最优数据表格（WPS 可直接打开）。文件不存在或已陈旧时现生成一份。"""
    if not _HAS_XLSX:
        return {"ok": False, "message": "后端缺少 openpyxl，无法导出表格"}
    if not os.path.exists(EXPORT_FILE):
        _export_xlsx()
    if not os.path.exists(EXPORT_FILE):
        return {"ok": False, "message": "还没有可导出的最优数据，请先开始训练"}
    return FileResponse(
        EXPORT_FILE,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="train_best.xlsx",
    )


@router.post("/start")
def train_start(payload: Optional[dict] = Body(default=None)):
    with _lock:
        if _state["running"]:
            return {"ok": False, "message": "已经在跑了，先点停止"}
    # 状态标签取第一个启用节点配置的真实模型（前端已不再传 model，避免回退成默认值误导）
    model = str((payload or {}).get("model") or "").strip()
    if not model:
        for n in _load_nodes():
            if n.get("enabled"):
                model = str(n.get("model") or DEFAULT_MODEL).strip()
                break
    model = model or DEFAULT_MODEL

    _stop_event.clear()
    thread = threading.Thread(target=_run, args=(model,), daemon=True)
    thread.start()
    return {"ok": True, "model": model}


@router.post("/stop")
def train_stop():
    _stop_event.set()
    return {"ok": True}


@router.get("/summary")
def train_summary():
    with _lock:
        ctx = _market_context
        compact_ctx = None
        if ctx and ctx.get("summary"):
            top_quotes = sorted(ctx.get("quotes") or [], key=lambda x: x.get("amount") or 0, reverse=True)[:15]
            compact_ctx = {
                "updated_at": ctx.get("updated_at"),
                "summary": ctx.get("summary"),
                "news": ctx.get("news"),
                "top_quotes": top_quotes,
            }
        return {
            "ok": True,
            "running": _state["running"],
            "rounds": _state["rounds"],
            "model": _state["model"],
            "logic": _state["logic"],
            "best": _state["best"],
            "baseline": _state["baseline"],
            "history": _state["history"][-20:],
            "started_at": _state["started_at"],
            "stopped_at": _state["stopped_at"],
            "last_error": _state["last_error"],
            "market_context": compact_ctx,
        }


_load_state()
