from __future__ import annotations

import math
import time
from datetime import date, timedelta
from typing import Any

import httpx
import yfinance as yf

from ..config import MarketItemConfig
from .base import MarketFetchResult

TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


def _extract_history_points(df: Any) -> list[tuple[str, float]]:
    """Normalize a yfinance DataFrame into sorted (YYYY-MM-DD, close_price) pairs."""
    if df is None or getattr(df, "empty", True):
        return []
    if "Close" not in df.columns:
        return []

    points: list[tuple[str, float]] = []
    for idx, row in df.iterrows():
        raw_val = row["Close"]
        if hasattr(raw_val, "iloc"):
            raw_val = raw_val.iloc[0]
        try:
            val = float(raw_val)
        except (TypeError, ValueError):
            continue
        if math.isnan(val) or math.isinf(val):
            continue
        date_str = str(idx)[:10]
        points.append((date_str, round(val, 4)))
    return points


def _fetch_yfinance_symbol(symbol: str, period: str = "6y") -> list[tuple[str, float]]:
    ticker = yf.Ticker(symbol)
    df = ticker.history(period=period, interval="1d", auto_adjust=False)
    return _extract_history_points(df)


def _fetch_tencent_kline(tencent_symbol: str, *, years: int = 6) -> list[tuple[str, float]]:
    """Fetch daily index closes from Tencent Finance public K-line API (CN/HK indices)."""
    end_dt = date.today() + timedelta(days=2)
    start_dt = end_dt - timedelta(days=max(years * 366, 45))
    max_bars = max(years * 270, 60)
    param = f"{tencent_symbol},day,{start_dt.isoformat()},{end_dt.isoformat()},{max_bars},qfq"

    with httpx.Client(timeout=12.0, follow_redirects=True) as client:
        resp = client.get(
            TENCENT_KLINE_URL,
            params={"param": param},
            headers={"User-Agent": "Mozilla/5.0"},
        )
        resp.raise_for_status()
        payload = resp.json()

    data_map = payload.get("data") or {}
    if not isinstance(data_map, dict) or not data_map:
        return []
    entry = data_map.get(tencent_symbol) or next(iter(data_map.values()), {})
    if not isinstance(entry, dict):
        return []

    rows = entry.get("day") or entry.get("qfqday") or []
    points: list[tuple[str, float]] = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 3:
            continue
        d_str = str(row[0])[:10]
        try:
            close_val = float(row[2])
        except (TypeError, ValueError):
            continue
        if math.isnan(close_val) or math.isinf(close_val):
            continue
        points.append((d_str, round(close_val, 4)))

    points.sort(key=lambda p: p[0])
    return points


def _build_success_result(
    metric_id: str,
    symbol_used: str,
    pts: list[tuple[str, float]],
    *,
    fetcher_used: str,
    start_mono: float,
    fallback_prev: float | None = None,
) -> MarketFetchResult:
    latest_date, latest_val = pts[-1]
    prev_val = pts[-2][1] if len(pts) >= 2 else fallback_prev
    change_abs = round(latest_val - prev_val, 4) if prev_val is not None else None
    change_pct = (
        round(((latest_val - prev_val) / prev_val) * 100.0, 4)
        if prev_val not in (None, 0)
        else None
    )
    return MarketFetchResult(
        metric_id=metric_id,
        ok=True,
        symbol_used=symbol_used,
        history=pts,
        latest_date=latest_date,
        latest_value=latest_val,
        prev_value=prev_val,
        change_abs=change_abs,
        change_pct=change_pct,
        fetcher_used=fetcher_used,
        duration_ms=int((time.monotonic() - start_mono) * 1000),
    )


def fetch_market_item(
    item: MarketItemConfig,
    *,
    period: str = "6y",
    need_long_history: bool = False,
) -> MarketFetchResult:
    """Fetch historical daily closes for an index/stock with Tencent K-line support for CN/HK indices."""
    start = time.monotonic()
    years_needed = 6 if (need_long_history or period.endswith("y")) else 1
    errors: list[str] = []

    # Try primary yfinance symbol first
    best_yf_pts: list[tuple[str, float]] = []
    best_yf_sym = item.symbol
    for sym in [item.symbol, *item.fallback_symbols]:
        for attempt in range(2):
            try:
                pts = _fetch_yfinance_symbol(sym, period=period)
                if pts:
                    best_yf_pts = pts
                    best_yf_sym = sym
                    # If we got multi-row history (or don't have a Tencent mirror), supplement newer CN/HK trailing closes when available
                    if len(pts) > 5 or not item.tencent_symbol:
                        merged_pts = pts
                        fetcher_used = "yfinance"
                        if item.tencent_symbol and pts:
                            try:
                                tc_recent = _fetch_tencent_kline(item.tencent_symbol, years=1)
                                if tc_recent and tc_recent[-1][0] > pts[-1][0]:
                                    merged_map = dict(pts)
                                    for d_str, val in tc_recent:
                                        if d_str > pts[-1][0]:
                                            merged_map[d_str] = val
                                    merged_pts = sorted(merged_map.items(), key=lambda p: p[0])
                                    fetcher_used = "yfinance+tencent"
                            except Exception:
                                pass
                        fallback_prev = None
                        if len(merged_pts) == 1:
                            try:
                                info = yf.Ticker(sym).info or {}
                                pc = info.get("previousClose") or info.get("regularMarketPreviousClose")
                                if pc is not None and not math.isnan(float(pc)) and float(pc) > 0:
                                    fallback_prev = round(float(pc), 4)
                            except Exception:
                                pass
                        return _build_success_result(
                            item.id,
                            sym,
                            merged_pts,
                            fetcher_used=fetcher_used,
                            start_mono=start,
                            fallback_prev=fallback_prev,
                        )
                    break
                errors.append(f"{sym}: empty history")
                break
            except Exception as exc:
                errors.append(f"{sym} (try {attempt + 1}): {exc}")
                if attempt == 0:
                    time.sleep(0.5)
        if best_yf_pts:
            break

    # Supplement CN/HK indices (e.g., HSTECH, CSI300, ChiNext) via Tencent K-line when Yahoo lacks history
    if item.tencent_symbol:
        try:
            tc_pts = _fetch_tencent_kline(item.tencent_symbol, years=years_needed)
            if len(tc_pts) > len(best_yf_pts):
                return _build_success_result(
                    item.id,
                    item.symbol,
                    tc_pts,
                    fetcher_used="tencent-kline",
                    start_mono=start,
                )
        except Exception as exc:
            errors.append(f"tencent({item.tencent_symbol}): {exc}")

    if best_yf_pts:
        return _build_success_result(
            item.id,
            best_yf_sym,
            best_yf_pts,
            fetcher_used="yfinance",
            start_mono=start,
        )

    return MarketFetchResult(
        metric_id=item.id,
        ok=False,
        symbol_used=item.symbol,
        fetcher_used="yfinance",
        duration_ms=int((time.monotonic() - start) * 1000),
        error="; ".join(errors[-2:]) if errors else "No data returned",
    )
