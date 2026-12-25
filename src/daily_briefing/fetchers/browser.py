from __future__ import annotations

import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .base import WebPageResult


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class PlaywrightBrowserManager:
    """Lazy-initialized, thread-safe headless Chromium manager for JS-rendered or anti-bot pages."""

    def __init__(self, *, enabled: bool = True, timeout_ms: int = 5500) -> None:
        self.enabled = enabled
        self.timeout_ms = timeout_ms
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._init_error: str | None = None
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None

    def __enter__(self) -> PlaywrightBrowserManager:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="playwright",
                )
            return self._executor

    def _ensure_started_sync(self) -> bool:
        if not self.enabled:
            self._init_error = "Playwright disabled by CLI flag (--skip-playwright)"
            return False
        if self._context is not None:
            return True
        if self._init_error is not None:
            return False
        try:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            launch_args = [
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--disable-gpu",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-sync",
                "--no-first-run",
                "--disable-default-apps",
                "--mute-audio",
            ]
            env_exe = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", "").strip()
            use_system = os.getenv("PLAYWRIGHT_USE_SYSTEM_CHROME", "").strip().lower() in (
                "1",
                "true",
                "yes",
            )
            sys_exe = (
                env_exe
                or shutil.which("google-chrome")
                or shutil.which("chromium")
                or shutil.which("chromium-browser")
            )
            if (env_exe or use_system) and sys_exe:
                try:
                    self._browser = self._pw.chromium.launch(
                        headless=True,
                        executable_path=sys_exe,
                        args=launch_args,
                    )
                except Exception:
                    self._browser = self._pw.chromium.launch(headless=True, args=launch_args)
            else:
                try:
                    self._browser = self._pw.chromium.launch(headless=True, args=launch_args)
                except Exception:
                    if not sys_exe:
                        raise
                    self._browser = self._pw.chromium.launch(
                        headless=True,
                        executable_path=sys_exe,
                        args=launch_args,
                    )
            self._context = self._browser.new_context(
                user_agent=DEFAULT_USER_AGENT,
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                viewport={"width": 1366, "height": 900},
                ignore_https_errors=True,
            )
            return True
        except Exception as exc:
            self._init_error = f"Playwright launch failed: {exc}"
            self._close_sync()
            return False

    @staticmethod
    def _looks_like_js_challenge(html: str) -> bool:
        if not html or len(html) >= 12000:
            return False
        lower = html[:3000].lower()
        return any(
            tok in lower
            for tok in (
                "__jsl_clearance",
                "acw_sc__v2",
                "verify your browser",
                "enable javascript",
                "人机验证",
                "安全检查",
            )
        )

    def _fetch_sync(
        self,
        url: str,
        *,
        wait_selector: str | None = None,
        block_media: bool = True,
        timeout_ms: int | None = None,
    ) -> WebPageResult:
        start = time.monotonic()
        if not self._ensure_started_sync():
            return WebPageResult(
                ok=False,
                url=url,
                fetcher_used="playwright",
                duration_ms=int((time.monotonic() - start) * 1000),
                error=self._init_error or "Playwright unavailable",
            )

        eff_timeout = timeout_ms if timeout_ms is not None else self.timeout_ms
        page = None
        try:
            page = self._context.new_page()
            page.set_default_timeout(eff_timeout)
            latest_doc_status: list[int] = []
            if hasattr(page, "on"):
                def _on_response(resp: Any) -> None:
                    try:
                        if resp.request.resource_type == "document" and resp.frame == page.main_frame:
                            latest_doc_status.append(int(resp.status))
                    except Exception:
                        pass

                page.on("response", _on_response)
            if block_media:
                page.route(
                    "**/*",
                    lambda route: route.abort()
                    if route.request.resource_type in {"image", "media", "font", "websocket"}
                    else route.continue_(),
                )

            response = page.goto(url, wait_until="domcontentloaded", timeout=eff_timeout)
            status_code = response.status if response else 0

            if status_code >= 400:
                html = page.content()
                if self._looks_like_js_challenge(html):
                    if wait_selector:
                        try:
                            page.wait_for_selector(wait_selector, timeout=2500)
                        except Exception:
                            pass
                    else:
                        try:
                            page.wait_for_load_state("networkidle", timeout=2500)
                        except Exception:
                            pass
                    if latest_doc_status:
                        status_code = latest_doc_status[-1]
                    html = page.content()
                else:
                    return WebPageResult(
                        ok=False,
                        url=page.url or url,
                        html=html,
                        text="",
                        status_code=status_code,
                        fetcher_used="playwright",
                        duration_ms=int((time.monotonic() - start) * 1000),
                        error=f"HTTP {status_code} / empty page",
                    )
            else:
                selector_matched = False
                if wait_selector:
                    try:
                        selector_matched = page.locator(wait_selector).count() > 0
                    except Exception:
                        selector_matched = False
                    if not selector_matched:
                        try:
                            page.wait_for_selector(wait_selector, timeout=2500)
                            selector_matched = True
                        except Exception:
                            pass
                html = page.content()
                if (not selector_matched) or len(html) < 1000:
                    try:
                        page.wait_for_load_state("networkidle", timeout=1200)
                    except Exception:
                        pass
                    html = page.content()

            final_url = page.url or url
            duration_ms = int((time.monotonic() - start) * 1000)
            ok = bool(html and len(html) > 200 and (status_code == 0 or status_code < 400))
            text = (
                page.inner_text("body")
                if (ok or status_code < 400) and page.locator("body").count() > 0
                else ""
            )
            return WebPageResult(
                ok=ok,
                url=final_url,
                html=html,
                text=text,
                status_code=status_code,
                fetcher_used="playwright",
                duration_ms=duration_ms,
                error="" if ok else f"HTTP {status_code or 'unknown'} / empty page",
            )
        except Exception as exc:
            return WebPageResult(
                ok=False,
                url=url,
                fetcher_used="playwright",
                duration_ms=int((time.monotonic() - start) * 1000),
                error=f"Playwright error: {exc}",
            )
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass

    def fetch(
        self,
        url: str,
        *,
        wait_selector: str | None = None,
        block_media: bool = True,
        timeout_ms: int | None = None,
    ) -> WebPageResult:
        if not self.enabled:
            return WebPageResult(
                ok=False,
                url=url,
                fetcher_used="playwright",
                duration_ms=0,
                error="Playwright disabled by CLI flag (--skip-playwright)",
            )
        return (
            self._get_executor()
            .submit(
                self._fetch_sync,
                url,
                wait_selector=wait_selector,
                block_media=block_media,
                timeout_ms=timeout_ms,
            )
            .result()
        )

    def _close_sync(self) -> None:
        for obj_name in ("_context", "_browser", "_pw"):
            obj = getattr(self, obj_name, None)
            if obj is not None:
                try:
                    if obj_name == "_pw":
                        obj.stop()
                    else:
                        obj.close()
                except Exception:
                    pass
                setattr(self, obj_name, None)

    def close(self) -> None:
        with self._lock:
            executor = self._executor
            self._executor = None
        if executor is not None:
            try:
                executor.submit(self._close_sync).result()
            finally:
                executor.shutdown(wait=True)
        else:
            self._close_sync()
