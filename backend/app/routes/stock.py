from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
import json
import random
import sys
import os
import time
import threading
from datetime import datetime, timedelta
import requests

# 计算文件路径
current_file = os.path.abspath(__file__)
# 从 stock.py 到 routes 目录
routes_dir = os.path.dirname(current_file)
# 从 routes 到 app 目录
app_dir = os.path.dirname(routes_dir)
# 从 app 到 backend 目录
backend_dir = os.path.dirname(app_dir)
# 从 backend 到项目根目录
project_root = os.path.dirname(backend_dir)

# 添加项目根目录到Python路径
sys.path.append(project_root)

# 导入股票更新模块
import importlib.util
stock_updater_path = os.path.join(project_root, "stock_updater.py")
spec = importlib.util.spec_from_file_location("stock_updater", stock_updater_path)
stock_updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stock_updater)

# 从模块中获取函数和变量
update_stock_data = stock_updater.update_stock_data
get_stock_data = stock_updater.get_stock_data
get_group_stocks = stock_updater.get_group_stocks
add_to_watchlist = stock_updater.add_to_watchlist
remove_from_watchlist = stock_updater.remove_from_watchlist
fetch_quotes_tencent = stock_updater.fetch_quotes_tencent
fetch_kline = stock_updater.fetch_kline
STOCKS = stock_updater.STOCKS
search_securities = stock_updater.search_securities
load_watch_data = stock_updater.load_watch_data
add_group = stock_updater.add_group
rename_group = stock_updater.rename_group
delete_group = stock_updater.delete_group
set_stock_group = stock_updater.set_stock_group
DEFAULT_GROUP_ID = stock_updater.DEFAULT_GROUP_ID

router = APIRouter()

VALID_GROUPS = ("etf", "watch")

@router.get("/list")
def get_stock_list(group: str = "etf"):
    """
    获取指定分组的品种列表
    """
    if group not in VALID_GROUPS:
        raise HTTPException(status_code=400, detail=f"未知分组: {group}")
    try:
        stocks = get_group_stocks(group)
        return {
            "group": group,
            "stocks": stocks,
            "count": len(stocks)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取股票列表失败: {str(e)}")

@router.get("/data")
def get_stock_data_api(group: str = "etf"):
    """
    获取指定分组的实时行情（不写Excel，直接返回行情）

    使用同步函数而非 async，FastAPI 会放到线程池执行，
    避免阻塞的 requests 请求卡住事件循环。
    """
    if group not in VALID_GROUPS:
        raise HTTPException(status_code=400, detail=f"未知分组: {group}")
    try:
        stock_data = get_stock_data(group)
        return {
            "group": group,
            "data": stock_data,
            "count": len(stock_data),
            "update_time": stock_data[0]["update_time"] if stock_data else None
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"获取股票数据失败: {str(e)}")

@router.get("/kline")
def get_kline(code: str, range: str = "1m"):
    """按周期获取K线：1y/6m/1m/1w/3d/1d/min。code 可以是 6 位 A 股代码，也可以是 hk/us/sh/sz+代码 symbol。"""
    if not code:
        raise HTTPException(status_code=400, detail="请填写代码")
    try:
        payload = fetch_kline(code, range)
        return {
            "code": code,
            "range": range,
            "mode": payload["mode"],
            "rows": payload["rows"],
            "prev_close": payload["prev_close"],
            "count": len(payload["rows"]),
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"获取K线失败: {str(e)}")


@router.get("/quote")
def get_quote(code: str):
    """获取单只品种的完整行情 + 五档盘口。code 可以是 6 位代码或 hk/us/sh/sz symbol。"""
    if not code:
        raise HTTPException(status_code=400, detail="请填写代码")
    try:
        quotes = fetch_quotes_tencent([code])
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"获取行情失败: {e}")
    if not quotes:
        raise HTTPException(status_code=404, detail=f"未查到 {code} 的行情")
    return quotes[0]

# 全网搜索逻辑已收敛到 data_source.search_securities（经 stock_updater re-export）

@router.get("/search")
def search_stock(q: str = "", limit: int = 20):
    """全网搜索：代码或关键词，覆盖 A股、B股、港股、美股、ETF，仅展示不加入列表"""
    keyword = (q or "").strip()
    if not keyword:
        return {"query": keyword, "results": [], "count": 0}
    try:
        results = search_securities(keyword, limit=max(5, min(limit, 30)))
        return {"query": keyword, "results": results, "count": len(results)}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"搜索失败: {exc}")

# ===== 量化分析（本地 Ollama 模型） =====
OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
QUANT_MODEL = "qwen3.5:4b"


def _avg(values, period):
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def _rsi(closes, period=14):
    if len(closes) <= period:
        return None
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    recent = deltas[-period:]
    gains = sum(d for d in recent if d > 0) / period
    losses = sum(-d for d in recent if d < 0) / period
    if losses == 0:
        return 100.0
    return 100 - 100 / (1 + gains / losses)


def _num(value, digits=3):
    return f"{value:.{digits}f}" if isinstance(value, (int, float)) else "—"


def _fmt_levels(levels):
    return "；".join(f"{p}×{v}手" for p, v in levels) or "无"


# 叙述角度提示，避免每次回复都是同一套模板
_VARIETY_HINTS = [
    "这次先给结论，再解释依据。",
    "这次先从价格位置说起，再给买卖价位。",
    "这次先讲当前强弱，再讲风险和止损。",
    "这次把判断依据说清楚，不要只报点位。",
    "这次按『现在什么情况、该怎么做、哪里认错』的顺序写。",
]

# 模型自己总结的“当前逻辑”与用户教的规则，持久化到文件
LOGIC_FILE = os.path.join(project_root, "quant_logic.json")
_logic_lock = threading.Lock()
_quant_logic = {"rules": [], "model_logic": "", "updated_at": None, "scans": 0, "ts": 0}


def _load_logic():
    if not os.path.exists(LOGIC_FILE):
        return
    try:
        with open(LOGIC_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _quant_logic["rules"] = [str(r)[:200] for r in data.get("rules", [])][:20]
            _quant_logic["model_logic"] = str(data.get("model_logic", ""))
            _quant_logic["updated_at"] = data.get("updated_at")
    except (OSError, ValueError):
        pass


def _save_logic():
    try:
        with _logic_lock:
            data = {
                "rules": list(_quant_logic["rules"]),
                "model_logic": _quant_logic["model_logic"],
                "updated_at": _quant_logic["updated_at"],
            }
        with open(LOGIC_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        print(f"[量化] 保存逻辑失败: {exc}")


_load_logic()


def _quant_system_prompt():
    with _logic_lock:
        logic = _quant_logic["model_logic"]
        rules = list(_quant_logic["rules"])

    prompt = (
        "你是一名 ETF 短线交易分析员。回答时只陈述事实和判断，语气平实、简洁，"
        "不寒暄、不闲聊、不用比喻。禁止出现任何技术指标缩写或术语（如 RSI、MA、MACD、均线、动量、布林带等），"
        "必须换算成普通人能直接懂的说法，例如把『强弱指标偏高』说成『最近涨得偏多、有点过热』，"
        "把『跌破 20 日线』说成『跌破了最近 20 个交易日的平均价』。"
        "每次回答换一个叙述角度，不要套用同一段的句式。"
    )
    if logic:
        prompt += f"\n你目前自己总结的交易逻辑是：{logic}"
    if rules:
        prompt += "\n用户教给你的规则（必须遵守）：" + "；".join(rules)
    return prompt


def _stream_completion(messages, temperature=0.8):
    with requests.post(
        OLLAMA_CHAT_URL,
        json={
            "model": QUANT_MODEL,
            "messages": messages,
            "stream": True,
            "think": False,
            "options": {"temperature": temperature, "top_p": 0.9, "num_predict": 700},
        },
        stream=True,
        timeout=(5, 180),
    ) as resp:
        resp.raise_for_status()
        for raw in resp.iter_lines(decode_unicode=True):
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            piece = (obj.get("message") or {}).get("content") or ""
            if piece:
                yield piece
            if obj.get("done"):
                break


def _complete(messages, temperature=0.8):
    return "".join(_stream_completion(messages, temperature)).strip()


def _build_quant_messages(code):
    """整理实时行情、盘口、K线与技术指标，构造喂给模型的对话内容"""
    quotes = fetch_quotes_tencent([code])
    if not quotes:
        raise HTTPException(status_code=404, detail=f"未查到代码 {code} 的行情")
    quote = quotes[0]

    daily = fetch_kline(code, "6m")["rows"]
    closes = [row["close"] for row in daily]
    volumes = [row["volume"] for row in daily]

    ma5 = _avg(closes, 5)
    ma10 = _avg(closes, 10)
    ma20 = _avg(closes, 20)
    rsi14 = _rsi(closes)

    recent = daily[-20:]
    recent_high = max((row["high"] for row in recent), default=None)
    recent_low = min((row["low"] for row in recent), default=None)

    lines = [
        f"品种：{quote['name']}（{code}）",
        f"实时行情：现价 {quote['price']:.3f}，涨跌额 {quote['change']:+.3f}，"
        f"涨跌幅 {quote['change_percent']:+.2f}%，行情时间 {quote['update_time']}",
        f"盘口：买一量 {quote['bid_volume']} 手，卖一量 {quote['ask_volume']} 手，"
        f"外盘 {quote['outer_volume']} 手，内盘 {quote['inner_volume']} 手",
        f"卖五→卖一：{_fmt_levels(list(reversed(quote['asks'])))}",
        f"买一→买五：{_fmt_levels(quote['bids'])}",
    ]

    # 今日分时：帮助模型判断日内买卖时机
    try:
        minute_rows = fetch_kline(code, "min")["rows"]
    except Exception:
        minute_rows = []
    if minute_rows:
        minute_closes = [row["close"] for row in minute_rows]
        day_high = max(minute_closes)
        day_low = min(minute_closes)
        high_at = minute_rows[minute_closes.index(day_high)]["date"][-5:]
        low_at = minute_rows[minute_closes.index(day_low)]["date"][-5:]
        last = minute_rows[-1]
        cum_volume = last.get("volume") or 0
        cum_amount = last.get("amount") or 0
        vwap = cum_amount / (cum_volume * 100) if cum_volume else None

        lines.append(
            f"今日分时：开盘 {minute_closes[0]:.3f}，最高 {day_high:.3f}（{high_at}），"
            f"最低 {day_low:.3f}（{low_at}），当前 {minute_closes[-1]:.3f}，"
            f"分时均价 {_num(vwap)}，现价{'高于' if vwap and minute_closes[-1] >= vwap else '低于'}均价"
        )
        if len(minute_closes) >= 16:
            tail = minute_closes[-16:]
            lines.append(
                f"最近 15 分钟：从 {tail[0]:.3f} 走到 {tail[-1]:.3f}（{'拉升' if tail[-1] > tail[0] else '回落' if tail[-1] < tail[0] else '走平'}）"
            )

    lines.extend([
        f"最近 10 个交易日收盘（由旧到新）：{'、'.join(f'{c:.3f}' for c in closes[-10:]) or '—'}",
        f"近期平均价：近 5 个交易日 {_num(ma5)}，近 10 个交易日 {_num(ma10)}，近 20 个交易日 {_num(ma20)}",
        f"强弱打分：{_num(rsi14, 1)}（满分 100，50 左右为中性；70 以上表示近期涨得偏多、有回落风险，30 以下表示跌得偏多、有反弹可能）",
        f"近 20 日区间：最高 {_num(recent_high)}，最低 {_num(recent_low)}",
        f"量能：最新日成交量 {volumes[-1]:.0f}，5 日均量 {_num(_avg(volumes, 5))}" if volumes else "量能：—",
    ])

    user_content = (
        "以下是这只 T+0 ETF 的实时与历史数据（T+0 指当天买入当天即可卖出，可反复交易；所有价格单位均为元）：\n"
        + "\n".join(lines)
        + "\n\n请根据以上数据，客观说明当前的实际情况，并给出结论：\n"
        "1. 现在这个位置适合买入还是观望，如果买入，合理的挂单价位区间；\n"
        "2. 上涨到什么价位建议卖出，下跌到什么价位必须止损；\n"
        "3. 当前盘面和分时走势是偏强还是偏弱，是否适合立即动手；\n"
        "4. 接下来一两个小时和明天大致会怎么走，重点关注的价位是哪几个。\n"
        "要求：语言平实直白，像向不懂行情的人解释，避免任何指标缩写和专业术语（RSI、MA、均线、动量等一律不许出现），"
        "必须换成『最近几天的平均价』『涨得偏多』这类日常说法；价格一律用「元」作单位，不要用「分」；"
        "不要用星号、井号、表格或编号列表；正文分成 3 到 5 段，总共 200 到 300 字；"
        "数据里没有的内容不要编造；\n"
        "正文之后，必须再加一段结尾总结，第一行固定写「具体操作：」，然后用三到四行短句，"
        "只写价位和动作、不写理由，格式如下：\n"
        "现在：<动手买 / 先观望 / 只减不加，一句话说明>\n"
        "买入：<具体价位区间，元>\n"
        "卖出：<具体价位或条件>\n"
        "止损：<具体价位，跌破就走>\n"
        "最后单独一行写「以上只是个人看法，仅供参考，自己拿主意」。"
    )

    return [
        {"role": "system", "content": _quant_system_prompt()},
        {"role": "user", "content": user_content + "\n" + random.choice(_VARIETY_HINTS)},
    ]


@router.get("/quant/analyze")
def quant_analyze(code: str):
    """调用本地 Ollama 模型，流式返回该品种的量化分析"""
    if not code.isdigit() or len(code) != 6:
        raise HTTPException(status_code=400, detail="请填写 6 位数字股票代码")

    try:
        messages = _build_quant_messages(code)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"准备分析数据失败: {str(e)}")

    def generate():
        try:
            with requests.post(
                OLLAMA_CHAT_URL,
                json={
                    "model": QUANT_MODEL,
                    "messages": messages,
                    "stream": True,
                    "think": False,
                    "options": {"temperature": 0.85, "top_p": 0.9, "num_predict": 700},
                },
                stream=True,
                timeout=(5, 300),
            ) as resp:
                resp.raise_for_status()
                for raw in resp.iter_lines(decode_unicode=True):
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except ValueError:
                        continue
                    if obj.get("error"):
                        yield f"\n[模型错误] {obj['error']}"
                        return
                    piece = (obj.get("message") or {}).get("content") or ""
                    if piece:
                        yield piece
                    if obj.get("done"):
                        break
        except requests.exceptions.ConnectionError:
            yield "[无法连接本地 Ollama 服务 127.0.0.1:11434，请先启动 Ollama]"
        except Exception as e:
            yield f"[分析失败] {e}"

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ===== 后台量化扫描：自动打分排序 + 最强预测 =====
_quant_lock = threading.Lock()
_quant_snapshot = {"update_time": None, "ranking": [], "count": 0, "ts": 0}
_quant_prediction = {
    "code": "", "name": "", "score": 0, "text": "",
    "update_time": None, "pending": False, "ts": 0,
}


def _is_trading_time():
    now = datetime.now()
    if now.weekday() >= 5:
        return False
    minutes = now.hour * 60 + now.minute
    return (555 <= minutes <= 695) or (775 <= minutes <= 905)


def _quant_codes():
    # 排行只覆盖 T+0 ETF，自选股仍可在下方单只分析
    return [item["code"] for item in STOCKS]


def _is_fixed_income(code, name):
    """债券/货币类 ETF（511 开头，或名称含债/货币等）——慢牛低波动，不适合 T+0 短线"""
    code = str(code or "")
    name = str(name or "")
    if code.startswith("511"):
        return True
    return any(k in name for k in ("债", "货币", "添益", "日利", "财富宝", "快线", "日日鑫", "增利"))


def _score_stock(quote, daily, minute_rows):
    """用均线、动量、RSI、位置、盘口与分时给单只 ETF 打 0-100 分"""
    closes = [row["close"] for row in daily]
    if len(closes) < 20:
        return None

    price = quote["price"]
    ma5, ma10, ma20 = _avg(closes, 5), _avg(closes, 10), _avg(closes, 20)
    rsi = _rsi(closes)
    recent = daily[-20:]
    high20 = max(row["high"] for row in recent)
    low20 = min(row["low"] for row in recent)
    position = (price - low20) / max(high20 - low20, 1e-6)
    momentum = (price / closes[-6] - 1) * 100 if len(closes) >= 6 and closes[-6] else 0.0

    score = 50.0
    reasons = []

    if ma5 and ma10 and ma20:
        if price > ma5 > ma10 > ma20:
            score += 16
            reasons.append("短中期走势一致向上")
        elif price > ma20:
            score += 6
            reasons.append("站上近20日均价")
        else:
            score -= 8
            reasons.append("跌破近20日均价")

    score += max(-10.0, min(10.0, momentum * 1.5))
    if momentum >= 0.5:
        reasons.append(f"5日涨 {momentum:.1f}%")
    elif momentum <= -1.0:
        reasons.append(f"5日跌 {abs(momentum):.1f}%")

    if rsi is not None:
        if 50 <= rsi <= 68:
            score += 6
            reasons.append("涨势偏强，但还没过热")
        elif rsi > 75:
            score -= 8
            reasons.append("涨得偏多，有过热风险")
        elif rsi < 35:
            score -= 4

    if position >= 0.85:
        score += 8
        reasons.append("接近20日最高点")
    elif position <= 0.2:
        score -= 5
        reasons.append("处于20日低位")

    bid, ask = quote["bid_volume"], quote["ask_volume"]
    if bid + ask > 0:
        imbalance = (bid - ask) / (bid + ask)
        score += max(-8.0, min(8.0, imbalance * 10))
        if imbalance >= 0.15:
            reasons.append("买盘挂单占优")
        elif imbalance <= -0.15:
            reasons.append("卖盘压制明显")

    outer, inner = quote["outer_volume"], quote["inner_volume"]
    if outer + inner > 0:
        score += max(-6.0, min(6.0, (outer - inner) / (outer + inner) * 8))

    if minute_rows:
        last = minute_rows[-1]
        cum_volume = last.get("volume") or 0
        vwap = (last.get("amount") or 0) / (cum_volume * 100) if cum_volume else None
        if vwap:
            if last["close"] >= vwap:
                score += 4
                reasons.append("分时在均价上方")
            else:
                score -= 3
                reasons.append("分时在均价下方")

    scored = round(max(0.0, min(100.0, score)), 1)
    out_reasons = reasons[:4]
    if _is_fixed_income(quote["code"], quote["name"]):
        # 固收类慢牛低波动，天生均线多头+贴新高，原始评分虚高霸榜；
        # 降权 30 分，让真正有 T+0 波动空间的权益/商品类排到前面
        scored = round(max(0.0, scored - 30), 1)
        out_reasons = out_reasons + ["固收类，波动小，评分下调"]
    return {
        "code": quote["code"],
        "name": quote["name"],
        "price": quote["price"],
        "change_percent": quote["change_percent"],
        "score": scored,
        "reasons": out_reasons,
    }


def _refresh_quant_ranking():
    codes = _quant_codes()
    quotes = fetch_quotes_tencent(codes) or []
    quote_map = {item["code"]: item for item in quotes}

    ranking = []
    for code in codes:
        quote = quote_map.get(code)
        if not quote:
            continue
        try:
            daily = fetch_kline(code, "1m")["rows"]
            minute_rows = fetch_kline(code, "min")["rows"]
        except Exception:
            continue
        scored = _score_stock(quote, daily, minute_rows)
        if scored:
            ranking.append(scored)

    ranking.sort(key=lambda item: item["score"], reverse=True)
    if not ranking:
        # 上游暂时不可用时保留上一轮结果，避免排行闪空
        return
    with _quant_lock:
        _quant_snapshot.update({
            "update_time": datetime.now().strftime("%H:%M:%S"),
            "ranking": ranking,
            "count": len(ranking),
            "ts": time.time(),
        })
    with _logic_lock:
        _quant_logic["scans"] += 1


def _generate_prediction(code):
    return _complete(_build_quant_messages(code), temperature=0.85)


def _refresh_quant_prediction():
    with _quant_lock:
        ranking = list(_quant_snapshot["ranking"])
        prediction = dict(_quant_prediction)

    if not ranking:
        return
    top = ranking[0]
    fresh = (
        prediction["code"] == top["code"]
        and prediction["text"]
        and time.time() - prediction["ts"] < 900
    )
    if fresh:
        with _quant_lock:
            _quant_prediction["score"] = top["score"]
        return

    if prediction["pending"] and time.time() - prediction["ts"] < 60:
        return

    with _quant_lock:
        _quant_prediction.update({
            "code": top["code"],
            "name": top["name"],
            "score": top["score"],
            "pending": True,
            "ts": time.time(),
        })

    try:
        text = _generate_prediction(top["code"])
    except Exception as exc:
        text = ""
        print(f"[量化] 生成预测失败: {exc}")

    with _quant_lock:
        _quant_prediction.update({
            "code": top["code"],
            "name": top["name"],
            "score": top["score"],
            "text": text,
            "pending": False,
            "update_time": datetime.now().strftime("%H:%M:%S"),
            "ts": time.time(),
        })


def _refresh_quant_logic():
    with _quant_lock:
        ranking = list(_quant_snapshot["ranking"])[:5]
    with _logic_lock:
        logic_text = _quant_logic["model_logic"]
        scans = _quant_logic["scans"]
        last_ts = _quant_logic["ts"]

    if not ranking:
        return
    if logic_text and time.time() - last_ts < 600:
        return

    brief = "\n".join(
        f"{i + 1}. {r['code']} {r['name']} 强度 {r['score']}，理由：{'、'.join(r['reasons']) or '—'}"
        for i, r in enumerate(ranking)
    )
    prompt = (
        "这是刚扫描出来的 T+0 ETF 强度榜：\n" + brief
        + f"\n\n已连续扫描 {scans} 轮，用户设定的规则需要遵守。"
        "请客观、平实地说明当前挑选品种的标准、买入时机、卖出时机和止损方式。"
        "不要使用任何指标缩写或专业术语，不要套用固定模板，200 字以内。"
    )
    try:
        text = _complete(
            [
                {"role": "system", "content": _quant_system_prompt()},
                {"role": "user", "content": prompt},
            ],
            temperature=0.85,
        )
    except Exception as exc:
        print(f"[量化] 生成逻辑失败: {exc}")
        return

    if not text:
        return
    with _logic_lock:
        _quant_logic.update({
            "model_logic": text,
            "updated_at": datetime.now().strftime("%m-%d %H:%M"),
            "ts": time.time(),
        })
    _save_logic()


# ===== 市场规律：偏离度观察 + 策略模拟胜率 =====
_market_lock = threading.Lock()
_market_cache = {"data": None, "ts": 0}

STRATEGY_META = [
    ("revert", "偏离回归", "前一日价格低于近 20 日均价 2% 以上，次日开盘买、收盘卖"),
    ("trend", "趋势跟随", "走势连续向上且站上近 5 日均价，次日开盘买、收盘卖"),
    ("oversold", "超跌反弹", "近期跌得明显偏多（强弱打分低于 30），次日开盘买、收盘卖"),
    ("breakout", "突破新高", "价格创出近 20 日新高，次日开盘买、收盘卖"),
]


def _simulate_market(rows):
    """按日线模拟 T+0：信号次日开盘买入、当日收盘卖出，返回各策略每笔收益(%)"""
    n = len(rows)
    if n < 25:
        return {}

    opens = [r["open"] for r in rows]
    closes = [r["close"] for r in rows]
    highs = [r["high"] for r in rows]
    trades = {key: [] for key, _, _ in STRATEGY_META}

    for i in range(21, n):
        prev = i - 1
        if opens[i] <= 0 or closes[i] <= 0:
            continue

        ma5 = sum(closes[prev - 4:prev + 1]) / 5
        ma10 = sum(closes[prev - 9:prev + 1]) / 10
        ma20 = sum(closes[prev - 19:prev + 1]) / 20
        if ma20 <= 0:
            continue

        # 双边手续费按 0.03% 估
        ret = (closes[i] - opens[i]) / opens[i] * 100 - 0.03
        deviation = (closes[prev] - ma20) / ma20

        if deviation <= -0.02:
            trades["revert"].append(ret)
        if ma5 > ma10 > ma20 and closes[prev] > ma5:
            trades["trend"].append(ret)
        if closes[prev] >= max(highs[prev - 19:prev + 1]):
            trades["breakout"].append(ret)

        deltas = [closes[k] - closes[k - 1] for k in range(prev - 14, prev + 1)]
        gains = sum(d for d in deltas if d > 0) / 14
        losses = sum(-d for d in deltas if d < 0) / 14
        rsi = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
        if rsi < 30:
            trades["oversold"].append(ret)

    return trades


def _summarize_trades(name, desc, rets):
    trades = len(rets)
    if not trades:
        return {
            "name": name, "desc": desc, "trades": 0, "win_rate": 0.0,
            "avg_return": 0.0, "pl_ratio": 0.0, "worst": 0.0,
        }

    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0

    return {
        "name": name,
        "desc": desc,
        "trades": trades,
        "win_rate": round(len(wins) / trades * 100, 1),
        "avg_return": round(sum(rets) / trades, 2),
        "pl_ratio": round(avg_win / avg_loss, 2) if avg_loss else 0.0,
        "worst": round(min(rets), 2),
    }


def _build_action(key, item):
    """把当前信号翻译成具体到 ETF、价位和止损的动作"""
    code, name, price = item["code"], item["name"], item["price"]

    if key == "revert":
        text = (
            f'{code} {name} 现价 {price:.3f}（比近 20 日均价低 {abs(item["deviation"]):.2f}%）：'
            f'明天开盘 {price * 0.995:.3f}~{price * 1.005:.3f} 分批低吸，'
            f'反弹到均价 {item["ma20"]:.3f} 附近先走，跌破 {price * 0.985:.3f} 止损。'
        )
    elif key == "trend":
        text = (
            f'{code} {name} 现价 {price:.3f}（5 日涨 {item["momentum"]:.1f}%）：'
            f'走势没坏，回落到近 5 日均价 {item["ma5"]:.3f} 附近可以跟，'
            f'跌破 {min(item["ma10"], price * 0.985):.3f}（近 10 日均价位置）就撤。'
        )
    elif key == "oversold":
        text = (
            f'{code} {name} 现价 {price:.3f}（近期跌得偏多）：'
            f'明天开盘轻仓试，反弹到近 20 日均价 {item["ma20"]:.3f} 附近先走，'
            f'跌破 {price * 0.98:.3f} 认错。'
        )
    else:
        level = item["prev_high"]
        text = (
            f'{code} {name} 现价 {price:.3f}（刚站上近 20 日最高点 {level:.3f}）：'
            f'放量站稳 {level:.3f} 上方再跟，目标看 {price * 1.02:.3f}，'
            f'跌回 {level * 0.995:.3f} 下方止损。'
        )

    return {"code": code, "name": name, "text": text}


def _refresh_market_patterns():
    codes = [item["code"] for item in STOCKS]
    names = {item["code"]: item["name"] for item in STOCKS}

    try:
        quotes = {quote["code"]: quote for quote in fetch_quotes_tencent(codes)}
    except Exception:
        quotes = {}

    aggregated = {key: [] for key, _, _ in STRATEGY_META}
    candidates = {key: [] for key, _, _ in STRATEGY_META}
    deviations = []
    max_days = 0

    for code in codes:
        try:
            rows = fetch_kline(code, "6m")["rows"]
        except Exception:
            continue
        if len(rows) < 25:
            continue

        max_days = max(max_days, len(rows))
        closes = [row["close"] for row in rows]
        highs = [row["high"] for row in rows]
        quote = quotes.get(code) or {}
        price = quote.get("price") or closes[-1]
        if not price:
            continue

        ma5 = sum(closes[-5:]) / 5
        ma10 = sum(closes[-10:]) / 10
        ma20 = sum(closes[-20:]) / 20
        if ma20 <= 0:
            continue

        deviation = (price - ma20) / ma20 * 100
        deviations.append({
            "code": code,
            "name": names.get(code, code),
            "deviation": round(deviation, 2),
        })

        deltas = [closes[i] - closes[i - 1] for i in range(len(closes) - 14, len(closes))]
        gains = sum(d for d in deltas if d > 0) / 14
        losses = sum(-d for d in deltas if d < 0) / 14
        rsi = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
        momentum = (price / closes[-6] - 1) * 100 if len(closes) >= 6 else 0.0
        prev_high = max(highs[-20:])

        base = {
            "code": code,
            "name": names.get(code, code),
            "price": round(float(price), 3),
            "change_percent": quote.get("change_percent", 0),
        }

        if deviation <= -2:
            candidates["revert"].append({**base, "deviation": deviation, "ma20": ma20})
        if ma5 > ma10 > ma20 and price > ma5:
            candidates["trend"].append({**base, "momentum": momentum, "ma5": ma5, "ma10": ma10})
        if rsi < 30:
            candidates["oversold"].append({**base, "rsi": rsi, "ma20": ma20})
        if price >= prev_high:
            candidates["breakout"].append({**base, "prev_high": prev_high})

        for key, rets in _simulate_market(rows).items():
            aggregated[key].extend(rets)

    actions = {}
    if candidates["revert"]:
        actions["revert"] = _build_action(
            "revert", min(candidates["revert"], key=lambda item: item["deviation"])
        )
    if candidates["trend"]:
        actions["trend"] = _build_action(
            "trend", max(candidates["trend"], key=lambda item: item["momentum"])
        )
    if candidates["oversold"]:
        actions["oversold"] = _build_action(
            "oversold", min(candidates["oversold"], key=lambda item: item["rsi"])
        )
    if candidates["breakout"]:
        actions["breakout"] = _build_action(
            "breakout", max(candidates["breakout"], key=lambda item: item["prev_high"])
        )

    strategies = []
    for key, name, desc in STRATEGY_META:
        summary = _summarize_trades(name, desc, aggregated[key])
        summary["action"] = actions.get(key)
        strategies.append(summary)
    strategies.sort(key=lambda item: item["win_rate"], reverse=True)

    buckets = [
        ("< -3%", lambda d: d < -3),
        ("-3% ~ -1.5%", lambda d: -3 <= d < -1.5),
        ("-1.5% ~ 0", lambda d: -1.5 <= d < 0),
        ("0 ~ 1.5%", lambda d: 0 <= d < 1.5),
        ("1.5% ~ 3%", lambda d: 1.5 <= d < 3),
        ("> 3%", lambda d: d >= 3),
    ]
    distribution = [
        {"label": label, "count": sum(1 for item in deviations if test(item["deviation"]))}
        for label, test in buckets
    ]

    deviations.sort(key=lambda item: item["deviation"])
    data = {
        "updated_at": datetime.now().strftime("%m-%d %H:%M"),
        "universe": len(deviations),
        "days": max_days,
        "avg_deviation": round(
            sum(item["deviation"] for item in deviations) / len(deviations), 2
        ) if deviations else 0.0,
        "distribution": distribution,
        "strategies": strategies,
        "best": next((s for s in strategies if s["trades"]), None),
        "low": deviations[:5],
        "high": list(reversed(deviations[-5:])),
    }

    with _market_lock:
        _market_cache["data"] = data
        _market_cache["ts"] = time.time()


def _maybe_refresh_market():
    with _market_lock:
        data = _market_cache["data"]
        ts = _market_cache["ts"]
    if data and time.time() - ts < 900:
        return
    _refresh_market_patterns()


@router.get("/quant/think")
def quant_think(code: str = ""):
    """持续推理：对当前最强候选（或指定代码）生成一轮全新分析，流式返回"""
    if code and (not code.isdigit() or len(code) != 6):
        raise HTTPException(status_code=400, detail="请填写 6 位数字股票代码")

    if not code:
        with _quant_lock:
            ranking = list(_quant_snapshot["ranking"])
        if not ranking:
            try:
                _refresh_quant_ranking()
            except Exception:
                pass
            with _quant_lock:
                ranking = list(_quant_snapshot["ranking"])
        if not ranking:
            raise HTTPException(status_code=503, detail="排行还没算出来，稍后再试")
        code = ranking[0]["code"]

    try:
        messages = _build_quant_messages(code)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"准备推理数据失败: {exc}")

    def generate():
        try:
            yield from _stream_completion(messages, temperature=0.9)
        except requests.exceptions.ConnectionError:
            yield "[无法连接本地 Ollama 服务 127.0.0.1:11434]"
        except Exception as exc:
            yield f"[推理失败] {exc}"

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/quant/market")
def quant_market():
    """市场规律：当前偏离度分布 + 各策略模拟胜率（15 分钟更新一次）"""
    with _market_lock:
        data = _market_cache["data"]
        ts = _market_cache["ts"]

    if not data or time.time() - ts > 900:
        try:
            _refresh_market_patterns()
            with _market_lock:
                data = _market_cache["data"]
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"市场规律计算失败: {exc}")
    return data


def _quant_worker():
    time.sleep(3)
    while True:
        try:
            _refresh_quant_ranking()
            _refresh_quant_prediction()
            _refresh_quant_logic()
            _maybe_refresh_market()
        except Exception as exc:
            print(f"[量化] 后台任务异常: {exc}")
        scan_gap = 180 if len(STOCKS) > 50 else 60
        time.sleep(scan_gap if _is_trading_time() else 300)


@router.get("/quant/rank")
def quant_rank():
    """返回后台扫描出的最强候选排行（必要时同步补算一次）"""
    with _quant_lock:
        snapshot = dict(_quant_snapshot)
    if not snapshot["ranking"] or time.time() - snapshot["ts"] > 180:
        try:
            _refresh_quant_ranking()
            with _quant_lock:
                snapshot = dict(_quant_snapshot)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"量化扫描失败: {exc}")
    return snapshot


@router.get("/quant/prediction")
def quant_prediction():
    """返回后台模型对当前最强候选的预测文本"""
    with _quant_lock:
        prediction = dict(_quant_prediction)
    prediction.pop("ts", None)
    return prediction


@router.get("/quant/logic")
def quant_logic_view():
    """返回模型当前自述的交易逻辑、用户教的规则和最近的排行"""
    with _logic_lock:
        data = {
            "rules": list(_quant_logic["rules"]),
            "model_logic": _quant_logic["model_logic"],
            "updated_at": _quant_logic["updated_at"],
            "scans": _quant_logic["scans"],
        }
    with _quant_lock:
        top = list(_quant_snapshot["ranking"])[:5]

    data["top"] = [
        {"code": r["code"], "name": r["name"], "score": r["score"], "reasons": r["reasons"]}
        for r in top
    ]
    return data


@router.post("/quant/rules")
def add_quant_rule(payload: dict):
    """教模型一条规则，后续预测、逻辑自述和对话都会遵守"""
    rule = str(payload.get("rule", "")).strip()
    if not rule:
        raise HTTPException(status_code=400, detail="规则不能为空")

    with _logic_lock:
        if len(_quant_logic["rules"]) >= 20:
            _quant_logic["rules"].pop(0)
        _quant_logic["rules"].append(rule[:200])
        _quant_logic["model_logic"] = ""
        _quant_logic["ts"] = 0
        rules = list(_quant_logic["rules"])

    _save_logic()
    threading.Thread(target=_refresh_quant_logic, daemon=True).start()
    return {"message": "已记住这条规则", "rules": rules}


@router.delete("/quant/rules")
def clear_quant_rules():
    with _logic_lock:
        _quant_logic["rules"] = []
        _quant_logic["model_logic"] = ""
        _quant_logic["ts"] = 0
    _save_logic()
    return {"message": "已清空规则"}


@router.post("/quant/chat")
def quant_chat(payload: dict):
    """与本地模型直接对话，自动带上当前排行和它自己的逻辑"""
    message = str(payload.get("message", "")).strip()
    if not message:
        raise HTTPException(status_code=400, detail="请输入内容")

    history = payload.get("history") or []
    with _quant_lock:
        ranking = list(_quant_snapshot["ranking"])[:5]

    context = "\n".join(
        f"{i + 1}. {r['code']} {r['name']} 强度 {r['score']}，{'、'.join(r['reasons'])}"
        for i, r in enumerate(ranking)
    ) or "暂无排行"

    messages = [
        {"role": "system", "content": _quant_system_prompt()},
        {"role": "system", "content": "最近一轮 T+0 ETF 强度排行：\n" + context},
    ]
    for item in history[-8:]:
        content = str(item.get("content", "")).strip()[:1500]
        if content:
            role = "assistant" if item.get("role") == "assistant" else "user"
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": message[:1500]})

    def generate():
        try:
            yield from _stream_completion(messages, temperature=0.85)
        except requests.exceptions.ConnectionError:
            yield "[无法连接本地 Ollama 服务 127.0.0.1:11434]"
        except Exception as exc:
            yield f"[对话失败] {exc}"

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


threading.Thread(target=_quant_worker, name="quant-worker", daemon=True).start()


def _watch_payload():
    """统一返回 {groups, stocks, count}"""
    data = load_watch_data()
    return {"groups": data["groups"], "stocks": data["stocks"], "count": len(data["stocks"])}


# ===== 个股 / ETF 重要资讯（东方财富公告，支持多年翻页） =====
NEWS_CACHE = {}
_news_lock = threading.Lock()
NEWS_CACHE_TTL = 600
NEWS_MAX_YEARS = 10
# 过滤无实质信息量的例行公告
NEWS_NOISE_KEYWORDS = (
    "网站维护", "系统维护", "平台维护", "维护通知",
    "招募说明书", "托管协议", "基金合同", "销售机构", "代销机构",
    "网上交易", "网上直销", "客服电话", "增加代销",
)


def _is_noise_announcement(title):
    return any(k in title for k in NEWS_NOISE_KEYWORDS)


def _fetch_announcements(code, ann_type, page, page_size):
    """拉取东方财富公告列表，返回 (total, list)"""
    resp = requests.get(
        "https://np-anotice-stock.eastmoney.com/api/security/ann",
        params={
            "sr": -1, "page_size": page_size, "page_index": page,
            "ann_type": ann_type, "client_source": "web", "stock_list": code,
        },
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 Chrome/120 Safari/537.36",
            "Referer": "https://data.eastmoney.com/",
        },
        timeout=12,
    )
    resp.raise_for_status()
    data = resp.json().get("data") or {}
    return data.get("total_hits") or 0, data.get("list") or []


@router.get("/news")
def stock_news(code: str = "", page: int = 1, page_size: int = 10):
    """某只个股/ETF 的重要资讯（公司/基金公告），按时间倒序分页，覆盖近十年"""
    code = code.strip()
    if not code.isdigit() or len(code) != 6:
        raise HTTPException(status_code=400, detail="请填写 6 位数字代码")
    page = max(1, min(int(page), 200))
    page_size = max(1, min(int(page_size), 20))

    cache_key = (code, page, page_size)
    now = time.time()
    with _news_lock:
        hit = NEWS_CACHE.get(cache_key)
        if hit and now - hit[0] < NEWS_CACHE_TTL:
            return hit[1]

    try:
        total, rows = _fetch_announcements(code, "A", page, page_size)
        if total == 0:  # ETF / 基金走基金公告
            total, rows = _fetch_announcements(code, "FUND", page, page_size)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"资讯获取失败: {exc}")

    cutoff = (datetime.now() - timedelta(days=365 * NEWS_MAX_YEARS)).strftime("%Y-%m-%d")
    items = []
    reached_old = False
    for a in rows:
        date = (a.get("notice_date") or "")[:10]
        if date and date < cutoff:
            reached_old = True
            continue
        title = a.get("title") or a.get("title_ch") or ""
        if _is_noise_announcement(title):
            continue
        cols = a.get("columns") or []
        items.append({
            "title": title,
            "date": date,
            "category": (cols[0].get("column_name") if cols else "") or "",
            "url": f"https://data.eastmoney.com/notices/detail/{code}/{a.get('art_code', '')}.html",
        })

    has_more = (not reached_old) and page * page_size < total
    payload = {
        "code": code, "page": page, "page_size": page_size,
        "total": total, "has_more": has_more, "items": items,
        "source": "东方财富公告",
    }
    with _news_lock:
        if len(NEWS_CACHE) > 500:
            NEWS_CACHE.clear()
        NEWS_CACHE[cache_key] = (now, payload)
    return payload


@router.get("/watchlist")
def get_watchlist():
    """获取自选股（含分组结构）"""
    try:
        return _watch_payload()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取自选股失败: {str(e)}")

@router.post("/watchlist")
def add_watchlist(payload: dict):
    """把股票加入自选，可选 group_id 指定分组（缺省默认组）。支持 6 位数字 A 股代码，也支持带市场前缀的 symbol（hk00700 / usAAPL / sh600519）。"""
    code = str(payload.get("code", "")).strip()
    group_id = str(payload.get("group_id", "") or "").strip() or DEFAULT_GROUP_ID
    if not code:
        raise HTTPException(status_code=400, detail="请填写代码")

    # 支持三种输入：6 位 A 股数字 / 带前缀 symbol / 纯数字港股(5位)
    symbol = code
    if code.isdigit() and len(code) == 6:
        symbol = stock_updater.to_symbol(code)
    elif code.isdigit() and len(code) == 5:
        symbol = "hk" + code
    elif not code.lower().startswith(("sh", "sz", "bj", "hk", "us")):
        raise HTTPException(status_code=400, detail="代码格式不对，A 股是 6 位数字，港股 5 位或 hk 前缀，美股 us 前缀")

    try:
        quotes = fetch_quotes_tencent([symbol])
        if not quotes:
            raise HTTPException(status_code=404, detail=f"未查到 {code} 的行情")
        q = quotes[0]
        # 存原始 symbol（带前缀），保证后续 fetch_quotes_tencent / fetch_kline 都能直接用
        stored_code = symbol
        if any(item["code"] == stored_code for item in load_watch_data()["stocks"]):
            return {"message": f"{q['name']} 已在自选中，无需重复添加", **_watch_payload()}
        add_to_watchlist(stored_code, q["name"], group_id)
        return {"message": f"已添加 {q['name']}", **_watch_payload()}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"添加自选股失败: {str(e)}")

@router.delete("/watchlist/{code}")
def delete_watchlist(code: str):
    """从自选中移除"""
    try:
        remove_from_watchlist(code)
        return {"message": "已移除", **_watch_payload()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"移除自选股失败: {str(e)}")

@router.post("/watchlist/groups")
def create_watch_group(payload: dict):
    """新建分组"""
    name = str(payload.get("name", "")).strip()
    try:
        add_group(name)
        return {"message": "已创建分组", **_watch_payload()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"新建分组失败: {str(e)}")

@router.put("/watchlist/groups/{gid}")
def update_watch_group(gid: str, payload: dict):
    """重命名分组"""
    name = str(payload.get("name", "")).strip()
    try:
        rename_group(gid, name)
        return {"message": "已重命名", **_watch_payload()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重命名分组失败: {str(e)}")

@router.delete("/watchlist/groups/{gid}")
def remove_watch_group(gid: str, mode: str = "morph"):
    """删除分组。mode=morph 组内股票移到默认组；mode=purge 连股票一起删。"""
    if mode not in ("morph", "purge"):
        mode = "morph"
    try:
        delete_group(gid, mode)
        return {"message": "已删除分组", **_watch_payload()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"删除分组失败: {str(e)}")

@router.put("/watchlist/{code}/group")
def move_watch_stock(code: str, payload: dict):
    """把自选股改到指定分组"""
    group_id = str(payload.get("group_id", "") or "").strip() or DEFAULT_GROUP_ID
    try:
        set_stock_group(code, group_id)
        return {"message": "已改组", **_watch_payload()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"改组失败: {str(e)}")

@router.post("/update")
def update_stocks():
    """
    手动更新股票数据并写入Excel（在线程池中执行，不阻塞其他请求）
    """
    try:
        df = update_stock_data()
        if df is None:
            raise HTTPException(status_code=503, detail="更新股票数据失败，请检查网络连接")

        stock_data = df.to_dict(orient="records")
        
        return {
            "message": "股票数据更新成功",
            "data": stock_data,
            "count": len(stock_data),
            "update_time": stock_data[0]["update_time"] if stock_data else None
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"更新股票数据失败: {str(e)}")
