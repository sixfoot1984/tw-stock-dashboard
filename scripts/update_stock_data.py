from datetime import datetime, timedelta
import json
import os
import re
import time
from typing import Any, Dict, List, Optional
from FinMind.data import DataLoader
import requests
import twstock

TICKERS = ["2330", "2454", "0050", "0056", "00929", "00878"]
ETF_TICKERS = {"0050", "0056", "00929", "00878"}

STOCK_NAMES = {
    "2330": "台積電",
    "2454": "聯發科",
    "0050": "元大台灣50",
    "0056": "元大高股息",
    "00929": "復華台灣科技優息",
    "00878": "國泰永續高股息",
}

LOOKBACK_DAYS = int(os.getenv("LOOKBACK_DAYS", "14"))

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_JSON_PATH = os.path.join(BASE_DIR, "data.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}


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

    months_to_fetch = []
    cur = datetime(start_dt.year, start_dt.month, 1)
    end_m = datetime(now.year, now.month, 1)
    while cur <= end_m:
        months_to_fetch.append((cur.year, cur.month))
        cur = datetime(cur.year + 1, 1, 1) if cur.month == 12 else datetime(cur.year, cur.month + 1, 1)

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


def _normalize_margin_amount_to_100m(raw_val: float) -> float:
    """依數值尺度自動將融資金額（元或千元）換算為億元"""
    if raw_val <= 0:
        return 0.0
    # 若大於 1e9（例如 420,000,000,000 元 = 4200 億），單位為「元」 -> 除以 1e8
    if raw_val >= 1e9:
        return round(raw_val / 1e8, 2)
    # 若介於 1e6 ~ 1e9（例如 420,000,000 千元 = 4200 億），單位為「千元」 -> 除以 1e5
    if raw_val >= 1e6:
        return round(raw_val / 1e5, 2)
    return round(raw_val, 2)


def get_margin_range(dl: DataLoader, start_date: str, end_date: str) -> Dict[str, Dict[str, Optional[float]]]:
    """批次抓取集中市場融資融券餘額與單日增減（FinMind 為主，TWSE OpenAPI 為最新日備援）"""
    out: Dict[str, Dict[str, Optional[float]]] = {}

    # 1. FinMind 歷史區間（多抓 5 天以計算首日單日增減）
    query_start = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=5)).strftime("%Y-%m-%d")
    try:
        df = dl.taiwan_stock_margin_purchase_short_sale_total(
            start_date=query_start,
            end_date=end_date,
        )
        if df is not None and not df.empty:
            # 過濾出融資金額與融券張數列（或依欄位名稱取用）
            if "name" in df.columns:
                # 區分 MarginPurchaseMoney（融資金額）與 ShortSale（融券張數）
                money_df = df[df["name"].astype(str).str.contains("MarginPurchaseMoney", case=False, na=False)].copy()
                short_df = df[df["name"].astype(str).str.contains("ShortSale", case=False, na=False)].copy()

                money_map: Dict[str, float] = {}
                if not money_df.empty:
                    money_df = money_df.sort_values("date")
                    for _, r in money_df.iterrows():
                        ds = str(r.get("date", ""))
                        bal = float(r.get("TodayBalance", 0) or r.get("MarginPurchaseTodayBalance", 0) or 0)
                        money_map[ds] = _normalize_margin_amount_to_100m(bal)

                short_map: Dict[str, float] = {}
                if not short_df.empty:
                    short_df = short_df.sort_values("date")
                    for _, r in short_df.iterrows():
                        ds = str(r.get("date", ""))
                        bal = float(r.get("TodayBalance", 0) or r.get("ShortSaleTodayBalance", 0) or 0)
                        short_map[ds] = round(bal, 0)

                all_ds = sorted(set(money_map.keys()) | set(short_map.keys()))
                for idx, ds in enumerate(all_ds):
                    if ds < start_date:
                        continue
                    m_bal = money_map.get(ds)
                    s_bal = short_map.get(ds)
                    m_chg = None
                    s_chg = None
                    if idx > 0:
                        prev_ds = all_ds[idx - 1]
                        if m_bal is not None and prev_ds in money_map:
                            m_chg = round(m_bal - money_map[prev_ds], 2)
                        if s_bal is not None and prev_ds in short_map:
                            s_chg = round(s_bal - short_map[prev_ds], 0)
                    out[ds] = {
                        "margin_balance_100m": m_bal,
                        "margin_change_100m": m_chg,
                        "short_balance_lots": s_bal,
                        "short_change_lots": s_chg,
                    }
            else:
                df = df.sort_values("date").reset_index(drop=True)
                for idx, r in df.iterrows():
                    ds = str(r.get("date", ""))
                    if ds < start_date:
                        continue
                    m_bal = _normalize_margin_amount_to_100m(float(r.get("MarginPurchaseTodayBalance", 0) or 0))
                    s_bal = round(float(r.get("ShortSaleTodayBalance", 0) or 0), 0)
                    m_chg = None
                    s_chg = None
                    if idx > 0:
                        prev_m = _normalize_margin_amount_to_100m(
                            float(df.loc[idx - 1, "MarginPurchaseTodayBalance"] or 0)
                        )
                        prev_s = round(float(df.loc[idx - 1, "ShortSaleTodayBalance"] or 0), 0)
                        m_chg = round(m_bal - prev_m, 2)
                        s_chg = round(s_bal - prev_s, 0)
                    out[ds] = {
                        "margin_balance_100m": m_bal,
                        "margin_change_100m": m_chg,
                        "short_balance_lots": s_bal,
                        "short_change_lots": s_chg,
                    }
    except Exception as exc:
        print(f"[WARN] FinMind 融資融券區間查詢失敗：{exc}")

    # 2. TWSE OpenAPI 補充最新一日集中市場信用交易統計（MI_MARGN）
    try:
        resp = requests.get("https://openapi.twse.com.tw/v1/exchangeReport/MI_MARGN", headers=HEADERS, timeout=15)
        if resp.status_code == 200:
            rows = resp.json()
            if isinstance(rows, list):
                m_today_yi: Optional[float] = None
                m_prev_yi: Optional[float] = None
                s_today_lots: Optional[float] = None
                s_prev_lots: Optional[float] = None
                latest_roc_date: Optional[str] = None

                for item in rows:
                    item_name = str(item.get("項目", "") or item.get("Item", ""))
                    raw_dt = str(item.get("日期", "") or item.get("Date", "")).strip()
                    if len(raw_dt) == 7 and raw_dt.isdigit():
                        y = int(raw_dt[:3]) + 1911
                        latest_roc_date = f"{y}-{raw_dt[3:5]}-{raw_dt[5:7]}"

                    today_str = str(item.get("今日餘額", "") or item.get("TodayBalance", "")).replace(",", "").strip()
                    prev_str = str(item.get("前日餘額", "") or item.get("PreviousBalance", "")).replace(",", "").strip()
                    if not today_str:
                        continue

                    if "融資金額" in item_name:
                        # 證交所 MI_MARGN 融資金額單位為「千元」 -> 除以 1e5 轉為「億元」
                        m_today_yi = round(float(today_str) / 1e5, 2)
                        if prev_str:
                            m_prev_yi = round(float(prev_str) / 1e5, 2)
                    elif "融券" in item_name and "交易單位" in item_name:
                        s_today_lots = round(float(today_str), 0)
                        if prev_str:
                            s_prev_lots = round(float(prev_str), 0)

                if latest_roc_date and (m_today_yi is not None or s_today_lots is not None):
                    existing_day = out.get(latest_roc_date, {})
                    if not existing_day.get("margin_balance_100m"):
                        out[latest_roc_date] = {
                            "margin_balance_100m": m_today_yi,
                            "margin_change_100m": round(m_today_yi - m_prev_yi, 2)
                            if (m_today_yi is not None and m_prev_yi is not None)
                            else None,
                            "short_balance_lots": s_today_lots,
                            "short_change_lots": round(s_today_lots - s_prev_lots, 0)
                            if (s_today_lots is not None and s_prev_lots is not None)
                            else None,
                        }
                        print(f"[OK] 已從 TWSE OpenAPI 補充 {latest_roc_date} 融資融券餘額")
    except Exception as exc:
        print(f"[WARN] TWSE MI_MARGN 備援查詢失敗：{exc}")

    return out


def fetch_latest_etf_nav_from_mis_or_yahoo(etf_code: str) -> Optional[Dict[str, Any]]:
    """從 TWSE MIS ETF 即時/盤後淨值揭露頁抓取最新一日收盤淨值（適用於 0050、0056、00929、00878）"""
    # 來源 1：TWSE 基本市況報導網站 ETF 淨值揭露 API
    try:
        url = f"https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_{etf_code}.tw&json=1&delay=0"
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code == 200:
            data = resp.json()
            msg_arr = data.get("msgArray") or []
            if msg_arr:
                item = msg_arr[0]
                # 'd' 為交易日期 YYYYMMDD，'s' 或部分欄位若無淨值則繼續往投信端點抓
                raw_d = str(item.get("d", ""))
                if len(raw_d) == 8:
                    ds = f"{raw_d[:4]}-{raw_d[4:6]}-{raw_d[6:8]}"
                else:
                    ds = None
                # 檢查是否有揭露淨值欄位
                for key in ("nav", "s"):
                    val_str = str(item.get(key, "")).strip()
                    if val_str and re.match(r"^\d+(\.\d+)?$", val_str):
                        val = float(val_str)
                        if 5.0 <= val <= 500.0 and ds:
                            return {"date": ds, "nav": round(val, 2)}
    except Exception:
        pass

    # 來源 2：基本市況報導 ETF 淨值專區（getETFInfo）
    try:
        etf_url = f"https://mis.twse.com.tw/stock/api/getETFInfo.jsp?ex_ch=tse_{etf_code}.tw"
        resp = requests.get(etf_url, headers=HEADERS, timeout=12)
        if resp.status_code == 200:
            data = resp.json()
            msg_arr = data.get("msgArray") or []
            if msg_arr:
                item = msg_arr[0]
                raw_d = str(item.get("d", "") or item.get("date", "")).replace("/", "-")
                if len(raw_d) == 8 and raw_d.isdigit():
                    raw_d = f"{raw_d[:4]}-{raw_d[4:6]}-{raw_d[6:8]}"
                # 'f' 或 'nav' 欄位在 TWSE ETF 揭露中常代表最新淨值
                for k in ("nav", "f", "e"):
                    v_str = str(item.get(k, "")).replace(",", "").strip()
                    if v_str and re.match(r"^\d+(\.\d+)?$", v_str):
                        val = float(v_str)
                        if 5.0 <= val <= 500.0 and raw_d:
                            return {"date": raw_d, "nav": round(val, 2)}
    except Exception as exc:
        print(f"[WARN] TWSE ETF 淨值查詢失敗 ({etf_code})：{exc}")

    return None


def get_etf_nav_history(
    dl: DataLoader, etf_code: str, start_date: str, end_date: str
) -> Dict[str, float]:
    """取得單檔 ETF 在指定區間的每日收盤淨值 {date: nav}"""
    nav_by_date: Dict[str, float] = {}

    # 1. 嘗試從 FinMind 取得 ETF 淨值（taiwan_stock_etf_nav，視方案與資料源支援）
    try:
        if hasattr(dl, "taiwan_stock_etf_nav"):
            df = dl.taiwan_stock_etf_nav(
                stock_id=etf_code,
                start_date=start_date,
                end_date=end_date,
            )
            if df is not None and not df.empty:
                for _, row in df.iterrows():
                    ds = str(row.get("date", ""))
                    raw_nav = row.get("nav") or row.get("NetAssetValue") or row.get("close")
                    if ds and raw_nav is not None:
                        nav_by_date[ds] = round(float(raw_nav), 2)
    except Exception as exc:
        print(f"[WARN] FinMind ETF 淨值查詢失敗 ({etf_code})：{exc}")

    # 2. 補充 TWSE ETF 淨值專區最新一日淨值
    latest_etf = fetch_latest_etf_nav_from_mis_or_yahoo(etf_code)
    if latest_etf and latest_etf.get("date") and latest_etf.get("nav") is not None:
        nav_by_date[latest_etf["date"]] = latest_etf["nav"]

    return nav_by_date


def main() -> None:
    dl = DataLoader()
    token = os.getenv("FINMIND_TOKEN", "").strip()
    if token:
        dl.login_by_token(api_token=token)

    now = datetime.now()
    start_date = (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    end_date = now.strftime("%Y-%m-%d")
    print(f"[INFO] 抓取區間：{start_date} ~ {end_date}（近 {LOOKBACK_DAYS} 天）")

    # 1. 取得這段期間實際開盤交易日
    base_history = get_trading_dates_history("2330", LOOKBACK_DAYS)
    trade_dates = sorted(base_history.keys())
    if not trade_dates:
        print("[WARN] 查無任何交易日資料")
        return

    # 2. 抓取 6 檔標的價格、量能、三大法人與 ETF 淨值
    all_price_hist: Dict[str, Dict[str, Dict[str, Any]]] = {"2330": base_history}
    all_inst_hist: Dict[str, Dict[str, Dict[str, float]]] = {}
    all_nav_hist: Dict[str, Dict[str, float]] = {}

    for ticker in TICKERS:
        if ticker != "2330":
            all_price_hist[ticker] = get_trading_dates_history(ticker, LOOKBACK_DAYS)
            time.sleep(0.4)
        all_inst_hist[ticker] = get_institutional_range(dl, ticker, start_date, end_date)
        time.sleep(0.4)
        if ticker in ETF_TICKERS:
            all_nav_hist[ticker] = get_etf_nav_history(dl, ticker, start_date, end_date)
            time.sleep(0.3)

    # 3. 抓取大盤指數、三大法人總額與融資融券餘額
    taiex_hist = get_taiex_range(dl, start)
