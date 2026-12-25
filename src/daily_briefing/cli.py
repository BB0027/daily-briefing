from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import load_config
from .storage import BriefingStorage


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    if not verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="daily-briefing",
        description="Config-driven daily briefing pipeline (SQLite + Playwright + LLM + Zero-JS HTML/SVG).",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    # run
    p_run = sub.add_parser("run", help="Fetch all sources, update SQLite DB, and render static HTML.")
    p_run.add_argument("--config", default="config/sources.yaml", help="Path to sources.yaml")
    p_run.add_argument("--date", default=None, help="Override briefing date (YYYY-MM-DD)")
    p_run.add_argument("--no-ai", action="store_true", help="Force deterministic rule mode without LLM calls")
    p_run.add_argument("--skip-playwright", action="store_true", help="Skip headless Chromium browser")
    p_run.add_argument("--only-markets", action="store_true", help="Only fetch financial/custom metrics")
    p_run.add_argument("--only-personnel", action="store_true", help="Only fetch personnel portals")
    p_run.add_argument("--print-stats", action="store_true", help="Also print SQLite database statistics JSON after run")

    # render
    p_render = sub.add_parser("render", help="Re-render HTML site from existing SQLite database.")
    p_render.add_argument("--config", default="config/sources.yaml", help="Path to sources.yaml")
    p_render.add_argument("--date", default=None, help="Target briefing date (YYYY-MM-DD)")

    # stats
    p_stats = sub.add_parser("stats", help="Print SQLite database statistics.")
    p_stats.add_argument("--config", default="config/sources.yaml", help="Path to sources.yaml")

    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    project_root = Path.cwd()
    config = load_config(config_path=args.config, project_root=project_root)

    if args.command == "run":
        from .pipeline import run_pipeline

        summary = run_pipeline(
            config,
            briefing_date=args.date,
            disable_ai=args.no_ai,
            skip_playwright=args.skip_playwright,
            only_markets=args.only_markets,
            only_personnel=args.only_personnel,
        )
        print(
            f"\nDone [{summary.briefing_date}] | "
            f"Metrics OK: {summary.metrics_ok} (Failed: {summary.metrics_failed}) | "
            f"New Personnel: {summary.new_personnel_events} | "
            f"Sources Healthy: {summary.ok_sources}/{summary.total_sources}\n"
            f"Rendered {len(summary.written_files)} HTML files into: {config.dist_dir}"
        )
        if args.print_stats:
            with BriefingStorage(config.db_path) as storage:
                print(json.dumps(storage.get_db_stats(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "render":
        from .renderer.html import render_static_site

        now_local = datetime.now(ZoneInfo(config.site.timezone))
        target_date = args.date or now_local.strftime("%Y-%m-%d")
        generated_at = now_local.strftime("%Y-%m-%d %H:%M:%S")
        with BriefingStorage(config.db_path) as storage:
            written = render_static_site(
                config,
                storage,
                briefing_date=target_date,
                generated_at=generated_at,
            )
        print(f"Rendered {len(written)} HTML files for {target_date} into {config.dist_dir}")
        return 0

    if args.command == "stats":
        with BriefingStorage(config.db_path) as storage:
            print(json.dumps(storage.get_db_stats(), ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
