"""Interactive zero-dependency Terminal UI (TUI) for MaLoader."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any, TextIO

from i18n import AppError, normalize_lang
from tools.ui.aniworld_client import AniworldClient

from .cli import parse_episode_selection, resolve_download_targets
from .config import AppConfig
from .pipeline import EpisodePipeline
from .quality_probe import format_quality_report, probe_episode, probe_local_file
from .terminal_ui import TerminalStatusDisplay, format_episode_label


class MaLoaderTUI:
    """Menu-driven interactive terminal interface wrapping all MaLoader tools."""

    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        client: AniworldClient | None = None,
        pipeline: EpisodePipeline | None = None,
        display: TerminalStatusDisplay | None = None,
        input_fn: Callable[[str], str] = input,
        out: TextIO | None = None,
        lang: str = "en",
        web_launcher: Callable[[EpisodePipeline], int] | None = None,
    ) -> None:
        self._out: TextIO = out if out is not None else sys.stdout
        self._input = input_fn
        self._lang = normalize_lang(lang)
        self._web_launcher = web_launcher
        self._display = display or TerminalStatusDisplay(stream=self._out)
        self._pipeline = pipeline or EpisodePipeline(config, terminal_display=self._display)
        if pipeline is not None and display is not None:
            self._pipeline.set_terminal_display(display)
        self._client = client or AniworldClient(default_base_url=self._pipeline.config.base_url)
        self._queue: list[dict[str, Any]] = []

    def _print(self, text: str = "") -> None:
        self._out.write(f"{text}\n")
        self._out.flush()

    def _prompt(self, prompt_text: str) -> str:
        self._out.write(prompt_text)
        self._out.flush()
        return self._input("").strip()

    def _add_to_queue(self, items: list[dict[str, Any]]) -> int:
        existing = {entry["url"] for entry in self._queue}
        added = 0
        for item in items:
            url = str(item.get("url") or "").strip()
            if not url or url in existing:
                continue
            existing.add(url)
            entry = dict(item)
            entry["status"] = "pending"
            entry["message"] = ""
            entry["error"] = ""
            self._queue.append(entry)
            added += 1
        return added

    def _menu_search_browse(self) -> None:
        self._print("\n--- Search / Browse Anime ---")
        self._print("  [1] Search by title")
        self._print("  [2] Browse popular")
        self._print("  [3] Browse new")
        self._print("  [0] Back")
        mode = self._prompt("Choice: ")
        if mode in {"0", ""}:
            return

        try:
            if mode == "1":
                query = self._prompt("Search query: ")
                if not query:
                    return
                data = self._client.search(query, base_url=self._pipeline.config.base_url)
            elif mode == "2":
                data = self._client.get_browse("popular", base_url=self._pipeline.config.base_url)
            elif mode == "3":
                data = self._client.get_browse("new", base_url=self._pipeline.config.base_url)
            else:
                self._print("Invalid choice.")
                return
        except (AppError, ValueError) as exc:
            self._print(f"Error: {exc}")
            return

        results = (data.get("results") or [])[:25]
        if not results:
            self._print("No results found.")
            return

        self._print("")
        for idx, entry in enumerate(results, start=1):
            title = str(entry.get("title") or entry.get("slug") or "")
            year = str(entry.get("year") or "").strip()
            year_part = f" ({year})" if year else ""
            self._print(f"  [{idx}] {title}{year_part} [{entry.get('slug', '')}]")

        pick_raw = self._prompt("Select anime # (or blank to cancel): ")
        if not pick_raw:
            return
        try:
            pick_idx = int(pick_raw)
        except ValueError:
            self._print("Invalid selection.")
            return
        if not (1 <= pick_idx <= len(results)):
            self._print("Selection out of range.")
            return

        slug = str(results[pick_idx - 1].get("slug") or "")
        try:
            series = self._client.get_series(slug, base_url=self._pipeline.config.base_url)
        except (AppError, ValueError) as exc:
            self._print(f"Error: {exc}")
            return

        seasons = [str(s) for s in (series.get("seasons") or [])]
        if series.get("has_movies"):
            seasons.append(str(series.get("movies_season_key") or "filme"))

        self._print(f"\n{series.get('title') or slug}")
        if not seasons:
            self._print("No seasons found.")
            return
        self._print(f"Available seasons: {', '.join(seasons)} (or 'all')")
        season_choice = self._prompt("Season: ")
        if not season_choice:
            return

        all_seasons = season_choice.lower() in {"all", "*"}
        selected_season = None if all_seasons else season_choice
        ep_spec: str | None = None
        if not all_seasons and "," not in season_choice:
            try:
                if (
                    series.get("initial_season")
                    and str(series.get("initial_season_key") or "") == season_choice
                ):
                    s_data = series["initial_season"]
                else:
                    s_data = self._client.get_season(slug, season_choice, base_url=self._pipeline.config.base_url)
                ep_nums = [
                    int(ep["number"])
                    for ep in (s_data.get("episodes") or [])
                    if isinstance(ep, dict) and ep.get("number") is not None
                ]
                self._print(f"Available episodes: {len(ep_nums)} ({min(ep_nums)}-{max(ep_nums)})" if ep_nums else "No episodes.")
            except (AppError, ValueError) as exc:
                self._print(f"Error: {exc}")
                return
            ep_spec = self._prompt("Episodes (e.g. '1,3-5' or 'all') [all]: ") or "all"
            try:
                parse_episode_selection(ep_spec, ep_nums)
            except ValueError as exc:
                self._print(f"Error: {exc}")
                return

        try:
            items = resolve_download_targets(
                [slug],
                client=self._client,
                base_url=self._pipeline.config.base_url,
                season=selected_season,
                episodes_spec=ep_spec,
                all_seasons=all_seasons,
            )
        except (AppError, ValueError) as exc:
            self._print(f"Error: {exc}")
            return

        added = self._add_to_queue(items)
        self._print(f"Added {added} episode(s) to queue (total: {len(self._queue)}).")

    def _menu_add_urls(self) -> None:
        self._print("\n--- Add Episode URL(s) ---")
        raw = self._prompt("URL(s) separated by comma or space: ")
        if not raw:
            return
        tokens = [tok.strip() for tok in raw.replace(",", " ").split() if tok.strip()]
        try:
            items = resolve_download_targets(
                tokens,
                client=self._client,
                base_url=self._pipeline.config.base_url,
            )
        except (AppError, ValueError) as exc:
            self._print(f"Error: {exc}")
            return
        added = self._add_to_queue(items)
        self._print(f"Added {added} episode(s) to queue (total: {len(self._queue)}).")

    def _run_pending_queue(self) -> None:
        pending_indices = [i for i, e in enumerate(self._queue) if e["status"] == "pending"]
        if not pending_indices:
            self._print("No pending episodes in queue.")
            return

        total = len(pending_indices)
        done = 0
        failed = 0
        try:
            for pos, q_idx in enumerate(pending_indices, start=1):
                entry = self._queue[q_idx]
                run_item = dict(entry)
                run_item["queue_index"] = pos
                run_item["queue_total"] = total
                run_item["lang"] = self._lang
                result = self._pipeline.process_episode(entry["url"], run_item)
                if isinstance(result, dict) and result.get("ok"):
                    entry["status"] = "done"
                    entry["message"] = str(result.get("message") or "Done")
                    entry["error"] = ""
                    done += 1
                else:
                    entry["status"] = "error"
                    entry["message"] = ""
                    entry["error"] = str((result or {}).get("error") or "Error")
                    failed += 1
        except KeyboardInterrupt:
            self._display.clear_line()
            self._print("Queue interrupted by user.")

        self._print(f"Queue summary — Done: {done}/{total}, Failed: {failed}")

    def _menu_queue(self) -> None:
        while True:
            self._print(f"\n--- Queue ({len(self._queue)} item(s)) ---")
            if not self._queue:
                self._print("  (empty)")
            else:
                for idx, entry in enumerate(self._queue, start=1):
                    label = format_episode_label(entry["url"], entry)
                    status = entry["status"].upper()
                    note = entry.get("error") or entry.get("message") or ""
                    note_part = f" — {note}" if note else ""
                    self._print(f"  [{idx}] [{status:<7}] {label}{note_part}")

            self._print("Actions: [s] start  [r] retry failed  [d] delete #  [c] clear done  [x] clear all  [0] back")
            action = self._prompt("Action: ").lower()
            if action in {"0", ""}:
                return
            if action == "s":
                self._run_pending_queue()
            elif action == "r":
                count = 0
                for entry in self._queue:
                    if entry["status"] == "error":
                        entry["status"] = "pending"
                        entry["error"] = ""
                        count += 1
                self._print(f"Re-queued {count} failed item(s).")
            elif action == "d":
                raw_idx = self._prompt("Delete item #: ")
                try:
                    del_idx = int(raw_idx)
                    if 1 <= del_idx <= len(self._queue):
                        removed = self._queue.pop(del_idx - 1)
                        self._print(f"Removed: {format_episode_label(removed['url'], removed)}")
                    else:
                        self._print("Index out of range.")
                except ValueError:
                    self._print("Invalid index.")
            elif action == "c":
                self._queue = [e for e in self._queue if e["status"] != "done"]
                self._print("Cleared completed items.")
            elif action == "x":
                self._queue.clear()
                self._print("Queue cleared.")
            else:
                self._print("Unknown action.")

    def _menu_merger(self) -> None:
        self._print("\n--- MKV Merger ---")
        output_path = self._prompt("Output MKV path: ")
        if not output_path:
            return
        inputs: list[dict[str, Any]] = []
        while True:
            path = self._prompt(f"Input file #{len(inputs) + 1} (blank to finish): ")
            if not path:
                break
            language = self._prompt("  Language (e.g. ger, eng, jpn) [und]: ") or "und"
            title = self._prompt("  Track title (optional): ")
            default_raw = self._prompt("  Default track? (y/n) [n]: ").lower()
            inputs.append(
                {
                    "path": path,
                    "language": language,
                    "title": title,
                    "default": default_raw in {"y", "yes", "j", "ja"},
                }
            )
        if not inputs:
            self._print("No input files provided.")
            return

        cfg = self._pipeline.config
        backend = self._prompt(f"Backend (auto/mkvmerge/ffmpeg) [{cfg.merger_backend}]: ").lower() or cfg.merger_backend
        overwrite = self._prompt("Overwrite output? (y/n) [y]: ").lower() not in {"n", "no"}
        delete_sources = self._prompt("Delete source files after merge? (y/n) [n]: ").lower() in {"y", "yes", "j", "ja"}

        job: dict[str, Any] = {
            "output_path": output_path,
            "inputs": inputs,
            "backend": backend,
            "overwrite": overwrite,
            "delete_sources": delete_sources,
            "settings": cfg.to_ui_settings(),
            "lang": self._lang,
        }
        try:
            res = self._pipeline.merge_job(job)
            self._print(str(res.get("message") or res.get("output_path")))
        except (AppError, ValueError, RuntimeError) as exc:
            self._print(f"Error: {exc}")

    def _menu_settings(self) -> None:
        from .main import check_preflight

        while True:
            cfg = self._pipeline.config
            self._print("\n--- Settings & System Check ---")
            self._print(check_preflight(cfg)["report"])
            self._print("")
            editable: list[tuple[str, str, Any]] = [
                ("1", "download_dir", cfg.download_dir),
                ("2", "organize_folders", cfg.organize_folders),
                ("3", "preferred_languages", ",".join(cfg.preferred_languages)),
                ("4", "download_all_languages", cfg.download_all_languages),
                ("5", "merge_languages", cfg.merge_languages),
                ("6", "deduplicate_audio_languages", cfg.deduplicate_audio_languages),
                ("7", "downloader_backend", cfg.downloader_backend),
                ("8", "merger_backend", cfg.merger_backend),
                ("9", "overwrite", cfg.overwrite),
                ("10", "keep_temp_files", cfg.keep_temp_files),
                ("11", "extractor_timeout", cfg.extractor_timeout),
                ("12", "extractor_headless", cfg.extractor_headless),
            ]
            for num, key, val in editable:
                self._print(f"  [{num:>2}] {key} = {val}")
            self._print("  [ 0] Back")

            choice = self._prompt("Edit setting # (0 to go back): ")
            if choice in {"0", ""}:
                return
            match = next((row for row in editable if row[0] == choice), None)
            if match is None:
                self._print("Invalid choice.")
                continue
            _, key, current_val = match
            new_raw = self._prompt(f"New value for {key} [{current_val}]: ")
            if not new_raw:
                continue

            payload: dict[str, Any]
            if isinstance(current_val, bool):
                payload = {key: new_raw.lower() in {"1", "true", "yes", "y", "on", "j", "ja"}}
            elif key == "preferred_languages":
                langs = [p.strip().lower() for p in new_raw.split(",") if p.strip()]
                if not langs:
                    self._print("At least one language is required.")
                    continue
                payload = {key: langs}
            elif key == "extractor_timeout":
                try:
                    payload = {key: float(new_raw)}
                except ValueError:
                    self._print("Invalid number.")
                    continue
            else:
                payload = {key: new_raw}

            try:
                self._pipeline.update_from_ui_settings(payload)
                self._print(f"Updated {key}.")
            except Exception as exc:
                self._print(f"Error: {exc}")

    def _menu_probe(self) -> None:
        self._print("\n--- Inspect Quality ---")
        target = self._prompt("Episode URL, anime slug, or local file path: ")
        if not target:
            return
        try:
            from pathlib import Path

            cand = Path(target)
            if cand.is_file():
                report = probe_local_file(cand)
            else:
                items = resolve_download_targets(
                    [target],
                    client=self._client,
                    base_url=self._pipeline.config.base_url,
                    episodes_spec="1",
                )
                if not items:
                    self._print("No matching episode found.")
                    return
                report = probe_episode(
                    items[0]["url"],
                    self._pipeline.config,
                    all_languages=True,
                    lang=self._lang,
                )
            self._print(format_quality_report(report))
        except (AppError, ValueError, RuntimeError) as exc:
            self._print(f"Error: {exc}")

    def run(self) -> int:
        """Start the interactive TUI loop."""
        self._print("=== MaLoader Interactive TUI ===")
        try:
            while True:
                pending = sum(1 for e in self._queue if e["status"] == "pending")
                self._print("\nMain Menu:")
                self._print("  [1] Search / Browse Anime")
                self._print("  [2] Add Episode URL(s)")
                self._print(f"  [3] Queue & Start Downloads ({pending} pending / {len(self._queue)} total)")
                self._print("  [4] MKV Merger")
                self._print("  [5] Settings & System Check")
                self._print("  [6] Inspect Quality (Episode / Anime / File)")
                self._print("  [7] Start Web UI")
                self._print("  [0] Exit")

                choice = self._prompt("Select option: ")
                if choice == "1":
                    self._menu_search_browse()
                elif choice == "2":
                    self._menu_add_urls()
                elif choice == "3":
                    self._menu_queue()
                elif choice == "4":
                    self._menu_merger()
                elif choice == "5":
                    self._menu_settings()
                elif choice == "6":
                    self._menu_probe()
                elif choice == "7":
                    if self._web_launcher is not None:
                        return int(self._web_launcher(self._pipeline))
                    self._print("Web UI launcher is not configured.")
                elif choice == "0":
                    self._print("Goodbye.")
                    return 0
                else:
                    self._print("Invalid option.")
        except (EOFError, KeyboardInterrupt):
            self._display.clear_line()
            self._print("\nExiting.")
            return 0


def run_tui(
    config: AppConfig | None = None,
    *,
    client: AniworldClient | None = None,
    pipeline: EpisodePipeline | None = None,
    display: TerminalStatusDisplay | None = None,
    input_fn: Callable[[str], str] = input,
    out: TextIO | None = None,
    lang: str = "en",
    web_launcher: Callable[[EpisodePipeline], int] | None = None,
) -> int:
    """Convenience entry point to launch the interactive MaLoader TUI."""
    return MaLoaderTUI(
        config=config,
        client=client,
        pipeline=pipeline,
        display=display,
        input_fn=input_fn,
        out=out,
        lang=lang,
        web_launcher=web_launcher,
    ).run()
