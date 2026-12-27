#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
股票数据自动更新工具（兼容层）
==============================

底层的数据抓取 / K线 / 搜索 / 自选股分组逻辑已统一收敛到 data_source.py，
本文件只负责：
  * 把数据层符号 re-export 出去，保证 routes/stock.py 通过 importlib
    读取 stock_updater.xxx 的旧链路继续可用；
  * 把行情写入 Excel（update_stock_data）与命令行入口（main）。

被外部引用的名字（routes/stock.py 会取）：
  update_stock_data, get_stock_data, get_group_stocks,
  add_to_watchlist, remove_from_watchlist, fetch_quotes_tencent,
  fetch_kline, search_securities, STOCKS, to_symbol, load_watchlist
"""

import os
from datetime import datetime

import pandas as pd

from data_source import (  # noqa: F401  —— 以下均为对外 re-export
    STOCKS,
    NAME_MAP,
    CATEGORY_MAP,
    to_symbol,
    to_ts_code,
    parse_levels,
    parse_sina_levels,
    parse_quote_time,
    parse_tencent_quote,
    fetch_quotes_tencent,
    fetch_quotes_sina,
    fetch_tushare_daily,
    fetch_kline,
    KLINE_RANGES,
    get_stock_data,
    get_group_stocks,
    fetch_from_sources,
    fill_category,
    load_watchlist,
    save_watchlist,
    load_watch_data,
    save_watch_data,
    add_to_watchlist,
    remove_from_watchlist,
    add_group,
    rename_group,
    delete_group,
    set_stock_group,
    DEFAULT_GROUP_ID,
    search_securities,
    load_env,
)

# 项目根目录与输出文件（Excel 写入仍在本层）
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_FILE = os.path.join(BASE_DIR, "stock_tracker.xlsx")


def update_stock_data():
    """更新所有自选股数据并保存到Excel文件，失败返回 None"""
    print(f"[{datetime.now()}] 开始更新股票数据...")

    try:
        # 保存到表格时强制抓取最新行情，不使用缓存
        stock_data = get_stock_data(use_cache=False)
    except Exception as e:
        print(f"获取股票数据失败: {e}")
        return None

    df = pd.DataFrame(stock_data)[
        ["code", "name", "category", "price", "change", "change_percent",
         "bid_volume", "ask_volume", "outer_volume", "inner_volume", "update_time"]
    ]

    try:
        with pd.ExcelWriter(OUTPUT_FILE, engine="openpyxl", mode="w") as writer:
            df.to_excel(writer, sheet_name="自选股追踪", index=False)
        print(f"[{datetime.now()}] 股票数据已更新到 {OUTPUT_FILE}")
        return df
    except Exception as e:
        print(f"保存Excel文件失败: {e}")
        return None


def create_auto_update_script():
    """创建自动更新脚本"""
    script_path = os.path.join(BASE_DIR, "auto_update_stocks.sh")
    script_content = """#!/bin/bash
# 股票数据自动更新脚本
cd "$(dirname "$0")"
python3 stock_updater.py
"""
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script_content)
    os.chmod(script_path, 0o755)


def main():
    df = update_stock_data()

    if df is not None:
        print("\n更新后的股票数据:")
        print(df)
    else:
        print("\n数据更新失败，请检查网络连接。")

    create_auto_update_script()


if __name__ == "__main__":
    main()
