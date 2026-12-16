from datetime import datetime, timedelta
import json
import os
import time
from typing import Any, Dict, List, Optional
from FinMind.data import DataLoader
import pandas as pd
import requests
import twstock

# 追蹤標的清單（與互動儀表板一致）
TICKERS = ["2330", "2454", "0050", "0056", "00929", "00878"]

STOCK_NAMES = {
    "2330": "台積電",
    "2454": "聯發科",
    "0050": "元大台灣50",
    "0056": "元大高股息",
    "00929": "復華台灣科技優息",
    "00878": "國泰永續高股息",
}

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_JSON_PATH = os.path.join(BASE_DIR, "data.json")


def load_existing_data(path: str) -> List[Dict[str, Any]]:
    """讀取既有 data.json；若不存在則回傳空清單"""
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
    """依交易日期排序後寫入 data.json"""
    sorted_records = sorted(records, key=lambda x: x.get("date", ""))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sorted_records, f, ensure_ascii=False, indent=2)
    print(f"[OK] 已更新 {path}（共 {len(sorted_records)} 筆交易日資料）")


def get_latest_ticker_price(stock_id: str) -> Dict[str, Any]:
    """使用 twstock 取得最近交易日收盤價與成交張數"""
    stock = twstock.Stock(stock_id)
    now = datetime.now()
    prev = now - timedelta(days=12)
    stock.fetch_from(prev.year, prev.month)

    if not stock.data:
        raise RuntimeError(f"twstock 查無 {stock_id} 資料")

    today_str = now.strftime("%Y-%m-%d")
    valid = [
        d for d in stock.data
        if d.date.strftime("%Y-%m-%d") <= today_str and d.close is not None
    ]
    latest = valid[-1] if valid else stock.data[-1]

    trade_date = latest.date.strftime("%Y-%m-%d")
    close_price = round(float(latest.close), 2)
    volume_shares = int(latest.capacity or 0)
    volume_lots = round(volume_shares / 1000, 2)

    return {
        "date": trade_date,
        "close": close_price,
        "volume_lots": volume_lots,
        "volume_shares": volume_shares,
    }


def get_institutional_by_ticker(
    dl: DataLoader, stock_id: str, trade_date: str
) -> Dict[str, float]:
    """使用 FinMind 取得指定標的與日期的三大法人買賣超（單位：張）"""
    foreign_lots = 0.0
    trust_lots = 0.0
    dealer_lots = 0.0

    try:
        df = dl.taiwan_stock_institutional_investors_buy_sell(
            stock_id=stock_id,
            start_date=trade_date,
            end_date=trade_date,
        )
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                role = str(row.get("name", ""))
                net_shares = float(row.get("buy", 0) or 0) - float(row.get("sell", 0) or 0)
                net_lots = net_shares / 1000.0

                if "Foreign" in role or "外資" in role:
                    foreign_lots += net_lots
                elif "Investment_Trust" in role or "投信" in role:
                    trust_lots += net_lots
                elif "Dealer" in role or "自營" in role:
                    dealer_lots += net_lots
    except Exception as exc:
        print(f"[WARN] FinMind 三大法人查詢失敗 ({stock_id}, {trade_date})：{exc}")

    foreign_r = round(foreign_lots, 2)
    trust_r = round(trust_lots, 2)
    dealer_r = round(dealer_lots, 2)
    return {
        "foreign_lots": foreign_r,
        "trust_lots": trust_r,
        "dealer_lots": dealer_r,
        "total_lots": round(foreign_r + trust_r + dealer_r, 2),
    }


def get_market_index_and_turnover(dl: DataLoader, trade_date: str) -> Dict[str, Optional[float]]:
    """取得加權指數（TAIEX）收盤點位、漲跌與成交金額（億元）"""
    close_val: Optional[float] = None
    change_val: Optional[float] = None
    turnover_yi: Optional[float] = None

    # 1. 嘗試從 FinMind 取得大盤日線資料
    try:
        start_dt = (datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
        df = dl.taiwan_stock_daily(stock_id="TAIEX", start_date=start_dt, end_date=trade_date)
        if df is not None and not df.empty:
            df = df.sort_values("date")
            latest_row = df.iloc[-1]
            if str(latest_row.get("date")) == trade_date:
                close_val = round(float(latest_row.get("close", 0)), 2)
                if len(df) >= 2:
                    prev_close = float(df.iloc[-2].get("close", close_val))
                    change_val = round(close_val - prev_close, 2)
                if "Trading_money" in latest_row and latest_row["Trading_money"]:
                    turnover_yi = round(float(latest_row["Trading_money"]) / 1e8, 2)
    except Exception as exc:
        print(f"[WARN] FinMind TAIEX 查詢失敗：{exc}")

    # 2. 補充 TWSE OpenAPI 大盤成交資訊（MI_INDEX）
    if turnover_yi is None or close_val is None:
        try:
            resp = requests.get(
                "https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX",
                timeout=15,
            )
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, list):
                    for item in payload:
                        idx_name = str(item.get("指數", "") or item.get("Index", ""))
                        if "發行量加權股價指數" in idx_name or "TAIEX" in idx_name.upper():
                            raw_close = str(item.get("收盤指數", "") or item.get("ClosingIndex", "")).replace(",", "")
                            raw_chg = str(item.get("漲跌", "") or item.get("Change", "")).replace(",", "")
                            if raw_close and close_val is None:
                                close_val = round(float(raw_close), 2)
                            if raw_chg and change_val is None:
                                try:
                                    change_val = round(float(raw_chg), 2)
                                except ValueError:
                                    pass
        except Exception as exc:
            print(f"[WARN] TWSE MI_INDEX 補充失敗：{exc}")

    return {
        "index_close": close_val,
        "index_change": change_val,
        "turnover_100m": turnover_yi,
    }


def get_market_institutional_summary(dl: DataLoader, trade_date: str) -> Dict[str, Optional[float]]:
    """取得集中市場三大法人買賣超金額（單位：億元）"""
    foreign_yi: Optional[float] = None
    trust_yi: Optional[float] = None
    dealer_yi: Optional[float] = None

    try:
        df = dl.taiwan_stock_institutional_investors_total_buy_sell(
            start_date=trade_date,
            end_date=trade_date,
        )
        if df is not None and not df.empty:
            f_sum = 0.0
            t_sum = 0.0
            d_sum = 0.0
            for _, row in df.iterrows():
                role = str(row.get("name", ""))
                buy_amt = float(row.get("buy", 0) or 0)
                sell_amt = float(row.get("sell", 0) or 0)
                net_yi = (buy_amt - sell_amt) / 1e8

                if "Foreign" in role or "外資" in role:
                    f_sum += net_yi
                elif "Investment_Trust" in role or "投信" in role:
                    t_sum += net_yi
                elif "Dealer" in role or "自營" in role:
                    d_sum += net_yi

            foreign_yi = round(f_sum, 2)
            trust_yi = round(t_sum, 2)
            dealer_yi = round(d_sum, 2)
    except Exception as exc:
        print(f"[WARN] FinMind 大盤三大法人總額查詢失敗：{exc}")

    total_yi = (
        round((foreign_yi or 0.0) + (trust_yi or 0.0) + (dealer_yi or 0.0), 2)
        if any(v is not None for v in (foreign_yi, trust_yi, dealer_yi))
        else None
    )

    return {
        "foreign_100m": foreign_yi,
        "trust_100m": trust_yi,
        "dealer_100m": dealer_yi,
        "total_100m": total_yi,
    }


def get_margin_trading_summary(dl: DataLoader, trade_date: str) -> Dict[str, Optional[float]]:
    """取得集中市場融資融券餘額與單日增減（融資單位：億元，融券單位：張）"""
    margin_balance_yi: Optional[float] = None
    margin_change_yi: Optional[float] = None
    short_balance_lots: Optional[float] = None
    short_change_lots: Optional[float] = None

    try:
        start_dt = (datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
        df = dl.taiwan_stock_margin_purchase_short_sale_total(
            start_date=start_dt,
            end_date=trade_date,
        )
        if df is not None and not df.empty:
            df = df.sort_values("date")
            latest = df.iloc[-1]
            if str(latest.get("date")) == trade_date:
                # FinMind 融資金額單位多為千元或元，依實際欄位數值規模換算成億元
                raw_margin_today = float(latest.get("MarginPurchaseTodayBalance", 0) or 0)
                raw_short_today = float(latest.get("ShortSaleTodayBalance", 0) or 0)

                # 若數值大於 1e6 視為元，轉為億元（/ 1e8）；若在數萬～數十萬間則視為千元或億元，視實際回傳調整
                margin_balance_yi = round(raw_margin_today / 1e8 if raw_margin_today > 1e7 else raw_margin_today / 1e5, 2)
                short_balance_lots = round(raw_short_today, 0)

                if len(df) >= 2:
                    prev = df.iloc[-2]
                    raw_margin_prev = float(prev.get("MarginPurchaseTodayBalance", raw_margin_today) or 0)
                    raw_short_prev = float(prev.get("ShortSaleTodayBalance", raw_short_today) or 0)
                    prev_margin_yi = raw_margin_prev / 1e8 if raw_margin_prev > 1e7 else raw_margin_prev / 1e5
                    margin_change_yi = round(margin_balance_yi - prev_margin_yi, 2)
                    short_change_lots = round(short_balance_lots - raw_short_prev, 0)
    except Exception as exc:
        print(f"[WARN] FinMind 融資融券查詢失敗：{exc}")

    return {
        "margin_balance_100m": margin_balance_yi,
        "margin_change_100m": margin_change_yi,
        "short_balance_lots": short_balance_lots,
        "short_change_lots": short_change_lots,
    }


def main() -> None:
    dl = DataLoader()
    token = os.getenv("FINMIND_TOKEN", "").strip()
    if token:
        dl.login_by_token(api_token=token)
        print("[INFO] 已使用 FINMIND_TOKEN 登入")
    else:
        print("[INFO] 未設定 FINMIND_TOKEN，使用免登入額度")

    # 先以 2330 取得最近一個交易日日期
    base_price = get_latest_ticker_price("2330")
    trade_date = base_price["date"]
    print(f"[INFO] 偵測到最新交易日：{trade_date}")

    existing_records = load_existing_data(DATA_JSON_PATH)
    existing_dates = {r.get("date") for r in existing_records}

    if trade_date in existing_dates:
        print(f"[INFO] {trade_date} 已存在於 data.json，略過重複新增。")
        return

    # 抓取大盤指數、三大法人與融資融券
    market_info = get_market_index_and_turnover(dl, trade_date)
    inst_total_info = get_market_institutional_summary(dl, trade_date)
    margin_info = get_margin_trading_summary(dl, trade_date)

    # 抓取 6 檔追蹤標的收盤價、成交量與三大法人
    tickers_data: Dict[str, Any] = {}
    for ticker in TICKERS:
        try:
            p = get_latest_ticker_price(ticker) if ticker != "2330" else base_price
            inst = get_institutional_by_ticker(dl, ticker, trade_date)
            tickers_data[ticker] = {
                "code": ticker,
                "name": STOCK_NAMES.get(ticker, ticker),
                "close": p["close"],
                "volume_lots": p["volume_lots"],
                "institutional_lots": inst,
            }
            print(
                f"[OK] {ticker} {STOCK_NAMES.get(ticker, '')} | "
                f"收盤 {p['close']} | 量 {p['volume_lots']} 張 | "
                f"法人合計 {inst['total_lots']} 張"
            )
            time.sleep(0.8)
        except Exception as exc:
            print(f"[ERR] {ticker} 資料抓取失敗：{exc}")

    new_record = {
        "date": trade_date,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "market": {
            **market_info,
            "institutional_100m": inst_total_info,
            "margin": margin_info,
        },
        "tickers": tickers_data,
    }

    existing_records.append(new_record)
    save_data(DATA_JSON_PATH, existing_records)


if __name__ == "__main__":
    main()
