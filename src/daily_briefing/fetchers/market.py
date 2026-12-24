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


DEFAULT_FX_PER_USD: dict[str, float] = {
    "USD": 1.0,
    "CNY": 7.0,
    "RMB": 7.0,
    "HKD": 7.8,
    "KRW": 1350.0,
    "JPY": 155.0,
}

FX_PAIRS: dict[str, str] = {
    "CNY": "CNY=X",
    "HKD": "HKD=X",
    "KRW": "KRW=X",
    "JPY": "JPY=X",
}


def fetch_fx_rates_to_usd() -> dict[str, float]:
    """Fetch latest FX rates (local currency units per 1 USD) for unified USD market caps."""
    rates = dict(DEFAULT_FX_PER_USD)
    for ccy, pair in FX_PAIRS.items():
        try:
            df = yf.Ticker(pair).history(period="5d", interval="1d", auto_adjust=False)
            if df is not None and not df.empty and "Close" in df.columns:
                valid = df["Close"].dropna()
                if not valid.empty:
                    val = float(valid.iloc[-1])
                    if not math.isnan(val) and val > 0:
                        rates[ccy] = val
        except Exception:
            continue
    return rates


def _fetch_market_cap_usd(
    symbol: str,
    *,
    currency: str,
    tencent_symbol: str | None,
    fx_rates: dict[str, float],
) -> float | None:
    """Fetch total market cap converted to raw USD via yfinance info (with Tencent A-share fallback)."""
    try:
        info = yf.Ticker(symbol).info or {}
        quote_type = str(info.get("quoteType") or "").upper()
        raw_cap = info.get("marketCap")
        if raw_cap is not None and quote_type not in ("INDEX", "FUTURE", "ETF", "CURRENCY"):
            cap_val = float(raw_cap)
            if not math.isnan(cap_val) and cap_val > 0:
                info_ccy = str(info.get("currency") or currency or "USD").upper()
                rate = fx_rates.get(info_ccy) or DEFAULT_FX_PER_USD.get(info_ccy, 1.0)
                return round(cap_val / rate, 2)
    except Exception:
        pass

    # Fallback for A-share equities via Tencent quote endpoint (field 45 = total cap in 亿 RMB)
    if tencent_symbol and tencent_symbol.startswith(("sh", "sz")):
        try:
            with httpx.Client(timeout=8.0) as client:
                resp = client.get(f"https://qt.gtimg.cn/q={tencent_symbol}", headers={"User-Agent": "Mozilla/5.0"})
                parts = resp.text.split("~")
                if len(parts) > 46 and parts[45]:
                    cap_cny_yi = float(parts[45])
                    if cap_cny_yi > 0:
                        rate = fx_rates.get("CNY", DEFAULT_FX_PER_USD["CNY"])
                        return round((cap_cny_yi * 1e8) / rate, 2)
        except Exception:
            pass
    return None


def _build_success_result(
    metric_id: str,
    symbol_used: str,
    pts: list[tuple[str, float]],
    *,
    fetcher_used: str,
    start_mono: float,
    fallback_prev: float | None = None,
    market_cap_usd: float | None = None,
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
        market_cap_usd=market_cap_usd,
        fetcher_used=fetcher_used,
        duration_ms=int((time.monotonic() - start_mono) * 1000),
    )


def fetch_market_item(
    item: MarketItemConfig,
    *,
    period: str = "6y",
    need_long_history: bool = False,
    fx_rates: dict[str, float] | None = None,
) -> MarketFetchResult:
    """Fetch historical daily closes for an index/stock with Tencent K-line support and USD market cap."""
    start = time.monotonic()
    years_needed = 6 if (need_long_history or period.endswith("y")) else 1
    errors: list[str] = []
    should_fetch_cap = (
        not item.is_index
        and not item.symbol.endswith("=F")
        and "ETF" not in item.name.upper()
    )
    active_fx = fx_rates or DEFAULT_FX_PER_USD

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
                        mcap_usd = (
                            _fetch_market_cap_usd(
                                sym,
                                currency=item.currency,
                                tencent_symbol=item.tencent_symbol,
                                fx_rates=active_fx,
                            )
                            if should_fetch_cap
                            else None
                        )
                        return _build_success_result(
                            item.id,
                            sym,
                            merged_pts,
                            fetcher_used=fetcher_used,
                            start_mono=start,
                            fallback_prev=fallback_prev,
                            market_cap_usd=mcap_usd,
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
                mcap_usd = (
                    _fetch_market_cap_usd(
                        item.symbol,
                        currency=item.currency,
                        tencent_symbol=item.tencent_symbol,
                        fx_rates=active_fx,
                    )
                    if should_fetch_cap
                    else None
                )
                return _build_success_result(
                    item.id,
                    item.symbol,
                    tc_pts,
                    fetcher_used="tencent-kline",
                    start_mono=start,
                    market_cap_usd=mcap_usd,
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
