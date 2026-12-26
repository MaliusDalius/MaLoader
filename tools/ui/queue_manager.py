from __future__ import annotations

import copy
import logging
import math
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from i18n import DEFAULT_LANG, AppError, AppValueError, normalize_lang, t

logger = logging.getLogger(__name__)


def validate_http_url(raw: Any) -> str:
    if not isinstance(raw, str):
        raise AppValueError(
            "errors.queue.url_not_str",
            "URL must be a string.",
        )
    cleaned = raw.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppValueError(
            "errors.queue.invalid_url",
            f"Invalid URL: {raw!r}",
            {"url": repr(raw)},
        )
    return cleaned


def _normalize_item(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppValueError(
            "errors.queue.item_not_object",
            "Each queue entry must be an object.",
        )

    episode = raw.get("episode")
    if isinstance(episode, bool) or not isinstance(episode, (int, type(None))):
        try:
            episode = int(episode)
        except (TypeError, ValueError):
            episode = None

    season_key = str(raw.get("seasonKey") or raw.get("season") or "")
    default_label = (
        "Movies" if season_key.lower() in {"0", "filme", "movies"} else (f"Season {season_key}" if season_key else "")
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
        "error_code": "",
        "error_params": {},
    }


def _interpret_result(result: Any, lang: str = DEFAULT_LANG) -> tuple[bool, str, str, str, dict[str, Any]]:
    """Return ``(is_error, message, error_msg, error_code, error_params)``."""
    if isinstance(result, dict):
        if result.get("ok") is False:
            err_code = str(result.get("error_code") or "")
            err_params = result.get("error_params")
            params = dict(err_params) if isinstance(err_params, dict) else {}
            err_msg = str(
                result.get("error")
                or result.get("message")
                or (t(err_code, lang=lang, **params) if err_code else t("errors.handler_failed", lang=lang))
            )
            return True, "", err_msg, err_code, params
        return False, str(result.get("message") or t("queue.processed_default", lang=lang)), "", "", {}
    if isinstance(result, str) and result.strip():
        return False, result.strip(), "", "", {}
    return False, t("queue.processed_default", lang=lang), "", "", {}


class QueueManager:
    def __init__(
        self,
        handler: Callable[[str, dict[str, Any]], Any],
        settings_provider: Callable[[], dict[str, Any]] | None = None,
        lang_provider: Callable[[], str] | None = None,
    ) -> None:
        self._handler = handler
        self._settings_provider = settings_provider
        self._lang_provider = lang_provider
        self._lock = threading.Lock()
        self._items: list[dict[str, Any]] = []
        self._running = False
        self._stop_requested = False

    def _active_lang(self) -> str:
        if self._lang_provider is None:
            return DEFAULT_LANG
        try:
            return normalize_lang(self._lang_provider())
        except Exception:
            return DEFAULT_LANG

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
            raise AppValueError(
                "errors.queue.items_not_list",
                "Field 'items' must be a list of objects.",
            )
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
            raise AppValueError(
                "errors.queue.urls_not_list",
                "Field 'urls' must be a list of URL strings.",
            )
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
            raise AppValueError(
                "errors.queue.invalid_direction",
                "Direction must be 'up' or 'down'.",
            )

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
                raise AppValueError(
                    "errors.queue.invalid_progress",
                    "Progress ('progress') must be a number between 0 and 100.",
                )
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
                    item.update(
                        status="pending",
                        progress=0.0,
                        stage="",
                        error="",
                        error_code="",
                        error_params={},
                        message="",
                    )
            return self._snapshot()

    def clear(self, scope: str = "all") -> dict[str, Any]:
        cleaned = (scope or "all").strip().lower()
        if cleaned not in {"all", "done"}:
            raise AppValueError(
                "errors.queue.invalid_scope",
                "Invalid scope (expected 'all' or 'done').",
            )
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
                target.update(
                    status="running",
                    progress=0.0,
                    stage="",
                    error="",
                    error_code="",
                    error_params={},
                    message="",
                )
                url = target["url"]
                item_snapshot = copy.deepcopy(target)

            active_lang = self._active_lang()
            item_snapshot["lang"] = active_lang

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
                is_error, message, error_msg, error_code, error_params = _interpret_result(
                    self._handler(url, item_snapshot),
                    lang=active_lang,
                )
            except AppError as exc:
                logger.warning("Queue handler failed (%s) for %s: %s", exc.code, url, exc.message)
                is_error, message, error_msg, error_code, error_params = (
                    True,
                    "",
                    exc.localize(active_lang),
                    exc.code,
                    exc.params,
                )
            except Exception:
                logger.exception("Unexpected error in queue handler for %s", url)
                is_error, message, error_msg, error_code, error_params = (
                    True,
                    "",
                    t("errors.unexpected", lang=active_lang),
                    "errors.unexpected",
                    {},
                )

            with self._lock:
                current = next((it for it in self._items if it["url"] == url), None)
                if current is not None:
                    if is_error:
                        current.update(
                            status="error",
                            stage="",
                            message="",
                            error=error_msg,
                            error_code=error_code,
                            error_params=error_params,
                        )
                    else:
                        current.update(
                            status="done",
                            progress=100.0,
                            stage="",
                            message=message,
                            error="",
                            error_code="",
                            error_params={},
                        )
