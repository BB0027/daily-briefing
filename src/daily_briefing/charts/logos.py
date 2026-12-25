from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=256)
def load_logo_data_uri(series_id: str, project_root: Path) -> str:
    """Load a local PNG/SVG brand logo under assets/logos/ as an inline data URI."""
    logos_dir = project_root / "assets" / "logos"
    for ext, mime in (("png", "image/png"), ("svg", "image/svg+xml"), ("webp", "image/webp")):
        candidate = logos_dir / f"{series_id}.{ext}"
        if candidate.is_file():
            raw = candidate.read_bytes()
            if raw:
                b64 = base64.b64encode(raw).decode("ascii")
                return f"data:{mime};base64,{b64}"
    return ""
