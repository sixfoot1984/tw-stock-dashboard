from datetime import datetime, timedelta
import json
import os
import time
from typing import Any, Dict, List, Optional
from FinMind.data import DataLoader
import requests
import twstock

TICKERS = ["2330", "2454", "0050", "0056", "00929", "00878"]
STOCK_NAMES = {
    "2330": "台積電",
    "2454": "聯發科",
    "0050": "元大台灣50",
    "0056": "元大高股息",
    "00929": "復華台灣科技優息",
    "00878": "國泰永續高股息",
}

# 回溯日曆天數（2 星期 = 14 天，可依需要調整）
LOOKBACK_DAYS = int(os.getenv("LOOKBACK_DAYS", "14"))

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_JSON_PATH = os.path.join(BASE_DIR, "data.json")


def load_existing_data(path: str) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = json.load(f)
            if isinstance(content, list):
                return content
            if isinstance(content, dict) and isinstance(content.get("records"), list):
                return content["records"]
    except Exception as exc:
        print(f"[WARN] 讀取既有 {path} 失敗，將建立新清單：{exc}")
    return []


def save_data(path: str, records: List[Dict[str, Any]]) -> None:
    # 依 date 去重（保留最新抓取結果）並由舊到新排序
    by_date: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        d = rec.get("date")
        if d:
            by_date[d] = rec
    sorted_records = [by_date[d] for d in sorted(by_date.keys())]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sorted_records, f, ensure_ascii=False, indent=2)
    print(f"[OK] 已更新 {path}（共 {len(sorted_records)} 個交易日）")


def get_trading_dates_history(stock_id: str, lookback_days: int) -> Dict[str, Dict[str, Any]]:
    """使用 twstock 取得近 lookback_days 天內所有交易日的 {日期: {close, volume_lots}}"""
    stock = twstock.Stock(stock_id)
    now = datetime.now()
    start_dt = now - timedelta(days=lookback_days + 5)

    # 跨越月份時逐月抓取
    months_to_fetch = []
    cur = datetime(start_dt.year, start_dt.month, 1)
    end_m = datetime(now.year, now.month, 1)
    while cur <= end_m:
        months_to_fetch.append((cur.year, cur.month))
        if cur.month == 12:
            cur = datetime(cur.year + 1, 1, 1)
        else:
            cur = datetime(cur.year, cur.month + 1, 1)

    for y, m in months_to_fetch:
        stock.fetch_from(y, m)
        time.sleep(0.3)

    cutoff_str = (now - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    today_str = now.strftime("%Y-%m-%d")

    result: Dict[str, Dict[str, Any]] = {}
    for d in stock.data or []:
        if d.close is None:
            continue
        ds = d.date.strftime("%Y-%m-%d")
        if cutoff_str <= ds <= today_str:
            vol_shares = int(d.capacity or 0)
            result[ds] = {
                "close": round(float(d.close), 2),
                "volume_lots": round(vol_shares / 1000, 2),
            }
    return result


def get_institutional_range(
    dl: DataLoader, stock_id: str, start_date: str, end_date: str
) -> Dict[str, Dict[str, float]]:
    """批次抓取某檔標的在 start_date ~ end_date 的三大法人買賣超（單位：張）"""
    by_day: Dict[str, Dict[str, float]] = {}
    try:
        df = dl.taiwan_stock_institutional_investors_buy_sell(
            stock_id=stock_id,
            start_date=start_date,
            end_date=end_date,
        )
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                ds = str(row.get("date", ""))
                if not ds:
                    continue
                if ds not in by_day:
                    by_day[ds] = {"foreign_lots": 0.0, "trust_lots": 0.0, "dealer_lots": 0.0}
                role = str(row.get("name", ""))
                net_lots = (float(row.get("buy", 0) or 0) - float(row.get("sell", 0) or 0)) / 1000.0
                if "Foreign" in role or "外資" in role:
                    by_day[ds]["foreign_lots"] += net_lots
                elif "Investment_Trust" in role or "投信" in role:
                    by_day[ds]["trust_lots"] += net_lots
                elif "Dealer" in role or "自營" in role:
                    by_day[ds]["dealer_lots"] += net_lots

            for ds, v in by_day.items():
                f_r = round(v["foreign_lots"], 2)
                t_r = round(v["trust_lots"], 2)
                d_r = round(v["dealer_lots"], 2)
                by_day[ds] = {
                    "foreign_lots": f_r,
                    "trust_lots": t_r,
                    "dealer_lots": d_r,
                    "total_lots": round(f_r + t_r + d_r, 2),
                }
    except Exception as exc:
        print(f"[WARN] FinMind 法人區間查詢失敗 ({stock_id})：{exc}")
    return by_day


def get_taiex_range(dl: DataLoader, start_date: str, end_date: str) -> Dict[str, Dict[str, Optional[float]]]:
    """批次抓取加權指數近兩週收盤、漲跌與成交金額（億元）"""
    out: Dict[str, Dict[str, Optional[float]]] = {}
    try:
        df = dl.taiwan_stock_daily(stock_id="TAIEX", start_date=start_date, end_date=end_date)
        if df is not None and not df.empty:
            df = df.sort_values("date").reset_index(drop=True)
            for i, row in df.iterrows():
                ds = str(row.get("date", ""))
                close_val = round(float(row.get("close", 0)), 2)
                chg_val: Optional[float] = None
                if i > 0:
                    prev_close = float(df.loc[i - 1, "close"])
                    chg_val = round(close_val - prev_close, 2)
                turnover_yi: Optional[float] = None
                if "Trading_money" in row and row["Trading_money"]:
                    turnover_yi = round(float(row["Trading_money"]) / 1e8, 2)
                out[ds] = {
                    "index_close": close_val,
                    "index_change": chg_val,
                    "turnover_100m": turnover_yi,
                }
    except Exception as exc:
        print(f"[WARN] FinMind TAIEX 區間查詢失敗：{exc}")
    return out


def get_market_inst_range(dl: DataLoader, start_date: str, end_date: str) -> Dict[str, Dict[str, Optional[float]]]:
    """批次抓取集中市場三大法人買賣超（億元）"""
    grouped: Dict[str, Dict[str, float]] = {}
    try:
        df = dl.taiwan_stock_institutional_investors_total_buy_sell(
            start_date=start_date,
            end_date=end_date,
        )
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                ds = str(row.get("date", ""))
                if not ds:
                    continue
                if ds not in grouped:
                    grouped[ds] = {"f": 0.0, "t": 0.0, "d": 0.0}
                role = str(row.get("name", ""))
                net_yi = (float(row.get("buy", 0) or 0) - float(row.get("sell", 0) or 0)) / 1e8
                if "Foreign" in role or "外資" in role:
                    grouped[ds]["f"] += net_yi
                elif "Investment_Trust" in role or "投信" in role:
                    grouped[ds]["t"] += net_yi
                elif "Dealer" in role or "自營" in role:
                    grouped[ds]["d"] += net_yi
    except Exception as exc:
        print(f"[WARN] FinMind 大盤法人區間查詢失敗：{exc}")

    out: Dict[str, Dict[str, Optional[float]]] = {}
    for ds, v in grouped.items():
        f_r = round(v["f"], 2)
        t_r = round(v["t"], 2)
        d_r = round(v["d"], 2)
        out[ds] = {
            "foreign_100m": f_r,
            "trust_100m": t_r,
            "dealer_100m": d_r,
            "total_100m": round(f_r + t_r + d_r, 2),
        }
    return out


def main() -> None:
    dl = DataLoader()
    token = os.getenv("FINMIND_TOKEN", "").strip()
    if token:
        dl.login_by_token(api_token=token)

    now = datetime.now()
    start_date = (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    end_date = now.strftime("%Y-%m-%d")
    print(f"[INFO] 抓取區間：{start_date} ~ {end_date}（近 {LOOKBACK_DAYS} 天）")

    # 以 2330 取得這段期間實際有開盤的交易日清單
    base_history = get_trading_dates_history("2330", LOOKBACK_DAYS)
    trade_dates = sorted(base_history.keys())
    if not trade_dates:
        print("[WARN] 查無任何交易日資料")
        return

    all_price_hist: Dict[str, Dict[str, Dict[str, Any]]] = {"2330": base_history}
    all_inst_hist: Dict[str, Dict[str, Dict[str, float]]] = {}

    for ticker in TICKERS:
        if ticker != "2330":
            all_price_hist[ticker] = get_trading_dates_history(ticker, LOOKBACK_DAYS)
            time.sleep(0.4)
        all_inst_hist[ticker] = get_institutional_range(dl, ticker, start_date, end_date)
        time.sleep(0.5)

    taiex_hist = get_taiex_range(dl, start_date, end_date)
    market_inst_hist = get_market_inst_range(dl, start_date, end_date)

    existing_records = load_existing_data(DATA_JSON_PATH)
    existing_by_date = {r.get("date"): r for r in existing_records if r.get("date")}
    updated_at_str = now.strftime("%Y-%m-%d %H:%M:%S")

    for ds in trade_dates:
        prev_rec = existing_by_date.get(ds, {})
        prev_market = prev_rec.get("market", {}) if isinstance(prev_rec, dict) else {}
        prev_tickers = prev_rec.get("tickers", {}) if isinstance(prev_rec, dict) else {}

        m_info = taiex_hist.get(ds, {})
        i_info = market_inst_hist.get(ds, {})

        tickers_payload: Dict[str, Any] = {}
        for code in TICKERS:
            p_item = all_price_hist.get(code, {}).get(ds)
            if not p_item:
                continue
            old_t = prev_tickers.get(code, {})
            inst_item = all_inst_hist.get(code, {}).get(ds) or old_t.get("institutional_lots") or {
                "foreign_lots": 0,
                "trust_lots": 0,
                "dealer_lots": 0,
                "total_lots": 0,
            }
            tickers_payload[code] = {
                "code": code,
                "name": STOCK_NAMES.get(code, code),
                "close": p_item["close"],
                "volume_lots": p_item["volume_lots"],
                "nav": old_t.get("nav"),
                "ex_div_info": old_t.get("ex_div_info", "請留意官方公告"),
                "institutional_lots": inst_item,
            }

        existing_by_date[ds] = {
            "date": ds,
            "updated_at": updated_at_str,
            "market": {
                "index_close": m_info.get("index_close", prev_market.get("index_close")),
                "index_change": m_info.get("index_change", prev_market.get("index_change")),
                "turnover_100m": m_info.get("turnover_100m", prev_market.get("turnover_100m")),
                "institutional_100m": i_info if i_info else prev_market.get("institutional_100m", {}),
                "margin": prev_market.get("margin", {}),
            },
            "tickers": tickers_payload,
        }
        print(f"[OK] 已整合交易日 {ds}（{len(tickers_payload)} 檔標的）")

    save_data(DATA_JSON_PATH, list(existing_by_date.values()))


if __name__ == "__main__":
    main()
