"""Thread-safe, strictly sequential single-worker queue for episode URLs."""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse


def validate_http_url(raw: Any) -> str:
    """Validate that raw is a non-empty http:// or https:// URL string."""
    if not isinstance(raw, str):
        raise ValueError("URL muss eine Zeichenkette sein.")
    cleaned = raw.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Ungültige URL: {raw!r}")
    return cleaned


def _normalize_queue_item(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Jeder Warteschlangen-Eintrag muss ein Objekt sein.")
    url = validate_http_url(raw.get("url"))

    languages = raw.get("languages")
    if not isinstance(languages, list):
        languages = []

    episode = raw.get("episode")
    if isinstance(episode, bool) or not isinstance(episode, (int, type(None))):
        try:
            episode = int(episode)
        except (TypeError, ValueError):
            episode = None

    season_key = str(raw.get("seasonKey") or raw.get("season") or "")
    season_label = str(
        raw.get("seasonLabel")
        or ("Filme" if season_key in {"0", "filme"} else (f"Staffel {season_key}" if season_key else ""))
    )

    return {
        "url": url,
        "slug": str(raw.get("slug") or ""),
        "anime": str(raw.get("anime") or ""),
        "seasonKey": season_key,
        "seasonLabel": season_label,
        "episode": episode,
        "title_de": str(raw.get("title_de") or ""),
        "title_en": str(raw.get("title_en") or ""),
        "languages": [str(x) for x in languages],
        "status": "pending",
        "message": "",
        "error": "",
    }


class QueueManager:
    """Processes queued episode URLs strictly one at a time in a single worker thread."""

    def __init__(self, handler: Callable[[str, dict[str, Any]], Any]) -> None:
        self._handler = handler
        self._lock = threading.Lock()
        self._items: list[dict[str, Any]] = []
        self._running = False
        self._stop_requested = False
        self._worker: threading.Thread | None = None

    def _snapshot_unlocked(self) -> dict[str, Any]:
        total = len(self._items)
        pending = sum(1 for i in self._items if i["status"] == "pending")
        in_progress = sum(1 for i in self._items if i["status"] == "running")
        done = sum(1 for i in self._items if i["status"] == "done")
        error = sum(1 for i in self._items if i["status"] == "error")
        processed = done + error
        progress_percent = round((processed / total) * 100) if total > 0 else 0

        current_item = next((i for i in self._items if i["status"] == "running"), None)
        return {
            "running": self._running,
            "stop_requested": self._stop_requested,
            "total": total,
            "pending": pending,
            "in_progress": in_progress,
            "done": done,
            "error": error,
            "processed": processed,
            "progress_percent": progress_percent,
            "current_url": current_item["url"] if current_item else None,
            "current_item": copy.deepcopy(current_item) if current_item else None,
            "items": copy.deepcopy(self._items),
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_unlocked()

    def add_items(self, raw_items: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(raw_items, list):
            raise ValueError("Feld 'items' muss eine Liste von Objekten sein.")
        normalized = [_normalize_queue_item(entry) for entry in raw_items]

        with self._lock:
            existing = {item["url"] for item in self._items}
            for item in normalized:
                if item["url"] in existing:
                    continue
                existing.add(item["url"])
                self._items.append(item)
            return self._snapshot_unlocked()

    def remove_urls(self, urls: list[str]) -> dict[str, Any]:
        if not isinstance(urls, list) or not all(isinstance(u, str) for u in urls):
            raise ValueError("Feld 'urls' muss eine Liste von URL-Zeichenketten sein.")
        target = {u.strip() for u in urls if u.strip()}
        with self._lock:
            self._items = [
                item
                for item in self._items
                if item["url"] not in target or item["status"] == "running"
            ]
            return self._snapshot_unlocked()

    def reorder(self, url: str, direction: str) -> dict[str, Any]:
        cleaned_url = validate_http_url(url)
        dir_clean = (direction or "").strip().lower()
        if dir_clean not in {"up", "down"}:
            raise ValueError("Richtung muss 'up' oder 'down' sein.")

        with self._lock:
            idx = next((i for i, item in enumerate(self._items) if item["url"] == cleaned_url), None)
            if idx is None or self._items[idx]["status"] != "pending":
                return self._snapshot_unlocked()

            if dir_clean == "up":
                neighbor = next(
                    (i for i in range(idx - 1, -1, -1) if self._items[i]["status"] == "pending"),
                    None,
                )
            else:
                neighbor = next(
                    (i for i in range(idx + 1, len(self._items)) if self._items[i]["status"] == "pending"),
                    None,
                )

            if neighbor is not None:
                self._items[idx], self._items[neighbor] = self._items[neighbor], self._items[idx]

            return self._snapshot_unlocked()

    def start(self) -> dict[str, Any]:
        with self._lock:
            has_pending = any(item["status"] == "pending" for item in self._items)
            if not self._running and has_pending:
                self._running = True
                self._stop_requested = False
                worker = threading.Thread(
                    target=self._run_loop,
                    name="aniworld-queue-worker",
                    daemon=True,
                )
                self._worker = worker
                worker.start()
            return self._snapshot_unlocked()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._running:
                self._stop_requested = True
            return self._snapshot_unlocked()

    def retry_failed(self) -> dict[str, Any]:
        with self._lock:
            for item in self._items:
                if item["status"] == "error":
                    item["status"] = "pending"
                    item["error"] = ""
                    item["message"] = ""
            return self._snapshot_unlocked()

    def clear(self, scope: str = "all") -> dict[str, Any]:
        cleaned = (scope or "all").strip().lower()
        if cleaned not in {"all", "done"}:
            raise ValueError("Ungültiger Bereich (erwartet 'all' oder 'done').")

        with self._lock:
            if cleaned == "done":
                self._items = [item for item in self._items if item["status"] != "done"]
            else:
                self._items = [item for item in self._items if item["status"] == "running"]
            return self._snapshot_unlocked()

    def _run_loop(self) -> None:
        while True:
            with self._lock:
                if self._stop_requested:
                    self._running = False
                    self._stop_requested = False
                    return

                target_item = next(
                    (item for item in self._items if item["status"] == "pending"),
                    None,
                )
                if target_item is None:
                    self._running = False
                    self._stop_requested = False
                    return

                target_item["status"] = "running"
                target_item["error"] = ""
                target_item["message"] = ""
                item_url = target_item["url"]
                item_snapshot = copy.deepcopy(target_item)

            # Execute user's Python handler strictly outside the lock.
            try:
                result = self._handler(item_url, item_snapshot)
                is_error = isinstance(result, dict) and result.get("ok") is False
                message = ""
                error_msg = ""
                if isinstance(result, dict):
                    if is_error:
                        error_msg = str(result.get("error") or result.get("message") or "Fehler im Handler")
                    else:
                        message = str(result.get("message") or "Verarbeitet")
                elif isinstance(result, str) and result.strip():
                    message = result.strip()
                else:
                    message = "Verarbeitet"
            except Exception as exc:
                is_error = True
                message = ""
                error_msg = str(exc) or exc.__class__.__name__

            with self._lock:
                current = next((i for i in self._items if i["url"] == item_url), None)
                if current is not None:
                    if is_error:
                        current["status"] = "error"
                        current["error"] = error_msg
                        current["message"] = ""
                    else:
                        current["status"] = "done"
                        current["message"] = message
                        current["error"] = ""
