from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

TARGET_CODES = ["2330", "2454", "0050", "0056", "00929", "00878"]

TICKER_NAMES = {
    "2330": "台積電",
    "2454": "聯發科",
    "0050": "元大台灣50",
    "0056": "元大高股息",
    "00929": "復華台灣科技優息",
    "00878": "國泰永續高股息",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace(",", "").replace("+", "")
    if s in ("", "--", "---", "N/A", "nan", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _iso_to_yyyymmdd(date_iso: str) -> str:
    return date_iso.replace("-", "")


def _fetch_json(session: requests.Session, url: str, params: dict[str, str], retries: int = 3) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            resp = session.get(url, params=params, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"請求失敗 ({url}): {last_err}")


def fetch_market_institutional_100m(session: requests.Session, date_iso: str) -> dict[str, float | None]:
    """
    抓取上市大盤三大法人買賣超金額（單位：億元）
    來源：TWSE BFI82U（買賣超金額單位為元，除以 1e8 轉為億元）
    """
    payload = _fetch_json(
        session,
        "https://www.twse.com.tw/rwd/zh/fund/BFI82U",
        {"date": _iso_to_yyyymmdd(date_iso), "type": "day", "response": "json"},
    )
    if payload.get("stat") != "OK":
        return {
            "foreign_100m": None,
            "trust_100m": None,
            "dealer_100m": None,
            "inst_net": None,
        }

    foreign_yuan = 0.0
    trust_yuan = 0.0
    dealer_yuan = 0.0
    total_yuan = 0.0
    found_total = False

    for row in payload.get("data", []):
        if not row:
            continue
        label = str(row[0]).strip()
        net_val = _to_float(row[-1])
        if net_val is None:
            continue

        if "外資" in label or "外陸資" in label:
            foreign_yuan += net_val
        elif "投信" in label:
            trust_yuan += net_val
        elif "自營商" in label:
            dealer_yuan += net_val
        elif "合計" in label:
            total_yuan = net_val
            found_total = True

    if not found_total:
        total_yuan = foreign_yuan + trust_yuan + dealer_yuan

    return {
        "foreign_100m": round(foreign_yuan / 1e8, 2),
        "trust_100m": round(trust_yuan / 1e8, 2),
        "dealer_100m": round(dealer_yuan / 1e8, 2),
        "inst_net": round(total_yuan / 1e8, 2),
    }


def fetch_market_margin(session: requests.Session, date_iso: str) -> dict[str, float | None]:
    """
    抓取上市集中市場融資融券餘額與單日增減
    來源：TWSE MI_MARGN（融資餘額單位為百萬元 -> 除以 100 轉為億元；融券餘額單位為張）
    """
    payload = _fetch_json(
        session,
        "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN",
        {"date": _iso_to_yyyymmdd(date_iso), "selectType": "ALL", "response": "json"},
    )
    if payload.get("stat") != "OK":
        return {
            "margin_balance": None,
            "margin_change": None,
            "short_balance": None,
            "short_change": None,
        }

    tables = payload.get("tables") or []
    summary_rows = tables[0].get("tableRows", []) if tables else payload.get("data", [])

    margin_bal_100m = None
    margin_chg_100m = None
    short_bal_lots = None
    short_chg_lots = None

    for row in summary_rows:
        cells = row.get("cells") if isinstance(row, dict) else row
        if not cells or len(cells) < 6:
            continue
        item_name = str(cells[0]).strip()
        if "融資" in item_name and "金額" not in item_name:
            prev_val = _to_float(cells[4])
            curr_val = _to_float(cells[5])
            if curr_val is not None:
                margin_bal_100m = round(curr_val / 100.0, 2)
                if prev_val is not None:
                    margin_chg_100m = round((curr_val - prev_val) / 100.0, 2)
        elif "融券" in item_name:
            prev_val = _to_float(cells[4])
            curr_val = _to_float(cells[5])
            if curr_val is not None:
                short_bal_lots = round(curr_val, 0)
                if prev_val is not None:
                    short_chg_lots = round(curr_val - prev_val, 0)

    return {
        "margin_balance": margin_bal_100m,
        "margin_change": margin_chg_100m,
        "short_balance": short_bal_lots,
        "short_change": short_chg_lots,
    }


def fetch_stocks_institutional_lots(
    session: requests.Session, date_iso: str, codes: list[str]
) -> dict[str, dict[str, float | None]]:
    """
    抓取指定股票/ETF 代號於當日的外資、投信、自營商與合計買賣超（單位：張）
    來源：TWSE T86（原始單位為股，除以 1000 轉為張）
    """
    payload = _fetch_json(
        session,
        "https://www.twse.com.tw/rwd/zh/fund/T86",
        {"date": _iso_to_yyyymmdd(date_iso), "selectType": "ALL", "response": "json"},
    )

    result: dict[str, dict[str, float | None]] = {
        code: {
            "foreign_lots": None,
            "trust_lots": None,
            "dealer_lots": None,
            "inst_lots": None,
        }
        for code in codes
    }

    if payload.get("stat") != "OK":
        return result

    fields = [str(f).strip() for f in payload.get("fields", [])]
    target_set = set(codes)

    def find_col(patterns: list[str], fallback_idx: int | None = None) -> int | None:
        for idx, name in enumerate(fields):
            if any(re.search(p, name) for p in patterns):
                return idx
        return fallback_idx

    idx_code = find_col([r"證券代號"], 0)
    idx_f1 = find_col([r"外陸資買賣超股數.*不含外資自營商", r"外資及陸資買賣超股數"])
    idx_f2 = find_col([r"外資自營商買賣超股數"])
    idx_trust = find_col([r"投信買賣超股數"])
    idx_d1 = find_col([r"自營商買賣超股數.*自行買賣"])
    idx_d2 = find_col([r"自營商買賣超股數.*避險"])
    idx_d_sum = find_col([r"^自營商買賣超股數$"])
    idx_total = find_col([r"三大法人買賣超股數"], len(fields) - 1 if fields else None)

    for row in payload.get("data", []):
        if idx_code is None or idx_code >= len(row):
            continue
        code = str(row[idx_code]).strip()
        if code not in target_set:
            continue

        f1 = _to_float(row[idx_f1]) if idx_f1 is not None and idx_f1 < len(row) else None
        f2 = _to_float(row[idx_f2]) if idx_f2 is not None and idx_f2 < len(row) else None
        if f1 is not None or f2 is not None:
            result[code]["foreign_lots"] = round(((f1 or 0.0) + (f2 or 0.0)) / 1000.0, 2)

        trust_shares = _to_float(row[idx_trust]) if idx_trust is not None and idx_trust < len(row) else None
        if trust_shares is not None:
            result[code]["trust_lots"] = round(trust_shares / 1000.0, 2)

        d_sum = _to_float(row[idx_d_sum]) if idx_d_sum is not None and idx_d_sum < len(row) else None
        if d_sum is not None:
            dealer_shares = d_sum
        else:
            d1 = _to_float(row[idx_d1]) if idx_d1 is not None and idx_d1 < len(row) else None
            d2 = _to_float(row[idx_d2]) if idx_d2 is not None and idx_d2 < len(row) else None
            dealer_shares = ((d1 or 0.0) + (d2 or 0.0)) if (d1 is not None or d2 is not None) else None

        if dealer_shares is not None:
            result[code]["dealer_lots"] = round(dealer_shares / 1000.0, 2)

        total_shares = _to_float(row[idx_total]) if idx_total is not None and idx_total < len(row) else None
        if total_shares is not None:
            result[code]["inst_lots"] = round(total_shares / 1000.0, 2)

    return result


def update_data_file(
    data_path: Path,
    codes: list[str] = TARGET_CODES,
    max_days: int | None = 14,
) -> dict[str, Any]:
    if data_path.exists():
        raw = json.loads(data_path.read_text(encoding="utf-8"))
    else:
        raw = {"updated_at": "", "dates": [], "market": {}, "stocks": {}}

    all_dates = sorted(set(raw.get("dates") or []) | set((raw.get("market") or {}).keys()))
    raw["dates"] = all_dates
    raw.setdefault("market", {})
    raw.setdefault("stocks", {})

    target_dates = all_dates if max_days is None else all_dates[-max_days:]

    with requests.Session() as session:
        for date_iso in target_dates:
            m_entry = raw["market"].setdefault(date_iso, {})

            inst_mkt = fetch_market_institutional_100m(session, date_iso)
            time.sleep(0.4)
            margin_mkt = fetch_market_margin(session, date_iso)
            time.sleep(0.4)
            stock_inst_map = fetch_stocks_institutional_lots(session, date_iso, codes)
            time.sleep(0.4)

            if inst_mkt["inst_net"] is not None:
                m_entry["foreign_100m"] = inst_mkt["foreign_100m"]
                m_entry["trust_100m"] = inst_mkt["trust_100m"]
                m_entry["dealer_100m"] = inst_mkt["dealer_100m"]
                m_entry["inst_net"] = inst_mkt["inst_net"]

            if margin_mkt["margin_balance"] is not None:
                m_entry["margin_balance"] = margin_mkt["margin_balance"]
                m_entry["margin_change"] = margin_mkt["margin_change"]
            if margin_mkt["short_balance"] is not None:
                m_entry["short_balance"] = margin_mkt["short_balance"]
                m_entry["short_change"] = margin_mkt["short_change"]

            for code in codes:
                s_by_date = raw["stocks"].setdefault(code, {})
                s_entry = s_by_date.setdefault(date_iso, {})
                if "name" not in s_entry and code in TICKER_NAMES:
                    s_entry["name"] = TICKER_NAMES[code]
                s_inst = stock_inst_map.get(code, {})
                for field in ("foreign_lots", "trust_lots", "dealer_lots", "inst_lots"):
                    if s_inst.get(field) is not None:
                        s_entry[field] = s_inst[field]

    raw["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    data_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return raw


def main() -> None:
    parser = argparse.ArgumentParser(description="更新台股盤後大盤與個股籌碼至 data.json")
    parser.add_argument("--days", type=int, default=14, help="更新最近 N 個交易日（預設 14）")
    parser.add_argument("--all", action="store_true", help="更新全部日期")
    args = parser.parse_args()

    data_path = Path(__file__).resolve().parent.parent / "data.json"
    update_data_file(data_path, TARGET_CODES, max_days=None if args.all else args.days)
    print(f"完成更新: {data_path}")


if __name__ == "__main__":
    main()
