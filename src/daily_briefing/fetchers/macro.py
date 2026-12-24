from __future__ import annotations

import calendar
import logging
import math
import re
import time
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .base import MacroFetchResult

logger = logging.getLogger("daily_briefing")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

CFETS_FRR_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/FrrHis"
EM_TREASURY_URL = "https://datacenter.eastmoney.com/api/data/get"
EM_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
PBOC_INDEX_URL = "https://www.pbc.gov.cn/diaochatongjisi/116219/index.html"
MOF_INDEX_BASE = "https://gks.mof.gov.cn/tongjishuju/"

FINANCIAL_INDUSTRY_TOKENS = ("银行", "保险", "证券", "多元金融", "信托", "期货")


def _month_end_date(year: int, month: int) -> str:
    last_day = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-{last_day:02d}"


def _decode_chinese_html(raw: bytes) -> str:
    head = raw[:1000].lower()
    if b"gb2312" in head or b"gbk" in head or b"gb18030" in head:
        return raw.decode("gb18030", errors="ignore")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="ignore")


def _parse_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    s = str(val).strip().replace(",", "").replace("%", "").replace("\xa0", "")
    if not s or s in ("-", "--", "—", "…", "N/A", "null", "None"):
        return None
    try:
        f = float(s)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except ValueError:
        return None


def _build_result(
    metric_id: str,
    points: list[tuple[str, float]],
    *,
    fetcher_used: str,
    duration_ms: int,
    note: str = "",
    error: str = "",
) -> MacroFetchResult:
    dedup: dict[str, float] = {}
    for d_str, val in points:
        if d_str and not math.isnan(val) and not math.isinf(val):
            dedup[d_str] = round(float(val), 4)
    sorted_pts = sorted(dedup.items(), key=lambda x: x[0])
    if not sorted_pts:
        return MacroFetchResult(
            metric_id=metric_id,
            ok=False,
            fetcher_used=fetcher_used,
            duration_ms=duration_ms,
            note=note,
            error=error or "未获取到有效数据",
        )
    latest_date, latest_val = sorted_pts[-1]
    prev_val = sorted_pts[-2][1] if len(sorted_pts) >= 2 else None
    return MacroFetchResult(
        metric_id=metric_id,
        ok=True,
        history=sorted_pts,
        latest_date=latest_date,
        latest_value=latest_val,
        prev_value=prev_val,
        fetcher_used=fetcher_used,
        duration_ms=duration_ms,
        note=note,
    )


def _new_http_client(timeout_sec: float = 12.0) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(timeout_sec, connect=6.0),
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
    )


# ---------------------------------------------------------------------------
# 1. CFETS DR007 (FDR007) — Daily official fixing rate (%)
# ---------------------------------------------------------------------------
def fetch_cfets_dr007(
    *,
    lookback_days: int = 420,
    as_of: date | None = None,
) -> dict[str, MacroFetchResult]:
    t0 = time.monotonic()
    end_dt = as_of or date.today()
    start_dt = end_dt - timedelta(days=lookback_days)
    points: list[tuple[str, float]] = []
    last_err = ""

    headers = {
        **DEFAULT_HEADERS,
        "Referer": "https://www.chinamoney.com.cn/chinese/bkfrr/",
        "X-Requested-With": "XMLHttpRequest",
    }

    try:
        with _new_http_client(timeout_sec=12.0) as client:
            # CFETS returns up to ~60 trading days cleanly per ~85-day POST window
            cur_end = end_dt
            while cur_end >= start_dt:
                cur_start = max(start_dt, cur_end - timedelta(days=84))
                payload = {
                    "lang": "CN",
                    "startDate": cur_start.isoformat(),
                    "endDate": cur_end.isoformat(),
                    "pageSize": "100",
                    "pageNum": "1",
                }
                try:
                    resp = client.post(CFETS_FRR_URL, data=payload, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                    for rec in data.get("records") or []:
                        d_str = str(rec.get("lfiProducDate") or "")[:10]
                        fr_map = rec.get("frValueMap") or {}
                        val = _parse_float(fr_map.get("FDR007"))
                        if len(d_str) == 10 and val is not None and val > 0:
                            points.append((d_str, round(val, 4)))
                except Exception as exc:
                    last_err = str(exc)
                cur_end = cur_start - timedelta(days=1)
    except Exception as exc:
        last_err = str(exc)

    ms = int((time.monotonic() - t0) * 1000)
    return {
        "macro_dr007": _build_result(
            "macro_dr007",
            points,
            fetcher_used="cfets",
            duration_ms=ms,
            note="CFETS FDR007",
            error=last_err,
        )
    }


# ---------------------------------------------------------------------------
# 2. China Treasury Yields (CN10Y & CN2Y) — Daily official ChinaBond curve (%)
# ---------------------------------------------------------------------------
def fetch_eastmoney_treasury_yields(
    *,
    lookback_days: int = 420,
    as_of: date | None = None,
) -> dict[str, MacroFetchResult]:
    t0 = time.monotonic()
    end_dt = as_of or date.today()
    cutoff_str = (end_dt - timedelta(days=lookback_days)).isoformat()
    pts_10y: list[tuple[str, float]] = []
    pts_2y: list[tuple[str, float]] = []
    err = ""

    try:
        with _new_http_client(timeout_sec=12.0) as client:
            page_size = 420 if lookback_days > 120 else 80
            resp = client.get(
                EM_TREASURY_URL,
                params={
                    "type": "RPTA_WEB_TREASURYYIELD",
                    "sty": "ALL",
                    "p": 1,
                    "ps": page_size,
                    "sr": -1,
                    "st": "SOLAR_DATE",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            rows = (payload.get("result") or {}).get("data") or []
            for row in rows:
                d_str = str(row.get("SOLAR_DATE") or "")[:10]
                if len(d_str) != 10 or d_str < cutoff_str:
                    continue
                v10 = _parse_float(row.get("EMM00166466"))
                v2 = _parse_float(row.get("EMM00588704"))
                if v10 is not None and v10 > 0:
                    pts_10y.append((d_str, round(v10, 4)))
                if v2 is not None and v2 > 0:
                    pts_2y.append((d_str, round(v2, 4)))
    except Exception as exc:
        err = str(exc)

    ms = int((time.monotonic() - t0) * 1000)
    return {
        "macro_cn10y": _build_result(
            "macro_cn10y",
            pts_10y,
            fetcher_used="eastmoney",
            duration_ms=ms,
            note="中债10Y国债",
            error=err,
        ),
        "macro_cn2y": _build_result(
            "macro_cn2y",
            pts_2y,
            fetcher_used="eastmoney",
            duration_ms=ms,
            note="中债2Y国债",
            error=err,
        ),
    }


# ---------------------------------------------------------------------------
# 3. Commodity Price Index BPI YoY (%) — Daily spot commodity barometer
# ---------------------------------------------------------------------------
def fetch_eastmoney_bpi_yoy(
    *,
    lookback_days: int = 420,
    as_of: date | None = None,
) -> dict[str, MacroFetchResult]:
    t0 = time.monotonic()
    end_dt = as_of or date.today()
    cutoff_str = (end_dt - timedelta(days=lookback_days)).isoformat()
    yoy_pts: list[tuple[str, float]] = []
    err = ""

    try:
        with _new_http_client(timeout_sec=12.0) as client:
            # Fetch ~2.2 years of raw index values so YoY can always be computed cleanly if API omits CHANGERATE_1Y
            all_rows: list[dict[str, Any]] = []
            for page in (1, 2):
                resp = client.get(
                    EM_DATACENTER_URL,
                    params={
                        "reportName": "RPT_INDUSTRY_INDEX",
                        "columns": "REPORT_DATE,INDICATOR_VALUE,CHANGERATE_1Y",
                        "filter": '(INDICATOR_ID="EMI00662535")',
                        "pageNumber": page,
                        "pageSize": 450,
                        "sortColumns": "REPORT_DATE",
                        "sortTypes": "-1",
                    },
                )
                resp.raise_for_status()
                rows = (resp.json().get("result") or {}).get("data") or []
                if not rows:
                    break
                all_rows.extend(rows)

            raw_series: list[tuple[str, float, float | None]] = []
            for row in all_rows:
                d_str = str(row.get("REPORT_DATE") or "")[:10]
                val = _parse_float(row.get("INDICATOR_VALUE"))
                yoy_api = _parse_float(row.get("CHANGERATE_1Y"))
                if len(d_str) == 10 and val is not None and val > 0:
                    raw_series.append((d_str, val, yoy_api))

            # Deduplicate & sort ascending
            by_date: dict[str, tuple[float, float | None]] = {}
            for d_str, val, yoy_api in raw_series:
                by_date[d_str] = (val, yoy_api)
            sorted_dates = sorted(by_date.keys())

            for idx, d_str in enumerate(sorted_dates):
                if d_str < cutoff_str:
                    continue
                val, yoy_api = by_date[d_str]
                if yoy_api is not None:
                    yoy_pts.append((d_str, round(yoy_api, 2)))
                    continue
                # Fallback: compute exact 1-year YoY against closest observation <= d - 365 days
                d_dt = datetime.strptime(d_str, "%Y-%m-%d").date()
                target_prev = (d_dt - timedelta(days=365)).isoformat()
                min_prev = (d_dt - timedelta(days=385)).isoformat()
                prev_val: float | None = None
                for j in range(idx - 1, -1, -1):
                    cand_d = sorted_dates[j]
                    if cand_d <= target_prev:
                        if cand_d >= min_prev:
                            prev_val = by_date[cand_d][0]
                        break
                if prev_val and prev_val > 0:
                    yoy_pts.append((d_str, round(((val / prev_val) - 1.0) * 100.0, 2)))
    except Exception as exc:
        err = str(exc)

    ms = int((time.monotonic() - t0) * 1000)
    return {
        "macro_bpi_yoy": _build_result(
            "macro_bpi_yoy",
            yoy_pts,
            fetcher_used="eastmoney",
            duration_ms=ms,
            note="大宗商品价格指数 BPI 1年同比",
            error=err,
        )
    }


# ---------------------------------------------------------------------------
# 4. Customs Exports YoY & Total Retail Sales YoY (Monthly %)
# ---------------------------------------------------------------------------
def _parse_eastmoney_month_end(row: dict[str, Any]) -> str | None:
    d_str = str(row.get("REPORT_DATE") or "")[:10]
    if len(d_str) == 10:
        try:
            dt = datetime.strptime(d_str, "%Y-%m-%d")
            return _month_end_date(dt.year, dt.month)
        except ValueError:
            pass
    t_str = str(row.get("TIME") or "")
    m = re.search(r"(20\d{2})年(\d{1,2})月", t_str)
    if m:
        return _month_end_date(int(m.group(1)), int(m.group(2)))
    return None


def fetch_eastmoney_customs_retail(*, months: int = 20) -> dict[str, MacroFetchResult]:
    t0 = time.monotonic()
    export_pts: list[tuple[str, float]] = []
    retail_pts: list[tuple[str, float]] = []
    err_exp = ""
    err_ret = ""

    with _new_http_client(timeout_sec=12.0) as client:
        # Customs Exports YoY (USD, single-month YoY)
        try:
            resp = client.get(
                EM_DATACENTER_URL,
                params={
                    "reportName": "RPT_ECONOMY_CUSTOMS",
                    "columns": "REPORT_DATE,TIME,EXIT_BASE_SAME,EXIT_ACCUMULATE_SAME",
                    "pageNumber": 1,
                    "pageSize": months,
                    "sortColumns": "REPORT_DATE",
                    "sortTypes": "-1",
                },
            )
            resp.raise_for_status()
            for row in (resp.json().get("result") or {}).get("data") or []:
                m_end = _parse_eastmoney_month_end(row)
                val = _parse_float(row.get("EXIT_BASE_SAME"))
                if m_end and val is not None:
                    export_pts.append((m_end, round(val, 2)))
        except Exception as exc:
            err_exp = str(exc)

        # Total Retail Sales of Consumer Goods YoY (single-month YoY)
        try:
            resp = client.get(
                EM_DATACENTER_URL,
                params={
                    "reportName": "RPT_ECONOMY_TOTAL_RETAIL",
                    "columns": "REPORT_DATE,TIME,RETAIL_TOTAL_SAME,RETAIL_ACCUMULATE_SAME",
                    "pageNumber": 1,
                    "pageSize": months,
                    "sortColumns": "REPORT_DATE",
                    "sortTypes": "-1",
                },
            )
            resp.raise_for_status()
            for row in (resp.json().get("result") or {}).get("data") or []:
                m_end = _parse_eastmoney_month_end(row)
                val = _parse_float(row.get("RETAIL_TOTAL_SAME"))
                if m_end and val is not None:
                    retail_pts.append((m_end, round(val, 2)))
        except Exception as exc:
            err_ret = str(exc)

    ms = int((time.monotonic() - t0) * 1000)
    return {
        "macro_export_yoy": _build_result(
            "macro_export_yoy",
            export_pts,
            fetcher_used="eastmoney",
            duration_ms=ms,
            note="海关总署出口当月同比",
            error=err_exp,
        ),
        "macro_retail_yoy": _build_result(
            "macro_retail_yoy",
            retail_pts,
            fetcher_used="eastmoney",
            duration_ms=ms,
            note="统计局社零当月同比",
            error=err_ret,
        ),
    }


# ---------------------------------------------------------------------------
# 5. PBOC Credit & Social Financing Official Tables (Monthly %)
#    - 社融存量同比 (macro_shrz_stock_yoy)
#    - 新增社融 12M 滚动同比 (macro_shrz_flow_yoy)
#    - 企业中长期贷款余额同比 (macro_corp_ml_loan_yoy)
#    - 政府债券存量同比 (macro_gov_bond_yoy)
# ---------------------------------------------------------------------------
def _extract_table_rows(html: str) -> list[list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    rows: list[list[str]] = []
    for tr in soup.find_all("tr"):
        cells = [
            re.sub(r"\s+", " ", td.get_text(" ", strip=True)).replace("\xa0", " ").strip()
            for td in tr.find_all(["td", "th"])
        ]
        cells = [c for c in cells if c]
        if cells:
            rows.append(cells)
    return rows


def parse_pboc_afre_stock_table(html: str) -> tuple[dict[str, float], dict[str, float]]:
    """Parse PBOC 社会融资规模存量统计表 -> (shrz_stock_yoy_by_ym, gov_bond_yoy_by_ym)."""
    rows = _extract_table_rows(html)
    months: list[tuple[int, int]] = []
    for row in rows:
        found = []
        for cell in row:
            m = re.fullmatch(r"(20\d{2})\.(\d{1,2})", cell.strip())
            if m:
                found.append((int(m.group(1)), int(m.group(2))))
        if len(found) >= 2:
            months = found
            break

    if not months:
        return {}, {}

    shrz_yoy: dict[str, float] = {}
    gov_yoy: dict[str, float] = {}

    for row in rows:
        label = row[0]
        nums = [_parse_float(c) for c in row[1:]]
        # Each month has 2 values: [stock_trillion, yoy_pct]
        if "社会融资规模存量" in label and len(nums) >= 2:
            for i, (y, mo) in enumerate(months):
                yoy_idx = 2 * i + 1
                if yoy_idx < len(nums) and nums[yoy_idx] is not None:
                    shrz_yoy[f"{y:04d}-{mo:02d}"] = round(nums[yoy_idx], 2)
        elif "政府债券" in label and len(nums) >= 2:
            for i, (y, mo) in enumerate(months):
                yoy_idx = 2 * i + 1
                if yoy_idx < len(nums) and nums[yoy_idx] is not None:
                    gov_yoy[f"{y:04d}-{mo:02d}"] = round(nums[yoy_idx], 2)

    return shrz_yoy, gov_yoy


def parse_pboc_afre_flow_table(html: str) -> dict[str, float]:
    """Parse PBOC 社会融资规模增量统计表 -> total_flow_yi_by_ym (亿元)."""
    rows = _extract_table_rows(html)
    flows: dict[str, float] = {}
    for row in rows:
        if len(row) < 2:
            continue
        m = re.fullmatch(r"(20\d{2})\.(\d{1,2})", row[0].strip())
        if not m:
            continue
        val = _parse_float(row[1])
        if val is not None:
            flows[f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"] = val
    return flows


def parse_pboc_credit_balance_table(html: str) -> dict[str, float]:
    """Parse PBOC 金融机构本外币信贷收支表 -> enterprise mid/long-term loan balance (亿元)."""
    rows = _extract_table_rows(html)
    months: list[tuple[int, int]] = []
    for row in rows:
        found = []
        for cell in row:
            m = re.fullmatch(r"(20\d{2})\.(\d{1,2})", cell.strip())
            if m:
                found.append((int(m.group(1)), int(m.group(2))))
        if len(found) >= 2:
            months = found
            break

    if not months:
        return {}

    in_enterprise_section = False
    balances: dict[str, float] = {}
    for row in rows:
        label = row[0]
        if "企（事）业单位贷款" in label or "企(事)业单位贷款" in label:
            in_enterprise_section = True
            continue
        if in_enterprise_section and "中长期贷款" in label:
            nums = [_parse_float(c) for c in row[1:]]
            for i, (y, mo) in enumerate(months):
                if i < len(nums) and nums[i] is not None and nums[i] > 0:
                    balances[f"{y:04d}-{mo:02d}"] = nums[i]
            break
    return balances


def _prev_ym(ym: str, months_back: int) -> str:
    y, mo = int(ym[:4]), int(ym[5:7])
    total = y * 12 + (mo - 1) - months_back
    return f"{total // 12:04d}-{(total % 12) + 1:02d}"


def fetch_pboc_credit_series(
    *,
    as_of: date | None = None,
    years_back: int = 3,
) -> dict[str, MacroFetchResult]:
    t0 = time.monotonic()
    ref_year = (as_of or date.today()).year
    target_years = {str(y) for y in range(ref_year - years_back, ref_year + 1)}

    shrz_stock_yoy_map: dict[str, float] = {}
    gov_bond_yoy_map: dict[str, float] = {}
    shrz_flow_map: dict[str, float] = {}
    corp_ml_bal_map: dict[str, float] = {}
    err = ""

    try:
        with _new_http_client(timeout_sec=14.0) as client:
            idx_resp = client.get(PBOC_INDEX_URL)
            idx_resp.raise_for_status()
            idx_html = _decode_chinese_html(idx_resp.content)

            year_pages: dict[str, str] = {}
            for href, txt in re.findall(
                r'<a[^>]+href="([^"]+)"[^>]*>([^<]*20\d{2}年统计数据[^<]*)</a>',
                idx_html,
            ):
                m_yr = re.search(r"(20\d{2})", txt)
                if m_yr and m_yr.group(1) in target_years:
                    year_pages[m_yr.group(1)] = urljoin(PBOC_INDEX_URL, href)

            for yr in sorted(year_pages.keys()):
                yurl = year_pages[yr]
                try:
                    yhtml = _decode_chinese_html(client.get(yurl).content)
                except Exception as exc:
                    err = f"PBOC {yr} 年目录失败: {exc}"
                    continue

                # 1) 社会融资规模 (flow + stock HTML tables)
                sh_m = re.search(r'href="([^"]+)"[^>]*>[^<]*社会融资规模', yhtml)
                if sh_m:
                    sh_url = urljoin(yurl, sh_m.group(1))
                    try:
                        sh_html = _decode_chinese_html(client.get(sh_url).content)
                        htms = re.findall(r'href="([^"]+\.htm)"', sh_html, re.I)
                        for h_rel in htms[:4]:
                            t_html = _decode_chinese_html(client.get(urljoin(sh_url, h_rel)).content)
                            if "社会融资规模存量统计表" in t_html:
                                s_yoy, g_yoy = parse_pboc_afre_stock_table(t_html)
                                shrz_stock_yoy_map.update(s_yoy)
                                gov_bond_yoy_map.update(g_yoy)
                            elif "社会融资规模增量统计表" in t_html:
                                shrz_flow_map.update(parse_pboc_afre_flow_table(t_html))
                    except Exception as exc:
                        err = f"PBOC {yr} 社融表失败: {exc}"

                # 2) 金融机构本外币信贷收支表 -> 企业中长期贷款余额
                xd_m = re.search(r'href="([^"]+)"[^>]*>[^<]*金融机构信贷收支统计', yhtml)
                if xd_m:
                    xd_url = urljoin(yurl, xd_m.group(1))
                    try:
                        xd_html = _decode_chinese_html(client.get(xd_url).content)
                        htms = re.findall(r'href="([^"]+\.htm)"', xd_html, re.I)
                        for h_rel in htms[:3]:
                            t_html = _decode_chinese_html(client.get(urljoin(xd_url, h_rel)).content)
                            if "金融机构本外币信贷收支表" in t_html:
                                corp_ml_bal_map.update(parse_pboc_credit_balance_table(t_html))
                                break
                    except Exception as exc:
                        err = f"PBOC {yr} 信贷表失败: {exc}"
    except Exception as exc:
        err = str(exc)

    def _to_month_end_series(ym_map: dict[str, float]) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = []
        for ym, v in sorted(ym_map.items()):
            out.append((_month_end_date(int(ym[:4]), int(ym[5:7])), v))
        return out

    # Compute 12-month rolling new social financing YoY (%) to eliminate Spring Festival noise
    shrz_flow_yoy_map: dict[str, float] = {}
    for ym in sorted(shrz_flow_map.keys()):
        curr_months = [_prev_ym(ym, k) for k in range(12)]
        prev_months = [_prev_ym(ym, k) for k in range(12, 24)]
        if all(m in shrz_flow_map for m in curr_months) and all(m in shrz_flow_map for m in prev_months):
            curr_sum = sum(shrz_flow_map[m] for m in curr_months)
            prev_sum = sum(shrz_flow_map[m] for m in prev_months)
            if prev_sum > 0:
                shrz_flow_yoy_map[ym] = round(((curr_sum / prev_sum) - 1.0) * 100.0, 2)

    # Compute enterprise mid/long-term loan balance YoY (%)
    corp_ml_yoy_map: dict[str, float] = {}
    for ym, bal in sorted(corp_ml_bal_map.items()):
        p_ym = _prev_ym(ym, 12)
        p_bal = corp_ml_bal_map.get(p_ym)
        if p_bal and p_bal > 0:
            corp_ml_yoy_map[ym] = round(((bal / p_bal) - 1.0) * 100.0, 2)

    ms = int((time.monotonic() - t0) * 1000)
    return {
        "macro_shrz_stock_yoy": _build_result(
            "macro_shrz_stock_yoy",
            _to_month_end_series(shrz_stock_yoy_map),
            fetcher_used="pboc",
            duration_ms=ms,
            note="央行社融存量同比",
            error=err,
        ),
        "macro_shrz_flow_yoy": _build_result(
            "macro_shrz_flow_yoy",
            _to_month_end_series(shrz_flow_yoy_map),
            fetcher_used="pboc",
            duration_ms=ms,
            note="央行12个月滚动新增社融同比",
            error=err,
        ),
        "macro_corp_ml_loan_yoy": _build_result(
            "macro_corp_ml_loan_yoy",
            _to_month_end_series(corp_ml_yoy_map),
            fetcher_used="pboc",
            duration_ms=ms,
            note="央行企(事)业单位中长期贷款余额同比",
            error=err,
        ),
        "macro_gov_bond_yoy": _build_result(
            "macro_gov_bond_yoy",
            _to_month_end_series(gov_bond_yoy_map),
            fetcher_used="pboc",
            duration_ms=ms,
            note="央行社融政府债券存量同比",
            error=err,
        ),
    }


# ---------------------------------------------------------------------------
# 6. MOF Broad Fiscal Expenditure YoY (一般公共预算支出 + 政府性基金支出累计同比)
# ---------------------------------------------------------------------------
def parse_mof_period_date(title: str) -> str | None:
    """Map MOF release title (e.g. 2026年1-11月财政收支情况) to month-end YYYY-MM-DD."""
    t = title.strip()
    m_range = re.search(r"(20\d{2})年1[-—–至](\d{1,2})月", t)
    if m_range:
        return _month_end_date(int(m_range.group(1)), int(m_range.group(2)))
    m_q3 = re.search(r"(20\d{2})年前三季度", t)
    if m_q3:
        return _month_end_date(int(m_q3.group(1)), 9)
    m_h1 = re.search(r"(20\d{2})年上半年", t)
    if m_h1:
        return _month_end_date(int(m_h1.group(1)), 6)
    m_q1 = re.search(r"(20\d{2})年一季度", t)
    if m_q1:
        return _month_end_date(int(m_q1.group(1)), 3)
    m_fy = re.search(r"(20\d{2})年(?:全国)?财政收支情况", t)
    if m_fy:
        return _month_end_date(int(m_fy.group(1)), 12)
    return None


def parse_mof_broad_fiscal_yoy(article_html: str) -> float | None:
    """Extract 一般公共预算支出 & 政府性基金预算支出 from MOF release and compute combined YoY%."""
    text = re.sub(r"<[^>]+>", " ", article_html)
    text = text.replace("&nbsp;", " ")
    text = re.sub(r"\s+", "", text)

    def _extract_component(keyword: str) -> tuple[float, float] | None:
        pat = re.compile(
            keyword
            + r"([\d,.]+)亿元[^。；]{0,30}?同比(增长|下降|持平|零增长)(?:([\d.]+)%)?"
        )
        m = pat.search(text)
        if not m:
            return None
        amount = _parse_float(m.group(1))
        direction = m.group(2)
        rate = _parse_float(m.group(3)) if m.group(3) else 0.0
        if amount is None or amount <= 0 or rate is None:
            return None
        if direction == "下降":
            rate = -abs(rate)
        elif direction in ("持平", "零增长"):
            rate = 0.0
        return amount, rate

    gen = _extract_component(r"全国一般公共预算支出")
    fund = _extract_component(r"全国政府性基金预算支出")
    if not gen or not fund:
        return None

    gen_amt, gen_yoy = gen
    fund_amt, fund_yoy = fund
    denom_gen = 1.0 + gen_yoy / 100.0
    denom_fund = 1.0 + fund_yoy / 100.0
    if denom_gen <= 0.05 or denom_fund <= 0.05:
        return None

    prev_total = (gen_amt / denom_gen) + (fund_amt / denom_fund)
    curr_total = gen_amt + fund_amt
    if prev_total <= 0:
        return None
    return round(((curr_total / prev_total) - 1.0) * 100.0, 2)


def fetch_mof_broad_fiscal_yoy(
    *,
    existing_dates: set[str] | None = None,
    max_pages: int = 2,
) -> dict[str, MacroFetchResult]:
    t0 = time.monotonic()
    known = existing_dates or set()
    points: list[tuple[str, float]] = []
    err = ""

    try:
        with _new_http_client(timeout_sec=12.0) as client:
            seen_urls: set[str] = set()
            candidates: list[tuple[str, str]] = []
            for p in range(max_pages):
                idx_url = MOF_INDEX_BASE + ("index.htm" if p == 0 else f"index_{p}.htm")
                resp = client.get(idx_url)
                if resp.status_code != 200:
                    break
                html = _decode_chinese_html(resp.content)
                matches = re.findall(
                    r'<a[^>]+href="([^"]+)"[^>]*title="([^"]*财政收支情况[^"]*)"',
                    html,
                )
                if not matches:
                    matches = re.findall(
                        r'<a[^>]+href="([^"]+)"[^>]*>([^<]*财政收支情况[^<]*)</a>',
                        html,
                    )
                for href, title in matches:
                    full_url = urljoin(idx_url, href)
                    if full_url in seen_urls or not full_url.lower().endswith((".htm", ".html")):
                        continue
                    seen_urls.add(full_url)
                    period_date = parse_mof_period_date(title)
                    if period_date:
                        candidates.append((period_date, full_url))

            # Always refresh latest 2 releases, skip older ones already cached in SQLite
            candidates.sort(key=lambda x: x[0], reverse=True)
            for idx, (p_date, art_url) in enumerate(candidates):
                if idx >= 2 and p_date in known:
                    continue
                try:
                    art_resp = client.get(art_url)
                    if art_resp.status_code != 200:
                        continue
                    yoy = parse_mof_broad_fiscal_yoy(_decode_chinese_html(art_resp.content))
                    if yoy is not None:
                        points.append((p_date, yoy))
                except Exception as exc:
                    err = f"MOF {p_date} 解析失败: {exc}"
    except Exception as exc:
        err = str(exc)

    ms = int((time.monotonic() - t0) * 1000)
    return {
        "macro_broad_fiscal_yoy": _build_result(
            "macro_broad_fiscal_yoy",
            points,
            fetcher_used="mof",
            duration_ms=ms,
            note="财政部一般公共预算+政府性基金累计同比",
            error=err,
        )
    }


# ---------------------------------------------------------------------------
# 7. A-Share Non-Financial Listed Companies Capex & Payroll YoY (Quarterly %)
#    Direct aggregation from Eastmoney RPT_DMSK_FN_CASHFLOW (same-company cohort)
# ---------------------------------------------------------------------------
def _recent_report_quarters(as_of: date, count: int = 5) -> list[str]:
    """Return latest `count` completed Chinese A-share quarter-end dates likely published by `as_of`."""
    candidates: list[date] = []
    for yr in range(as_of.year - 2, as_of.year + 1):
        for mo, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            q_dt = date(yr, mo, day)
            # Require at least 35 days after quarter end so earnings season has meaningful filings
            if q_dt + timedelta(days=35) <= as_of:
                candidates.append(q_dt)
    candidates.sort()
    return [d.isoformat() for d in candidates[-count:]]


def _is_financial_industry(industry_name: Any) -> bool:
    s = str(industry_name or "")
    return any(tok in s for tok in FINANCIAL_INDUSTRY_TOKENS)


STATUTORY_FILING_WINDOW_DAYS: dict[int, int] = {
    3: 38,   # Q1 due Apr 30
    6: 70,   # H1 due Aug 31
    9: 38,   # Q3 due Oct 31
    12: 128, # FY due Apr 30
}


def _fetch_cashflow_page(
    client: httpx.Client,
    report_date: str,
    page: int,
    *,
    retries: int = 3,
) -> tuple[int, list[dict[str, Any]]]:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = client.get(
                EM_DATACENTER_URL,
                params={
                    "reportName": "RPT_DMSK_FN_CASHFLOW",
                    "columns": "SECURITY_CODE,INDUSTRY_NAME,REPORT_DATE,CONSTRUCT_LONG_ASSET,PAY_STAFF_CASH",
                    "filter": f"(REPORT_DATE='{report_date}')",
                    "pageNumber": page,
                    "pageSize": 500,
                },
            )
            resp.raise_for_status()
            res = resp.json().get("result") or {}
            return int(res.get("pages") or 0), (res.get("data") or [])
        except Exception as exc:
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Cashflow {report_date} p{page} failed: {last_exc}")


def _fetch_ashare_quarter_cashflow(
    client: httpx.Client,
    report_date: str,
) -> dict[str, tuple[float | None, float | None]]:
    """Fetch {security_code: (capex, payroll)} for all non-financial A-shares on `report_date`."""
    from concurrent.futures import ThreadPoolExecutor

    total_pages, first_rows = _fetch_cashflow_page(client, report_date, 1)
    all_rows: list[dict[str, Any]] = list(first_rows)

    last_page = min(total_pages, 20)
    if last_page >= 2:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(_fetch_cashflow_page, client, report_date, p)
                for p in range(2, last_page + 1)
            ]
            for fut in futs:
                _, rows = fut.result()
                all_rows.extend(rows)

    out: dict[str, tuple[float | None, float | None]] = {}
    for row in all_rows:
        if _is_financial_industry(row.get("INDUSTRY_NAME")):
            continue
        code = str(row.get("SECURITY_CODE") or "").strip()
        if not code:
            continue
        capex = _parse_float(row.get("CONSTRUCT_LONG_ASSET"))
        payroll = _parse_float(row.get("PAY_STAFF_CASH"))
        out[code] = (capex, payroll)
    return out


def compute_same_cohort_yoy(
    curr_map: dict[str, tuple[float | None, float | None]],
    prev_map: dict[str, tuple[float | None, float | None]],
    *,
    min_companies: int = 800,
) -> tuple[float | None, float | None, int]:
    """Compute matched-company cohort YoY% for (capex, payroll) + matched count."""
    capex_curr = 0.0
    capex_prev = 0.0
    capex_n = 0
    pay_curr = 0.0
    pay_prev = 0.0
    pay_n = 0

    for code, (c_cap, c_pay) in curr_map.items():
        p = prev_map.get(code)
        if not p:
            continue
        p_cap, p_pay = p
        if c_cap is not None and p_cap is not None and c_cap > 0 and p_cap > 0:
            capex_curr += c_cap
            capex_prev += p_cap
            capex_n += 1
        if c_pay is not None and p_pay is not None and c_pay > 0 and p_pay > 0:
            pay_curr += c_pay
            pay_prev += p_pay
            pay_n += 1

    capex_yoy = (
        round(((capex_curr / capex_prev) - 1.0) * 100.0, 2)
        if capex_n >= min_companies and capex_prev > 0
        else None
    )
    pay_yoy = (
        round(((pay_curr / pay_prev) - 1.0) * 100.0, 2)
        if pay_n >= min_companies and pay_prev > 0
        else None
    )
    return capex_yoy, pay_yoy, max(capex_n, pay_n)


def fetch_ashare_cashflow_yoy(
    *,
    existing_capex_dates: set[str] | None = None,
    existing_payroll_dates: set[str] | None = None,
    as_of: date | None = None,
) -> dict[str, MacroFetchResult]:
    t0 = time.monotonic()
    ref_date = as_of or date.today()
    known_both = (existing_capex_dates or set()) & (existing_payroll_dates or set())

    # 5 quarterly points cover a full 1-year calendar axis cleanly (e.g. 2025Q3..2026Q3)
    target_quarters = _recent_report_quarters(ref_date, count=5)
    quarters_to_compute: list[str] = []
    for q_str in target_quarters:
        q_dt = date.fromisoformat(q_str)
        window_days = STATUTORY_FILING_WINDOW_DAYS.get(q_dt.month, 45)
        # Re-fetch only if missing or still inside China A-share statutory earnings filing window
        if q_str not in known_both or (ref_date - q_dt).days <= window_days:
            quarters_to_compute.append(q_str)

    if not quarters_to_compute:
        ms = int((time.monotonic() - t0) * 1000)
        return {
            "macro_ashare_capex_yoy": MacroFetchResult(
                metric_id="macro_ashare_capex_yoy",
                ok=True,
                history=[],
                fetcher_used="eastmoney-cache",
                duration_ms=ms,
                note="历史季报已缓存，无需重复拉取",
            ),
            "macro_ashare_payroll_yoy": MacroFetchResult(
                metric_id="macro_ashare_payroll_yoy",
                ok=True,
                history=[],
                fetcher_used="eastmoney-cache",
                duration_ms=ms,
                note="历史季报已缓存，无需重复拉取",
            ),
        }

    capex_pts: list[tuple[str, float]] = []
    pay_pts: list[tuple[str, float]] = []
    quarter_cache: dict[str, dict[str, tuple[float | None, float | None]]] = {}
    err = ""
    last_n = 0

    with _new_http_client(timeout_sec=20.0) as client:
        for q_str in quarters_to_compute:
            prev_q = f"{int(q_str[:4]) - 1}{q_str[4:]}"
            try:
                for req_q in (q_str, prev_q):
                    if req_q not in quarter_cache:
                        quarter_cache[req_q] = _fetch_ashare_quarter_cashflow(client, req_q)
                c_yoy, p_yoy, matched = compute_same_cohort_yoy(
                    quarter_cache[q_str], quarter_cache[prev_q]
                )
                last_n = matched
                if c_yoy is not None:
                    capex_pts.append((q_str, c_yoy))
                if p_yoy is not None:
                    pay_pts.append((q_str, p_yoy))
            except Exception as exc:
                err = str(exc)
                logger.warning("[MACRO ASHARE Q ERR] %s: %s", q_str, exc)

    ms = int((time.monotonic() - t0) * 1000)
    note_suffix = f" (匹配 {last_n} 家)" if last_n else ""
    return {
        "macro_ashare_capex_yoy": _build_result(
            "macro_ashare_capex_yoy",
            capex_pts,
            fetcher_used="eastmoney",
            duration_ms=ms,
            note=f"全A非金融同口径 Capex 同比{note_suffix}",
            error=err,
        ),
        "macro_ashare_payroll_yoy": _build_result(
            "macro_ashare_payroll_yoy",
            pay_pts,
            fetcher_used="eastmoney",
            duration_ms=ms,
            note=f"全A非金融同口径职工薪酬支出同比{note_suffix}",
            error=err,
        ),
    }


def fetch_macro_provider(
    provider: str,
    *,
    existing_dates_by_metric: dict[str, set[str]] | None = None,
    as_of: date | None = None,
) -> dict[str, MacroFetchResult]:
    """Dispatch a configured macro provider and return all metrics produced by it."""
    existing = existing_dates_by_metric or {}
    if provider == "cfets_dr007":
        need_full = len(existing.get("macro_dr007", set())) < 180
        return fetch_cfets_dr007(lookback_days=420 if need_full else 45, as_of=as_of)
    if provider == "em_treasury":
        need_full = len(existing.get("macro_cn10y", set())) < 180
        return fetch_eastmoney_treasury_yields(
            lookback_days=420 if need_full else 45, as_of=as_of
        )
    if provider == "em_bpi":
        return fetch_eastmoney_bpi_yoy(lookback_days=420, as_of=as_of)
    if provider == "em_customs_retail":
        return fetch_eastmoney_customs_retail(months=20)
    if provider == "pboc_credit":
        return fetch_pboc_credit_series(as_of=as_of, years_back=3)
    if provider == "mof_fiscal":
        return fetch_mof_broad_fiscal_yoy(
            existing_dates=existing.get("macro_broad_fiscal_yoy", set()),
            max_pages=2,
        )
    if provider == "em_ashare_cashflow":
        return fetch_ashare_cashflow_yoy(
            existing_capex_dates=existing.get("macro_ashare_capex_yoy", set()),
            existing_payroll_dates=existing.get("macro_ashare_payroll_yoy", set()),
            as_of=as_of,
        )
    return {}
