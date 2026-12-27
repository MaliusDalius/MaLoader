"""Scriptable CLI subcommands and target resolution helpers for MaLoader."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlparse

from i18n import AppError, normalize_lang
from tools.ui.aniworld_client import AniworldClient

from .config import AppConfig
from .pipeline import EpisodePipeline
from .quality_probe import format_quality_report, probe_episode, probe_local_file
from .terminal_ui import TerminalStatusDisplay

_SERIES_PATH_RE = re.compile(r"^/anime/(?:stream/)?([a-zA-Z0-9._-]+)/?$")
_EPISODE_PATH_RE = re.compile(r"/(?:episode|film)-\d+(?:/|$)", re.IGNORECASE)
_SLUG_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def parse_episode_selection(spec: str | None, available_numbers: list[int]) -> list[int]:
    """Parse an episode filter such as ``'1,3-5'``, ``'5-'``, ``'-3'``, or ``'all'``.

    Preserves the order of ``available_numbers`` and deduplicates matches.
    """
    available_set = set(available_numbers)
    if spec is None:
        return list(dict.fromkeys(available_numbers))
    cleaned = spec.strip().lower()
    if not cleaned or cleaned in {"all", "*"}:
        return list(dict.fromkeys(available_numbers))

    selected: set[int] = set()
    for raw_part in cleaned.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            pieces = part.split("-")
            if len(pieces) != 2:
                raise ValueError(f"Invalid episode range: {part!r}")
            left, right = pieces[0].strip(), pieces[1].strip()
            if not left and not right:
                raise ValueError(f"Invalid episode range: {part!r}")
            try:
                start = int(left) if left else None
                end = int(right) if right else None
            except ValueError as exc:
                raise ValueError(f"Invalid episode range: {part!r}") from exc
            if start is not None and end is not None and start > end:
                raise ValueError(f"Reversed episode range: {part!r}")
            for num in available_numbers:
                if (start is None or num >= start) and (end is None or num <= end):
                    selected.add(num)
        else:
            try:
                num = int(part)
            except ValueError as exc:
                raise ValueError(f"Invalid episode number: {part!r}") from exc
            if num in available_set:
                selected.add(num)

    ordered: list[int] = []
    seen: set[int] = set()
    for num in available_numbers:
        if num in selected and num not in seen:
            seen.add(num)
            ordered.append(num)
    return ordered


def _classify_target(raw_target: str) -> tuple[str, str]:
    """Return ``('episode_url' | 'series_slug', value)`` for a CLI target string."""
    cleaned = (raw_target or "").strip()
    if not cleaned:
        raise ValueError("Empty download target.")
    parsed = urlparse(cleaned)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        if _EPISODE_PATH_RE.search(parsed.path or ""):
            return "episode_url", cleaned
        match = _SERIES_PATH_RE.match(parsed.path or "")
        if match and match.group(1) != "stream":
            return "series_slug", match.group(1)
        return "episode_url", cleaned
    if _SLUG_RE.fullmatch(cleaned):
        return "series_slug", cleaned
    raise ValueError(f"Unrecognized target (expected episode URL, series URL, or slug): {raw_target!r}")


def _available_season_keys(series: dict[str, Any]) -> list[str]:
    keys = [str(s) for s in (series.get("seasons") or [])]
    if series.get("has_movies"):
        keys.append(str(series.get("movies_season_key") or "filme"))
    return keys


def _season_label_for(key: str) -> str:
    lower = key.strip().lower()
    if lower in {"0", "filme", "movies"}:
        return "Movies"
    if lower.isdigit():
        return f"Season {int(lower)}"
    return key


def _season_item_dicts(
    series: dict[str, Any],
    season_data: dict[str, Any],
    season_key: str,
    episodes_spec: str | None,
) -> list[dict[str, Any]]:
    episodes = season_data.get("episodes") or []
    available_nums = [
        int(ep["number"])
        for ep in episodes
        if isinstance(ep, dict) and ep.get("number") is not None
    ]
    wanted = set(parse_episode_selection(episodes_spec, available_nums))
    label = str(season_data.get("label") or _season_label_for(season_key))
    items: list[dict[str, Any]] = []
    for ep in episodes:
        if not isinstance(ep, dict):
            continue
        num = ep.get("number")
        if num is None or int(num) not in wanted:
            continue
        langs = ep.get("languages") or []
        lang_codes = [
            str(entry.get("code")) if isinstance(entry, dict) else str(entry)
            for entry in langs
            if (isinstance(entry, dict) and entry.get("code")) or isinstance(entry, str)
        ]
        items.append(
            {
                "url": str(ep.get("url") or ""),
                "slug": str(series.get("slug") or ""),
                "anime": str(series.get("title") or series.get("slug") or ""),
                "seasonKey": str(season_key),
                "seasonLabel": label,
                "episode": int(num),
                "title_de": str(ep.get("title_de") or ""),
                "title_en": str(ep.get("title_en") or ""),
                "languages": lang_codes,
            }
        )
    return items


def resolve_download_targets(
    targets: list[str],
    *,
    client: AniworldClient,
    base_url: str,
    season: str | None = None,
    episodes_spec: str | None = None,
    all_seasons: bool = False,
) -> list[dict[str, Any]]:
    """Resolve URLs or anime slugs into normalized episode queue item dicts."""
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for raw_target in targets:
        kind, value = _classify_target(raw_target)
        if kind == "episode_url":
            if value not in seen_urls:
                seen_urls.add(value)
                items.append(
                    {
                        "url": value,
                        "slug": "",
                        "anime": "",
                        "seasonKey": "",
                        "seasonLabel": "",
                        "episode": None,
                        "title_de": "",
                        "title_en": "",
                        "languages": [],
                    }
                )
            continue

        series = client.get_series(value, base_url=base_url)
        available_seasons = _available_season_keys(series)
        if all_seasons or (season and season.strip().lower() in {"all", "*"}):
            chosen_seasons = available_seasons
        elif season:
            chosen_seasons = []
            for part in season.split(","):
                tok = part.strip().lower()
                if not tok:
                    continue
                if tok in {"movies", "film", "filme", "0"} and series.get("has_movies"):
                    mapped = str(series.get("movies_season_key") or "filme")
                    if mapped not in chosen_seasons:
                        chosen_seasons.append(mapped)
                elif tok not in chosen_seasons:
                    chosen_seasons.append(tok)
        else:
            default_key = str(
                series.get("initial_season_key")
                or (available_seasons[0] if available_seasons else "1")
            )
            chosen_seasons = [default_key]

        for s_key in chosen_seasons:
            if (
                series.get("initial_season")
                and str(series.get("initial_season_key") or "") == s_key
            ):
                season_data = series["initial_season"]
            else:
                season_data = client.get_season(value, s_key, base_url=base_url)
            for item in _season_item_dicts(series, season_data, s_key, episodes_spec):
                url = item["url"]
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    items.append(item)

    return items


def cmd_search(
    args: argparse.Namespace,
    config: AppConfig,
    *,
    client: AniworldClient | None = None,
    out: TextIO | None = None,
) -> int:
    """Search the catalog and print matching titles (or JSON with --json)."""
    stream = out if out is not None else sys.stdout
    active_client = client or AniworldClient(default_base_url=config.base_url)
    try:
        data = active_client.search(args.query, base_url=config.base_url)
    except (AppError, ValueError) as exc:
        stream.write(f"Error: {exc}\n")
        return 1

    if getattr(args, "json", False):
        stream.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        return 0

    results = data.get("results") or []
    if not results:
        stream.write(f"No results found for {args.query!r}.\n")
        return 0

    stream.write(f"Search results for {args.query!r} ({len(results)}):\n")
    for idx, entry in enumerate(results, start=1):
        title = str(entry.get("title") or entry.get("slug") or "")
        slug = str(entry.get("slug") or "")
        year = str(entry.get("year") or "").strip()
        year_part = f" ({year})" if year else ""
        stream.write(f"  {idx:>2}. {title}{year_part}  [{slug}]\n")
    return 0


def cmd_info(
    args: argparse.Namespace,
    config: AppConfig,
    *,
    client: AniworldClient | None = None,
    out: TextIO | None = None,
) -> int:
    """Display series metadata, seasons, and episodes (or JSON with --json)."""
    stream = out if out is not None else sys.stdout
    active_client = client or AniworldClient(default_base_url=config.base_url)
    try:
        _kind, slug = _classify_target(args.target)
        series = active_client.get_series(slug, base_url=config.base_url)
        season_data: dict[str, Any] | None = None
        req_season = getattr(args, "season", None)
        if req_season:
            season_data = active_client.get_season(slug, str(req_season), base_url=config.base_url)
        elif isinstance(series.get("initial_season"), dict):
            season_data = series["initial_season"]
    except (AppError, ValueError) as exc:
        stream.write(f"Error: {exc}\n")
        return 1

    if getattr(args, "json", False):
        payload: dict[str, Any] = {"series": series}
        if season_data is not None:
            payload["season"] = season_data
        stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0

    title = str(series.get("title") or series.get("slug") or "")
    years = str(series.get("years") or "").strip()
    genres = ", ".join(series.get("genres") or [])
    seasons = _available_season_keys(series)

    stream.write(f"{title} [{series.get('slug', '')}]\n")
    if years:
        stream.write(f"  Years:   {years}\n")
    if genres:
        stream.write(f"  Genres:  {genres}\n")
    if seasons:
        labels = ", ".join(_season_label_for(k) for k in seasons)
        stream.write(f"  Seasons: {labels}\n")

    if season_data is not None:
        episodes = season_data.get("episodes") or []
        label = str(season_data.get("label") or _season_label_for(str(season_data.get("season") or "")))
        stream.write(f"\n{label} ({len(episodes)}):\n")
        for ep in episodes:
            num = ep.get("number")
            ep_title = str(ep.get("title_de") or ep.get("title_en") or "").strip()
            langs = ", ".join(
                str(l.get("label") or l.get("code"))
                for l in (ep.get("languages") or [])
                if isinstance(l, dict)
            )
            title_part = f" — {ep_title}" if ep_title else ""
            lang_part = f" [{langs}]" if langs else ""
            stream.write(f"  E{int(num):02d}{title_part}{lang_part}\n")
    return 0


def cmd_download(
    args: argparse.Namespace,
    config: AppConfig,
    *,
    client: AniworldClient | None = None,
    pipeline: EpisodePipeline | None = None,
    display: TerminalStatusDisplay | None = None,
    out: TextIO | None = None,
) -> int:
    """Download one or more episode URLs, series URLs, or anime slugs sequentially."""
    stream = out if out is not None else sys.stdout
    active_client = client or AniworldClient(default_base_url=config.base_url)
    quiet = bool(getattr(args, "quiet", False))
    active_display = display if display is not None else TerminalStatusDisplay(stream=stream, enabled=not quiet)
    active_pipeline = pipeline or EpisodePipeline(config, terminal_display=active_display)
    if pipeline is not None and display is not None:
        active_pipeline.set_terminal_display(active_display)

    try:
        items = resolve_download_targets(
            list(args.targets),
            client=active_client,
            base_url=config.base_url,
            season=getattr(args, "season", None),
            episodes_spec=getattr(args, "episodes", None),
            all_seasons=bool(getattr(args, "all_seasons", False)),
        )
    except (AppError, ValueError) as exc:
        stream.write(f"Error: {exc}\n")
        return 1

    if not items:
        stream.write("No matching episodes found.\n")
        return 1

    lang = normalize_lang(getattr(args, "lang", None))
    total = len(items)
    done = 0
    failed = 0
    interrupted = False

    try:
        for idx, item in enumerate(items, start=1):
            run_item = dict(item)
            run_item["queue_index"] = idx
            run_item["queue_total"] = total
            run_item["lang"] = lang
            result = active_pipeline.process_episode(run_item["url"], run_item)
            if isinstance(result, dict) and result.get("ok"):
                done += 1
            else:
                failed += 1
    except KeyboardInterrupt:
        interrupted = True
        active_display.clear_line()
        stream.write("Download interrupted by user.\n")

    stream.write(f"Done: {done}/{total}, Failed: {failed}\n")
    if interrupted:
        return 130
    return 0 if failed == 0 else 1


def cmd_merge(
    args: argparse.Namespace,
    config: AppConfig,
    *,
    pipeline: EpisodePipeline | None = None,
    out: TextIO | None = None,
) -> int:
    """Merge video, audio, or subtitle files via EpisodePipeline.merge_job."""
    stream = out if out is not None else sys.stdout
    active_pipeline = pipeline or EpisodePipeline(config)

    input_paths: list[str] = list(args.inputs)
    langs: list[str] = list(getattr(args, "lang", None) or [])
    titles: list[str] = list(getattr(args, "title", None) or [])
    default_index = int(getattr(args, "default_index", 1) or 1)

    job_inputs: list[dict[str, Any]] = []
    for idx, raw_path in enumerate(input_paths):
        job_inputs.append(
            {
                "path": raw_path,
                "language": langs[idx] if idx < len(langs) else "und",
                "title": titles[idx] if idx < len(titles) else "",
                "default": (idx + 1) == default_index,
            }
        )

    backend_override = getattr(args, "backend", None) or config.merger_backend
    job: dict[str, Any] = {
        "output_path": str(Path(args.output)),
        "inputs": job_inputs,
        "backend": backend_override,
        "overwrite": not bool(getattr(args, "no_overwrite", False)),
        "delete_sources": bool(getattr(args, "delete_sources", False)),
        "settings": config.to_ui_settings(),
        "lang": normalize_lang(getattr(args, "ui_lang", None)),
    }

    try:
        result = active_pipeline.merge_job(job)
    except (AppError, ValueError, RuntimeError) as exc:
        stream.write(f"Error: {exc}\n")
        return 1

    stream.write(f"{result.get('message') or result.get('output_path')}\n")
    return 0 if result.get("ok", True) else 1


def cmd_probe(
    args: argparse.Namespace,
    config: AppConfig,
    *,
    client: AniworldClient | None = None,
    out: TextIO | None = None,
) -> int:
    """Inspect real video/audio resolution and codec quality for an episode, series, or local file."""
    stream = out if out is not None else sys.stdout
    raw_target = str(args.target).strip()
    lang = normalize_lang(getattr(args, "lang", None))
    as_json = bool(getattr(args, "json", False))

    try:
        candidate = Path(raw_target)
        if candidate.is_file():
            report = probe_local_file(candidate)
            if as_json:
                stream.write(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n")
            else:
                stream.write(format_quality_report(report) + "\n")
            return 0

        active_client = client or AniworldClient(default_base_url=config.base_url)
        kind, _ = _classify_target(raw_target)
        ep_spec = getattr(args, "episodes", None)
        if kind == "series_slug" and not ep_spec:
            ep_spec = "1"
        items = resolve_download_targets(
            [raw_target],
            client=active_client,
            base_url=config.base_url,
            season=getattr(args, "season", None),
            episodes_spec=ep_spec,
        )
        if not items:
            stream.write("No matching episodes found.\n")
            return 1

        all_langs = not bool(getattr(args, "preferred_only", False))
        reports = [
            probe_episode(item["url"], config, all_languages=all_langs, lang=lang)
            for item in items
        ]
    except (AppError, ValueError, RuntimeError) as exc:
        stream.write(f"Error: {exc}\n")
        return 1

    if as_json:
        payload = reports[0].to_dict() if len(reports) == 1 else [r.to_dict() for r in reports]
        stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    else:
        for idx, rep in enumerate(reports):
            if idx > 0:
                stream.write("\n")
            stream.write(format_quality_report(rep) + "\n")

    return 0 if any(v.video is not None and not v.error for r in reports for v in r.variants) else 1
