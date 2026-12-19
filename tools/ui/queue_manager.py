from __future__ import annotations

import copy
import math
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse


def validate_http_url(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError("URL muss eine Zeichenkette sein.")
    cleaned = raw.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Ungültige URL: {raw!r}")
    return cleaned


def _normalize_item(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Jeder Warteschlangen-Eintrag muss ein Objekt sein.")

    episode = raw.get("episode")
    if isinstance(episode, bool) or not isinstance(episode, (int, type(None))):
        try:
            episode = int(episode)
        except (TypeError, ValueError):
            episode = None

    season_key = str(raw.get("seasonKey") or raw.get("season") or "")
    default_label = (
        "Filme" if season_key in {"0", "filme"} else (f"Staffel {season_key}" if season_key else "")
    )
    languages = raw.get("languages")

    return {
        "url": validate_http_url(raw.get("url")),
        "slug": str(raw.get("slug") or ""),
        "anime": str(raw.get("anime") or ""),
        "seasonKey": season_key,
        "seasonLabel": str(raw.get("seasonLabel") or default_label),
        "episode": episode,
        "title_de": str(raw.get("title_de") or ""),
        "title_en": str(raw.get("title_en") or ""),
        "languages": [str(x) for x in languages] if isinstance(languages, list) else [],
        "status": "pending",
        "progress": 0.0,
        "stage": "",
        "message": "",
        "error": "",
    }


def _interpret_result(result: Any) -> tuple[bool, str, str]:
    if isinstance(result, dict):
        if result.get("ok") is False:
            return True, "", str(result.get("error") or result.get("message") or "Fehler im Handler")
        return False, str(result.get("message") or "Verarbeitet"), ""
    if isinstance(result, str) and result.strip():
        return False, result.strip(), ""
    return False, "Verarbeitet", ""


class QueueManager:
    def __init__(
        self,
        handler: Callable[[str, dict[str, Any]], Any],
        settings_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._handler = handler
        self._settings_provider = settings_provider
        self._lock = threading.Lock()
        self._items: list[dict[str, Any]] = []
        self._running = False
        self._stop_requested = False

    def _snapshot(self) -> dict[str, Any]:
        counts = {"pending": 0, "running": 0, "done": 0, "error": 0}
        current = None
        for item in self._items:
            counts[item["status"]] += 1
            if item["status"] == "running" and current is None:
                current = item
        total = len(self._items)
        processed = counts["done"] + counts["error"]
        running_fraction = sum(
            max(0.0, min(100.0, float(it.get("progress") or 0.0))) / 100.0
            for it in self._items
            if it["status"] == "running"
        )
        return {
            "running": self._running,
            "stop_requested": self._stop_requested,
            "total": total,
            "pending": counts["pending"],
            "in_progress": counts["running"],
            "done": counts["done"],
            "error": counts["error"],
            "processed": processed,
            "progress_percent": min(100, round(((processed + running_fraction) / total) * 100)) if total else 0,
            "running_progress_percent": round((running_fraction / total) * 100, 1) if total else 0.0,
            "current_url": current["url"] if current else None,
            "current_item": copy.deepcopy(current) if current else None,
            "items": copy.deepcopy(self._items),
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot()

    def add_items(self, raw_items: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(raw_items, list):
            raise ValueError("Feld 'items' muss eine Liste von Objekten sein.")
        normalized = [_normalize_item(entry) for entry in raw_items]
        with self._lock:
            existing = {item["url"] for item in self._items}
            for item in normalized:
                if item["url"] not in existing:
                    existing.add(item["url"])
                    self._items.append(item)
            return self._snapshot()

    def remove_urls(self, urls: list[str]) -> dict[str, Any]:
        if not isinstance(urls, list) or not all(isinstance(u, str) for u in urls):
            raise ValueError("Feld 'urls' muss eine Liste von URL-Zeichenketten sein.")
        targets = {u.strip() for u in urls if u.strip()}
        with self._lock:
            self._items = [
                item for item in self._items if item["url"] not in targets or item["status"] == "running"
            ]
            return self._snapshot()

    def reorder(self, url: str, direction: str) -> dict[str, Any]:
        cleaned_url = validate_http_url(url)
        step = {"up": -1, "down": 1}.get((direction or "").strip().lower())
        if step is None:
            raise ValueError("Richtung muss 'up' oder 'down' sein.")

        with self._lock:
            idx = next((i for i, it in enumerate(self._items) if it["url"] == cleaned_url), None)
            if idx is None or self._items[idx]["status"] != "pending":
                return self._snapshot()

            indices = range(idx - 1, -1, -1) if step < 0 else range(idx + 1, len(self._items))
            neighbor = next((i for i in indices if self._items[i]["status"] == "pending"), None)
            if neighbor is not None:
                self._items[idx], self._items[neighbor] = self._items[neighbor], self._items[idx]
            return self._snapshot()

    def start(self) -> dict[str, Any]:
        with self._lock:
            if not self._running and any(it["status"] == "pending" for it in self._items):
                self._running = True
                self._stop_requested = False
                threading.Thread(
                    target=self._run_loop, name="aniworld-queue-worker", daemon=True
                ).start()
            return self._snapshot()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._running:
                self._stop_requested = True
            return self._snapshot()

    def update_progress(
        self,
        url: str,
        progress: float | None = None,
        message: str | None = None,
        *,
        stage: str | None = None,
    ) -> dict[str, Any]:
        cleaned_url = validate_http_url(url)
        clamped: float | None = None
        if progress is not None:
            if isinstance(progress, bool) or not isinstance(progress, (int, float)) or not math.isfinite(progress):
                raise ValueError("Fortschritt ('progress') muss eine Zahl zwischen 0 und 100 sein.")
            clamped = round(max(0.0, min(100.0, float(progress))), 1)

        with self._lock:
            current = next((it for it in self._items if it["url"] == cleaned_url), None)
            if current is not None and current["status"] == "running":
                if clamped is not None:
                    current["progress"] = clamped
                if message is not None:
                    current["message"] = str(message).strip()
                if stage is not None:
                    current["stage"] = str(stage).strip()
            return self._snapshot()

    def retry_failed(self) -> dict[str, Any]:
        with self._lock:
            for item in self._items:
                if item["status"] == "error":
                    item.update(status="pending", progress=0.0, stage="", error="", message="")
            return self._snapshot()

    def clear(self, scope: str = "all") -> dict[str, Any]:
        cleaned = (scope or "all").strip().lower()
        if cleaned not in {"all", "done"}:
            raise ValueError("Ungültiger Bereich (erwartet 'all' oder 'done').")
        keep_check = (lambda it: it["status"] != "done") if cleaned == "done" else (lambda it: it["status"] == "running")
        with self._lock:
            self._items = [item for item in self._items if keep_check(item)]
            return self._snapshot()

    def _run_loop(self) -> None:
        while True:
            with self._lock:
                target = None if self._stop_requested else next(
                    (it for it in self._items if it["status"] == "pending"), None
                )
                if target is None:
                    self._running = False
                    self._stop_requested = False
                    return
                target.update(status="running", progress=0.0, stage="", error="", message="")
                url = target["url"]
                item_snapshot = copy.deepcopy(target)

            if self._settings_provider is not None:
                item_snapshot["settings"] = copy.deepcopy(self._settings_provider())

            def _report(
                progress: float | None = None,
                message: str | None = None,
                *,
                stage: str | None = None,
            ) -> None:
                self.update_progress(url, progress=progress, message=message, stage=stage)

            item_snapshot["report_progress"] = _report

            try:
                is_error, message, error_msg = _interpret_result(self._handler(url, item_snapshot))
            except Exception as exc:
                is_error, message, error_msg = True, "", str(exc) or exc.__class__.__name__

            with self._lock:
                current = next((it for it in self._items if it["url"] == url), None)
                if current is not None:
                    if is_error:
                        current.update(status="error", stage="", message="", error=error_msg)
                    else:
                        current.update(status="done", progress=100.0, stage="", message=message, error="")
