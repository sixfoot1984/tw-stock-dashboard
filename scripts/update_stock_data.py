import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd

# 若你的專案已有 FinMind / twstock 封裝函式，可在此引入
from FinMind.data import DataLoader

TZ_TW = timezone(timedelta(hours=8))
TARGET_TICKERS = ["2330", "2454", "0050", "0056", "00929", "00878"]
ETF_TICKERS = {"0050", "0056", "00929", "00878"}

LOOKBACK_CALENDAR_DAYS = 21  # 往前抓 21 個日曆天，確保涵蓋至少 10 個交易日
KEEP_TRADING_DAYS = 10       # 儀表板與 data.json 保留最近兩週（10 個交易日）

DATA_JSON_PATH = Path("data.json")


def get_date_range(lookback_days: int = LOOKBACK_CALENDAR_DAYS) -> tuple[str, str]:
    now_tw = datetime.now(TZ_TW)
    end_date = now_tw.strftime("%Y-%m-%d")
    start_date = (now_tw - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    return start_date, end_date


def load_existing_data(path: Path) -> dict:
    if not path.exists():
        return {"updated_at": "", "dates": [], "market": {}, "stocks": {}}
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("dates", [])
            data.setdefault("market", {})
            data.setdefault("stocks", {})
            return data
    except Exception as exc:
        print(f"[WARN] 讀取既有 {path} 失敗，改以空白結構重建：{exc}")
        return {"updated_at": "", "dates": [], "market": {}, "stocks": {}}


def get_taiex_range(dl: DataLoader, start_date: str, end_date: str) -> pd.DataFrame:
    """抓取加權指數（TAIEX）區間日線"""
    df = dl.taiwan_stock_daily(
        stock_id="TAIEX",
        start_date=start_date,
        end_date=end_date,
    )
    return df if df is not None else pd.DataFrame()


def get_institutional_range(dl: DataLoader, stock_id: str, start_date: str, end_date: str) -> pd.DataFrame:
    """抓取三大法人買賣超區間資料"""
    df = dl.taiwan_stock_institutional_investors(
        stock_id=stock_id,
        start_date=start_date,
        end_date=end_date,
    )
    return df if df is not None else pd.DataFrame()


def get_margin_range(dl: DataLoader, stock_id: str, start_date: str, end_date: str) -> pd.DataFrame:
    """抓取融資融券區間資料"""
    df = dl.taiwan_stock_margin_purchase_short_sale(
        stock_id=stock_id,
        start_date=start_date,
        end_date=end_date,
    )
    return df if df is not None else pd.DataFrame()


def get_etf_nav_range(dl: DataLoader, stock_id: str, start_date: str, end_date: str) -> pd.DataFrame:
    """抓取 ETF 收盤淨值區間資料（依 FinMind 支援之 dataset 調整）"""
    try:
        df = dl.get_data(
            dataset="TaiwanStockETFNetValue",
            data_id=stock_id,
            start_date=start_date,
            end_date=end_date,
        )
        return df if df is not None else pd.DataFrame()
    except Exception as exc:
        print(f"[WARN] 無法取得 {stock_id} 淨值資料：{exc}")
        return pd.DataFrame()


def calc_institutional_net_lots(df_inst: pd.DataFrame, date_str: str) -> float:
    """彙總單日三大法人買賣超並轉為「張」（1 張 = 1000 股）"""
    if df_inst.empty or "date" not in df_inst.columns:
        return 0.0
    sub = df_inst[df_inst["date"] == date_str]
    if sub.empty:
        return 0.0
    buy_col = "buy" if "buy" in sub.columns else "Foreign_Investor_buy"
    sell_col = "sell" if "sell" in sub.columns else "Foreign_Investor_sell"
    if buy_col in sub.columns and sell_col in sub.columns:
        net_shares = pd.to_numeric(sub[buy_col], errors="coerce").fillna(0).sum() - pd.to_numeric(
            sub[sell_col], errors="coerce"
        ).fillna(0).sum()
        return round(float(net_shares) / 1000.0, 2)
    if "net_buy_sell" in sub.columns:
        return round(float(pd.to_numeric(sub["net_buy_sell"], errors="coerce").fillna(0).sum()) / 1000.0, 2)
    return 0.0


def build_two_week_payload(dl: DataLoader) -> dict:
    start_date, end_date = get_date_range(LOOKBACK_CALENDAR_DAYS)
    existing = load_existing_data(DATA_JSON_PATH)

    print(f"[INFO] 查詢區間：{start_date} ~ {end_date}，目標保留最近 {KEEP_TRADING_DAYS} 個交易日")

    # 1. 取得大盤交易日清單（以 TAIEX 有成交／收盤的日期為基準）
    taiex_df = get_taiex_range(dl, start_date, end_date)
    fetched_dates = []
    if not taiex_df.empty and "date" in taiex_df.columns:
        fetched_dates = sorted(taiex_df["date"].dropna().unique().tolist())

    # 2. 合併既有日期與新抓到日期，排序去重後取最近 KEEP_TRADING_DAYS 個交易日
    merged_dates = sorted(set(existing.get("dates", [])) | set(fetched_dates))
    kept_dates = merged_dates[-KEEP_TRADING_DAYS:]

    if not kept_dates:
        raise RuntimeError("查無任何可用交易日資料，請檢查 API 狀態或日期區間。")

    market_map = dict(existing.get("market", {}))
    stocks_map = {t: dict(existing.get("stocks", {}).get(t, {})) for t in TARGET_TICKERS}

    # 3. 整理大盤每日資料
    taiex_by_date = {}
    if not taiex_df.empty:
        for _, row in taiex_df.iterrows():
            d = str(row.get("date", ""))
            if d:
                taiex_by_date[d] = row

    for d in kept_dates:
        row = taiex_by_date.get(d)
        prev_market = market_map.get(d, {})
        if row is not None:
            close_val = float(row.get("close", row.get("收盤指數", prev_market.get("close", 0.0))) or 0.0)
            change_val = float(row.get("spread", row.get("漲跌點數", prev_market.get("change", 0.0))) or 0.0)
            vol_val = float(row.get("Trading_Volume", row.get("成交金額", prev_market.get("volume", 0.0))) or 0.0)
            market_map[d] = {
                "close": round(close_val, 2),
                "change": round(change_val, 2),
                "volume": vol_val,
                "inst_net": prev_market.get("inst_net", 0.0),
                "margin_balance": prev_market.get("margin_balance", 0.0),
                "short_balance": prev_market.get("short_balance", 0.0),
            }
        elif d not in market_map:
            market_map[d] = {
                "close": 0.0,
                "change": 0.0,
                "volume": 0.0,
                "inst_net": 0.0,
                "margin_balance": 0.0,
                "short_balance": 0.0,
            }

    # 4. 逐檔抓取個股／ETF 區間資料並寫入 kept_dates
    for ticker in TARGET_TICKERS:
        price_df = dl.taiwan_stock_daily(
            stock_id=ticker,
            start_date=start_date,
            end_date=end_date,
        )
        inst_df = get_institutional_range(dl, ticker, start_date, end_date)
        margin_df = get_margin_range(dl, ticker, start_date, end_date)
        nav_df = get_etf_nav_range(dl, ticker, start_date, end_date) if ticker in ETF_TICKERS else pd.DataFrame()

        price_by_date = {}
        if price_df is not None and not price_df.empty and "date" in price_df.columns:
            for _, r in price_df.iterrows():
                price_by_date[str(r["date"])] = r

        nav_by_date = {}
        if not nav_df.empty and "date" in nav_df.columns:
            for _, r in nav_df.iterrows():
                val = r.get("net_value", r.get("nav", None))
                if val is not None:
                    nav_by_date[str(r["date"])] = float(val)

        margin_by_date = {}
        if not margin_df.empty and "date" in margin_df.columns:
            for _, r in margin_df.iterrows():
                margin_by_date[str(r["date"])] = r

        for d in kept_dates:
            prev_item = stocks_map[ticker].get(d, {})
            r = price_by_date.get(d)

            close_price = float(r["close"]) if r is not None and "close" in r else float(prev_item.get("close", 0.0))
            change_price = float(r["spread"]) if r is not None and "spread" in r else float(prev_item.get("change", 0.0))
            volume_lots = (
                round(float(r["Trading_Volume"]) / 1000.0, 2)
                if r is not None and "Trading_Volume" in r
                else float(prev_item.get("volume_lots", 0.0))
            )
            inst_lots = calc_institutional_net_lots(inst_df, d) if not inst_df.empty else float(prev_item.get("inst_lots", 0.0))

            m_row = margin_by_date.get(d)
            margin_bal = (
                float(m_row.get("MarginPurchaseTodayBalance", m_row.get("margin_balance", prev_item.get("margin_balance", 0.0))) or 0.0)
                if m_row is not None
                else float(prev_item.get("margin_balance", 0.0))
            )
            short_bal = (
                float(m_row.get("ShortSaleTodayBalance", m_row.get("short_balance", prev_item.get("short_balance", 0.0))) or 0.0)
                if m_row is not None
                else float(prev_item.get("short_balance", 0.0))
            )

            entry = {
                "close": round(close_price, 2),
                "change": round(change_price, 2),
                "volume_lots": volume_lots,
                "inst_lots": inst_lots,
                "margin_balance": margin_bal,
                "short_balance": short_bal,
            }

            if ticker in ETF_TICKERS:
                nav_val = nav_by_date.get(d, prev_item.get("nav"))
                if nav_val is not None and float(nav_val) > 0 and close_price > 0:
                    nav_float = round(float(nav_val), 2)
                    premium_pct = round(((close_price - nav_float) / nav_float) * 100.0, 2)
                else:
                    nav_float = prev_item.get("nav")
                    premium_pct = prev_item.get("premium_rate")
                entry["nav"] = nav_float
                entry["premium_rate"] = premium_pct

            stocks_map[ticker][d] = entry

    # 5. 只保留 kept_dates 內的日期鍵，避免歷史過期日期累積膨脹
    kept_set = set(kept_dates)
    clean_market = {d: market_map[d] for d in kept_dates if d in market_map}
    clean_stocks = {
        ticker: {d: stocks_map[ticker][d] for d in kept_dates if d in stocks_map[ticker]}
        for ticker in TARGET_TICKERS
    }

    return {
        "updated_at": datetime.now(TZ_TW).strftime("%Y-%m-%d %H:%M:%S"),
        "dates": kept_dates,
        "market": clean_market,
        "stocks": clean_stocks,
    }


def save_json(payload: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)
    print(f"[INFO] 已更新 {path}，共 {len(payload['dates'])} 個交易日：{payload['dates']}")


def main() -> None:
    dl = DataLoader()
    token = os.getenv("FINMIND_TOKEN", "").strip()
    if token:
        dl.login_by_token(api_token=token)

    payload = build_two_week_payload(dl)
    save_json(payload, DATA_JSON_PATH)


if __name__ == "__main__":
    main()
