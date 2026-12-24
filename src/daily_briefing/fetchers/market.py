from __future__ import annotations

import math
import time
from typing import Any

import yfinance as yf

from ..config import MarketItemConfig
from .base import MarketFetchResult


def _extract_history_points(df: Any) -> list[tuple[str, float]]:
    """Normalize a yfinance DataFrame into sorted (YYYY-MM-DD, close_price) pairs."""
    if df is None or getattr(df, "empty", True):
        return []
    if "Close" not in df.columns:
        return []

    points: list[tuple[str, float]] = []
    for idx, row in df.iterrows():
        raw_val = row["Close"]
        # Handle occasional single-element Series from yfinance MultiIndex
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


def _fetch_yfinance_symbol(symbol: str, period: str = "45d") -> list[tuple[str, float]]:
    ticker = yf.Ticker(symbol)
    df = ticker.history(period=period, interval="1d", auto_adjust=False)
    return _extract_history_points(df)


def fetch_market_item(item: MarketItemConfig, *, period: str = "45d") -> MarketFetchResult:
    """Fetch historical daily closes for a single market index or stock with fallback symbols."""
    start = time.monotonic()
    candidates = [item.symbol, *item.fallback_symbols]
    errors: list[str] = []

    for sym in candidates:
        for attempt in range(2):
            try:
                pts = _fetch_yfinance_symbol(sym, period=period)
                if pts:
                    latest_date, latest_val = pts[-1]
                    prev_val = pts[-2][1] if len(pts) >= 2 else None
                    if prev_val is None:
                        try:
                            info = yf.Ticker(sym).info or {}
                            pc = info.get("previousClose") or info.get("regularMarketPreviousClose")
                            if pc is not None and not math.isnan(float(pc)) and float(pc) > 0:
                                prev_val = round(float(pc), 4)
                        except Exception:
                            pass
                    change_abs = round(latest_val - prev_val, 4) if prev_val is not None else None
                    change_pct = (
                        round(((latest_val - prev_val) / prev_val) * 100.0, 4)
                        if prev_val not in (None, 0)
                        else None
                    )
                    return MarketFetchResult(
                        metric_id=item.id,
                        ok=True,
                        symbol_used=sym,
                        history=pts,
                        latest_date=latest_date,
                        latest_value=latest_val,
                        prev_value=prev_val,
                        change_abs=change_abs,
                        change_pct=change_pct,
                        fetcher_used="yfinance",
                        duration_ms=int((time.monotonic() - start) * 1000),
                    )
                errors.append(f"{sym}: empty history")
                break
            except Exception as exc:
                errors.append(f"{sym} (try {attempt + 1}): {exc}")
                if attempt == 0:
                    time.sleep(0.5)

    return MarketFetchResult(
        metric_id=item.id,
        ok=False,
        symbol_used=item.symbol,
        fetcher_used="yfinance",
        duration_ms=int((time.monotonic() - start) * 1000),
        error="; ".join(errors[-2:]) if errors else "No data returned",
    )
