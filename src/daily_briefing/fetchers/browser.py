from __future__ import annotations

import time
from typing import Any

from .base import WebPageResult


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class PlaywrightBrowserManager:
    """Lazy-initialized headless Chromium manager for JS-rendered or anti-bot pages."""

    def __init__(self, *, enabled: bool = True, timeout_ms: int = 15000) -> None:
        self.enabled = enabled
        self.timeout_ms = timeout_ms
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._init_error: str | None = None

    def __enter__(self) -> PlaywrightBrowserManager:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _ensure_started(self) -> bool:
        if not self.enabled:
            self._init_error = "Playwright disabled by CLI flag (--skip-playwright)"
            return False
        if self._context is not None:
            return True
        if self._init_error is not None:
            return False
        try:
            import shutil
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            launch_args = [
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
            ]
            try:
                self._browser = self._pw.chromium.launch(headless=True, args=launch_args)
            except Exception:
                exe = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
                if not exe:
                    raise
                self._browser = self._pw.chromium.launch(
                    headless=True,
                    executable_path=exe,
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
            self.close()
            return False

    def fetch(
        self,
        url: str,
        *,
        wait_selector: str | None = None,
        block_media: bool = True,
    ) -> WebPageResult:
        start = time.monotonic()
        if not self._ensure_started():
            return WebPageResult(
                ok=False,
                url=url,
                fetcher_used="playwright",
                duration_ms=int((time.monotonic() - start) * 1000),
                error=self._init_error or "Playwright unavailable",
            )

        page = None
        try:
            page = self._context.new_page()
            page.set_default_timeout(self.timeout_ms)
            if block_media:
                page.route(
                    "**/*",
                    lambda route: route.abort()
                    if route.request.resource_type in {"image", "media", "font"}
                    else route.continue_(),
                )

            response = page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            status_code = response.status if response else 0

            if wait_selector:
                try:
                    page.wait_for_selector(wait_selector, timeout=8000)
                except Exception:
                    pass
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass

            html = page.content()
            text = page.inner_text("body") if page.locator("body").count() > 0 else ""
            duration_ms = int((time.monotonic() - start) * 1000)

            ok = bool(html and len(html) > 200 and (status_code == 0 or status_code < 400))
            return WebPageResult(
                ok=ok,
                url=page.url or url,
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

    def close(self) -> None:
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
