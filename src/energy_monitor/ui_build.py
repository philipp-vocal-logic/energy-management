"""Build a configured static UI distribution directory (`dist/`) from web assets and TOML config."""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from energy_monitor.config import (
    _check_unknown_keys,
    _require_bool,
    _require_int,
    _require_positive_float,
    _require_str,
    parse_daemon_section,
    parse_system_config,
)
from energy_monitor.model import DaemonConfig, UiConfig

ALLOWED_UI_KEYS = frozenset(
    {
        "title",
        "api_base_url",
        "base_path",
        "poll_interval",
        "history_max_samples",
        "request_timeout_ms",
        "show_summary",
        "show_chart",
        "compact_cards",
        "window_seconds",
        "hidden_devices",
        "selected_series",
    }
)
ALLOWED_UI_ONLY_ROOT_KEYS = frozenset({"daemon", "ui"})
ASSET_URL_RE = re.compile(r"""((?:href|src)=["'])/(vendor/|css/|js/)""")


def _optional_str(raw: Mapping[str, Any], key: str, section: str, default: str) -> str:
    part = raw.get(key, default)
    if not isinstance(part, str):
        raise ValueError(f"'{section}.{key}' must be a string")
    return part.strip()


def _optional_str_list(raw: Mapping[str, Any], key: str, section: str) -> tuple[str, ...] | None:
    if key not in raw:
        return None
    part = raw[key]
    if not isinstance(part, list) or not all(
        isinstance(entry, str) and entry.strip() for entry in part
    ):
        raise ValueError(f"'{section}.{key}' must be a list of non-empty strings")
    return tuple(entry.strip() for entry in part)


def normalize_base_path(base_path: str) -> str:
    """Normalize a static asset base path to '/', './', or '/subpath/'."""
    cleaned = base_path.strip()
    if cleaned in {"", "/"}:
        return "/"
    if cleaned in {".", "./"}:
        return "./"
    return f"/{cleaned.strip('/')}/"


def parse_ui_section(raw_ui: Any, daemon: DaemonConfig) -> UiConfig:
    """Parse and validate an optional [ui] TOML table using daemon defaults."""
    if raw_ui is None:
        return UiConfig(
            poll_interval=daemon.poll_interval, history_max_samples=daemon.history_max_samples
        )
    if not isinstance(raw_ui, dict):
        raise ValueError("'[ui]' must be a table")
    _check_unknown_keys(raw_ui, ALLOWED_UI_KEYS, "ui")
    return UiConfig(
        title=_require_str(raw_ui, "title", "ui", default="Energy Monitor"),
        api_base_url=_optional_str(raw_ui, "api_base_url", "ui", default="").rstrip("/"),
        base_path=normalize_base_path(_require_str(raw_ui, "base_path", "ui", default="/")),
        poll_interval=_require_positive_float(raw_ui, "poll_interval", "ui", daemon.poll_interval),
        history_max_samples=_require_int(
            raw_ui, "history_max_samples", 10, 10_000, "ui", default=daemon.history_max_samples
        ),
        request_timeout_ms=_require_int(
            raw_ui, "request_timeout_ms", 250, 60_000, "ui", default=4000
        ),
        show_summary=_require_bool(raw_ui, "show_summary", "ui", default=True),
        show_chart=_require_bool(raw_ui, "show_chart", "ui", default=True),
        compact_cards=_require_bool(raw_ui, "compact_cards", "ui", default=False),
        window_seconds=_require_int(raw_ui, "window_seconds", 0, 86_400, "ui", default=3600),
        hidden_devices=_optional_str_list(raw_ui, "hidden_devices", "ui") or (),
        selected_series=_optional_str_list(raw_ui, "selected_series", "ui"),
    )


def parse_ui_toml(text: str) -> UiConfig:
    """Parse UI build configuration from either a full system TOML or a UI-only TOML."""
    parsed = tomllib.loads(text)
    if "devices" in parsed:
        system = parse_system_config(text)
        return parse_ui_section(parsed.get("ui"), system.daemon)
    _check_unknown_keys(parsed, ALLOWED_UI_ONLY_ROOT_KEYS, "root")
    daemon = parse_daemon_section(parsed.get("daemon"))
    return parse_ui_section(parsed.get("ui"), daemon)


def load_ui_build_config(path: Path) -> UiConfig:
    """Load and validate a UiConfig from a TOML file."""
    return parse_ui_toml(path.read_text(encoding="utf-8"))


def build_ui_payload(ui_config: UiConfig) -> dict[str, Any]:
    """Serialize public UI settings into the JSON structure consumed by the browser app."""
    return {
        "title": ui_config.title,
        "apiBaseUrl": ui_config.api_base_url.rstrip("/"),
        "basePath": normalize_base_path(ui_config.base_path),
        "pollInterval": ui_config.poll_interval,
        "historyMaxSamples": ui_config.history_max_samples,
        "requestTimeoutMs": ui_config.request_timeout_ms,
        "defaults": {
            "showSummary": ui_config.show_summary,
            "showChart": ui_config.show_chart,
            "compactCards": ui_config.compact_cards,
            "windowSeconds": ui_config.window_seconds,
            "hiddenDevices": list(ui_config.hidden_devices),
            "selectedSeries": (
                list(ui_config.selected_series) if ui_config.selected_series is not None else None
            ),
        },
    }


def render_dist_html(source_html: str, ui_config: UiConfig) -> str:
    """Inject configured title, buffer defaults, asset base path, and JSON config into HTML."""
    escaped_title = html.escape(ui_config.title)
    safe_json = json.dumps(build_ui_payload(ui_config), separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    rendered = re.sub(
        r"<title>.*?</title>", f"<title>{escaped_title}</title>", source_html, count=1
    )
    rendered = re.sub(
        r'(<h1 class="topbar-title">).*?(</h1>)',
        rf"\g<1>{escaped_title}\g<2>",
        rendered,
        count=1,
    )
    rendered = re.sub(
        r'(<input id="buffer-max-samples"[^>]*value=")\d+(")',
        rf"\g<1>{ui_config.history_max_samples}\g<2>",
        rendered,
        count=1,
    )
    rendered = re.sub(
        r"0 / \d+ samples buffered",
        f"0 / {ui_config.history_max_samples} samples buffered",
        rendered,
        count=1,
    )
    rendered = re.sub(
        r'(<script id="ui-config" type="application/json">).*?(</script>)',
        lambda m: f"{m.group(1)}{safe_json}{m.group(2)}",
        rendered,
        count=1,
        flags=re.DOTALL,
    )
    base_path = normalize_base_path(ui_config.base_path)
    if base_path != "/":
        rendered = ASSET_URL_RE.sub(rf"\1{base_path}\2", rendered)
    return rendered


def build_ui_dist(
    ui_config: UiConfig,
    output_dir: Path,
    source_dir: Path | None = None,
) -> Path:
    """Copy static web assets into output_dir and bake ui_config into HTML & JSON."""
    web_root = source_dir or (Path(__file__).resolve().parent / "web")
    index_src = web_root / "index.html"
    if not index_src.is_file():
        raise FileNotFoundError(f"missing web entry HTML: {index_src}")
    if output_dir.exists():
        shutil.rmtree(output_dir)
    shutil.copytree(web_root, output_dir)
    source_html = index_src.read_text(encoding="utf-8")
    (output_dir / "index.html").write_text(
        render_dist_html(source_html, ui_config), encoding="utf-8"
    )
    (output_dir / "ui-config.json").write_text(
        json.dumps(build_ui_payload(ui_config), indent=2) + "\n", encoding="utf-8"
    )
    return output_dir


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="energy-ui-build")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", "--dist", dest="output", type=Path, default=Path("dist"))
    parser.add_argument("--api-base-url")
    parser.add_argument("--base-path")
    parser.add_argument("--title")
    return parser


def _load_base_ui_config(config_path: Path | None) -> UiConfig:
    if config_path is not None:
        return load_ui_build_config(config_path)
    default_path = Path("config.toml")
    return load_ui_build_config(default_path) if default_path.is_file() else UiConfig()


def _resolve_ui_config(args: argparse.Namespace) -> UiConfig:
    cfg = _load_base_ui_config(args.config)
    overrides: dict[str, Any] = {}
    if args.api_base_url is not None:
        overrides["api_base_url"] = args.api_base_url.strip().rstrip("/")
    if args.base_path is not None:
        overrides["base_path"] = normalize_base_path(args.base_path)
    if args.title is not None:
        title = args.title.strip()
        if not title:
            raise ValueError("'--title' must be non-empty")
        overrides["title"] = title
    return replace(cfg, **overrides) if overrides else cfg


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for building a configured static Web UI distribution directory."""
    args = _build_parser().parse_args(argv)
    try:
        ui_config = _resolve_ui_config(args)
        built_dir = build_ui_dist(ui_config, args.output)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as failure:
        print(f"energy-ui-build [ERR_BUILD]: {failure}", file=sys.stderr)
        return 2
    print(f"Built UI dist in {built_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
