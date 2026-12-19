from __future__ import annotations

import argparse
import copy
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request, send_from_directory

if __package__:
    from .aniworld_client import (
        DEFAULT_BASE_URL,
        AniworldBlockedError,
        AniworldClient,
        AniworldNetworkError,
        AniworldNotFoundError,
    )
    from .queue_manager import QueueManager
    from .settings_manager import SettingsManager
else:
    from aniworld_client import (
        DEFAULT_BASE_URL,
        AniworldBlockedError,
        AniworldClient,
        AniworldNetworkError,
        AniworldNotFoundError,
    )
    from queue_manager import QueueManager
    from settings_manager import SettingsManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _query_opts() -> tuple[str | None, bool]:
    refresh = (request.args.get("refresh") or "").strip().lower() in {"1", "true", "yes", "on"}
    return request.args.get("base_url"), refresh


def _json_dict(error_msg: str = "Erwartet wird ein JSON-Objekt.") -> dict[str, Any]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValueError(error_msg)
    return payload


def _default_item_handler(url: str, _item: dict[str, Any]) -> dict[str, Any]:
    print(f"[tools.ui] Kein on_item-Callback registriert (Dry-Run): {url}")
    return {"ok": True, "message": "Kein Callback registriert (Dry-Run)"}


def _default_submit_handler(urls: list[str], items: list[dict[str, Any]]) -> dict[str, Any]:
    by_url = {str(e.get("url", "")).strip(): e for e in items if isinstance(e, dict)}
    for url in urls:
        _default_item_handler(url, by_url.get(url, {"url": url}))
    return {
        "ok": True,
        "count": len(urls),
        "urls": urls,
        "message": f"{len(urls)} Folge(n) im Dry-Run empfangen (kein Callback registriert).",
    }


def _validate_submit_payload(payload: Any) -> tuple[list[str], list[dict[str, Any]]]:
    if not isinstance(payload, dict):
        raise ValueError("Erwartet wird ein JSON-Objekt mit dem Feld 'urls'.")
    raw_urls = payload.get("urls")
    if not isinstance(raw_urls, list) or not raw_urls:
        raise ValueError("Mindestens eine Episoden-URL im Feld 'urls' erforderlich.")

    urls: list[str] = []
    seen: set[str] = set()
    for entry in raw_urls:
        if not isinstance(entry, str):
            raise ValueError("Jeder Eintrag in 'urls' muss eine Zeichenkette sein.")
        cleaned = entry.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Ungültige URL: {entry!r}")
        if cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)

    raw_items = payload.get("items")
    if raw_items is None:
        return urls, []
    if not (isinstance(raw_items, list) and all(isinstance(i, dict) for i in raw_items)):
        raise ValueError("Optionales Feld 'items' muss eine Liste von Objekten sein.")
    return urls, raw_items


def _validate_merge_payload(
    payload: Any,
    current_settings: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Erwartet wird ein JSON-Objekt für den Merge-Vorgang.")

    raw_output = payload.get("output_path")
    if not isinstance(raw_output, str) or not raw_output.strip() or "\x00" in raw_output:
        raise ValueError("Ausgabepfad ('output_path') darf nicht leer sein.")
    output_path = raw_output.strip()

    raw_inputs = payload.get("inputs")
    if not isinstance(raw_inputs, list) or not raw_inputs:
        raise ValueError("Mindestens eine Eingabedatei ('inputs') ist erforderlich.")

    inputs: list[dict[str, Any]] = []
    for entry in raw_inputs:
        if not isinstance(entry, dict):
            raise ValueError("Jede Eingabespur muss ein Objekt sein.")
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
            raise ValueError("Jede Eingabespur benötigt einen gültigen Dateipfad ('path').")
        raw_lang = entry.get("language")
        lang = raw_lang.strip().lower() if isinstance(raw_lang, str) and raw_lang.strip() else "und"
        raw_title = entry.get("title")
        title = raw_title.strip() if isinstance(raw_title, str) else ""
        default_flag = entry.get("default", False)
        if not isinstance(default_flag, bool):
            raise ValueError("Spur-Option 'default' muss ein Wahrheitswert (true/false) sein.")
        inputs.append(
            {
                "path": raw_path.strip(),
                "language": lang,
                "title": title,
                "default": default_flag,
            }
        )

    raw_backend = payload.get("backend")
    if raw_backend is None or (isinstance(raw_backend, str) and not raw_backend.strip()):
        backend = str(current_settings.get("merger_backend") or "auto")
    elif isinstance(raw_backend, str) and raw_backend.strip().lower() in {"auto", "mkvmerge", "ffmpeg"}:
        backend = raw_backend.strip().lower()
    else:
        raise ValueError("Ungültiges Merger-Backend. Erlaubt sind: auto, mkvmerge, ffmpeg.")

    overwrite = payload.get("overwrite", current_settings.get("overwrite", True))
    if not isinstance(overwrite, bool):
        raise ValueError("Option 'overwrite' muss ein Wahrheitswert (true/false) sein.")

    delete_sources = payload.get("delete_sources", False)
    if not isinstance(delete_sources, bool):
        raise ValueError("Option 'delete_sources' muss ein Wahrheitswert (true/false) sein.")

    return {
        "output_path": output_path,
        "inputs": inputs,
        "backend": backend,
        "overwrite": overwrite,
        "delete_sources": delete_sources,
        "settings": copy.deepcopy(current_settings),
    }


def create_app(
    *,
    on_item: Callable[[str, dict[str, Any]], Any] | None = None,
    on_submit: Callable[[list[str], list[dict[str, Any]]], Any] | None = None,
    on_merge: Callable[[dict[str, Any]], Any] | None = None,
    initial_settings: dict[str, Any] | None = None,
    on_settings_change: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    status_provider: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    client: AniworldClient | None = None,
    queue_manager: QueueManager | None = None,
    base_url: str = DEFAULT_BASE_URL,
) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    active_client = client or AniworldClient(default_base_url=base_url)
    has_handler = on_item is not None or queue_manager is not None
    submit_handler = on_submit or _default_submit_handler
    settings = SettingsManager(initial_settings=initial_settings, on_change=on_settings_change)
    queue = queue_manager or QueueManager(
        handler=on_item or _default_item_handler,
        settings_provider=settings.snapshot,
    )

    def _status(current: dict[str, Any]) -> dict[str, Any] | None:
        if status_provider is None:
            return None
        try:
            return status_provider(copy.deepcopy(current))
        except Exception as exc:
            return {"ok": False, "error": str(exc) or exc.__class__.__name__}

    def _settings_action(action: Callable[[], dict[str, Any]], message: str) -> tuple[Response, int] | Response:
        try:
            updated = action()
        except ValueError:
            raise
        except Exception as exc:
            return jsonify({"ok": False, "code": "settings_handler_error", "error": str(exc) or exc.__class__.__name__}), 500
        return jsonify({"ok": True, "settings": updated, "defaults": settings.defaults(), "status": _status(updated), "message": message})

    @app.after_request
    def _cors(response: Response) -> Response:
        if request.path.startswith("/api/"):
            response.headers["Access-Control-Allow-Origin"] = "*"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return response

    for exc_type, code, status_code in (
        (ValueError, "invalid_request", 400),
        (AniworldNotFoundError, "not_found", 404),
        (AniworldNetworkError, "network_error", 502),
        (AniworldBlockedError, "blocked", 503),
    ):
        app.register_error_handler(
            exc_type,
            lambda exc, c=code, s=status_code: (jsonify({"code": c, "error": str(exc)}), s),
        )

    @app.get("/")
    def index() -> Response:
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/favicon.ico")
    def favicon() -> tuple[str, int]:
        return "", 204

    @app.get("/api/health")
    def api_health() -> Response:
        return jsonify({"ok": True, "default_base_url": active_client.default_base_url, "has_handler": has_handler})

    @app.get("/api/search")
    def api_search() -> Response:
        req_base, refresh = _query_opts()
        return jsonify(active_client.search(request.args.get("q", ""), base_url=req_base, refresh=refresh))

    @app.get("/api/browse")
    def api_browse() -> Response:
        req_base, refresh = _query_opts()
        category = (request.args.get("category") or "popular").strip().lower()
        raw_offset = request.args.get("offset", "0").strip()
        raw_limit = request.args.get("limit", "").strip()
        try:
            offset = int(raw_offset) if raw_offset else 0
        except ValueError as exc:
            raise ValueError("Parameter 'offset' muss eine Ganzzahl >= 0 sein.") from exc
        if offset < 0:
            raise ValueError("Parameter 'offset' muss >= 0 sein.")

        limit: int | None = None
        if raw_limit:
            try:
                limit = int(raw_limit)
            except ValueError as exc:
                raise ValueError("Parameter 'limit' muss eine Ganzzahl zwischen 1 und 200 sein.") from exc
            if not (1 <= limit <= 200):
                raise ValueError("Parameter 'limit' muss zwischen 1 und 200 liegen.")

        data = active_client.get_browse(category=category, base_url=req_base, refresh=refresh)
        all_items = data["results"]
        total = len(all_items)
        sliced = all_items[offset : offset + limit] if limit is not None else all_items[offset:]
        return jsonify(
            {
                "category": data["category"],
                "base_url": data["base_url"],
                "source": data["source"],
                "total": total,
                "offset": offset,
                "count": len(sliced),
                "has_more": offset + len(sliced) < total,
                "results": sliced,
            }
        )

    @app.get("/api/catalog")
    def api_catalog() -> Response:
        req_base, refresh = _query_opts()
        entries = active_client.get_catalog(base_url=req_base, refresh=refresh)
        return jsonify({"count": len(entries), "results": entries})

    @app.get("/api/anime/<slug>")
    def api_anime_detail(slug: str) -> Response:
        req_base, refresh = _query_opts()
        return jsonify(active_client.get_series(slug, base_url=req_base, refresh=refresh))

    @app.get("/api/anime/<slug>/season/<season_key>")
    def api_anime_season(slug: str, season_key: str) -> Response:
        req_base, refresh = _query_opts()
        return jsonify(active_client.get_season(slug, season_key, base_url=req_base, refresh=refresh))

    @app.get("/api/cover")
    def api_cover() -> Response:
        content, content_type = active_client.fetch_cover(
            request.args.get("path", ""), base_url=request.args.get("base_url")
        )
        return Response(content, mimetype=content_type, headers={"Cache-Control": "public, max-age=3600"})

    @app.post("/api/cache/clear")
    def api_cache_clear() -> Response:
        active_client.clear_cache()
        return jsonify({"ok": True})

    @app.post("/api/submit")
    def api_submit() -> tuple[Response, int] | Response:
        urls, items = _validate_submit_payload(request.get_json(silent=True))
        try:
            result = submit_handler(urls, items)
        except Exception as exc:
            return jsonify({"ok": False, "code": "handler_error", "error": str(exc)}), 500
        body: dict[str, Any] = {
            "ok": True,
            "count": len(urls),
            "urls": urls,
            "message": f"{len(urls)} Folge(n) an Python übergeben.",
        }
        if isinstance(result, dict):
            body.update(result)
        return jsonify(body)

    @app.get("/api/queue")
    def api_queue_get() -> Response:
        return jsonify(queue.snapshot())

    @app.post("/api/queue/items")
    def api_queue_add() -> Response:
        payload = _json_dict("Erwartet wird ein JSON-Objekt mit dem Feld 'items' (Liste).")
        if not isinstance(payload.get("items"), list):
            raise ValueError("Erwartet wird ein JSON-Objekt mit dem Feld 'items' (Liste).")
        return jsonify(queue.add_items(payload["items"]))

    @app.post("/api/queue/remove")
    def api_queue_remove() -> Response:
        payload = _json_dict("Erwartet wird ein JSON-Objekt mit dem Feld 'urls' (Liste).")
        if not isinstance(payload.get("urls"), list):
            raise ValueError("Erwartet wird ein JSON-Objekt mit dem Feld 'urls' (Liste).")
        return jsonify(queue.remove_urls(payload["urls"]))

    @app.post("/api/queue/reorder")
    def api_queue_reorder() -> Response:
        payload = _json_dict("Erwartet wird ein JSON-Objekt mit 'url' und 'direction'.")
        return jsonify(queue.reorder(str(payload.get("url") or ""), str(payload.get("direction") or "")))

    @app.post("/api/queue/progress")
    def api_queue_progress() -> Response:
        payload = _json_dict("Erwartet wird ein JSON-Objekt mit 'url'.")
        progress = payload.get("progress")
        if progress is not None and (isinstance(progress, bool) or not isinstance(progress, (int, float))):
            raise ValueError("Fortschritt ('progress') muss eine Zahl zwischen 0 und 100 sein.")
        raw_msg = payload.get("message")
        raw_stage = payload.get("stage")
        return jsonify(
            queue.update_progress(
                str(payload.get("url") or ""),
                progress=progress,
                message=None if raw_msg is None else str(raw_msg),
                stage=None if raw_stage is None else str(raw_stage),
            )
        )

    @app.post("/api/queue/start")
    def api_queue_start() -> Response:
        return jsonify(queue.start())

    @app.post("/api/queue/stop")
    def api_queue_stop() -> Response:
        return jsonify(queue.stop())

    @app.post("/api/queue/retry")
    def api_queue_retry() -> Response:
        return jsonify(queue.retry_failed())

    @app.post("/api/queue/clear")
    def api_queue_clear() -> Response:
        raw = request.get_json(silent=True)
        payload = {} if raw is None else raw
        if not isinstance(payload, dict):
            raise ValueError("Erwartet wird ein JSON-Objekt.")
        return jsonify(queue.clear(str(payload.get("scope") or "all")))

    @app.get("/api/settings")
    def api_settings_get() -> Response:
        current = settings.snapshot()
        return jsonify({"settings": current, "defaults": settings.defaults(), "status": _status(current)})

    @app.post("/api/settings")
    def api_settings_update() -> tuple[Response, int] | Response:
        return _settings_action(lambda: settings.update(request.get_json(silent=True)), "Einstellungen gespeichert.")

    @app.post("/api/settings/reset")
    def api_settings_reset() -> tuple[Response, int] | Response:
        return _settings_action(settings.reset, "Standardeinstellungen wiederhergestellt.")

    @app.post("/api/merge")
    def api_merge() -> tuple[Response, int] | Response:
        job = _validate_merge_payload(request.get_json(silent=True), settings.snapshot())
        if on_merge is None:
            return jsonify(
                {
                    "ok": True,
                    "dry_run": True,
                    "output_path": job["output_path"],
                    "input_count": len(job["inputs"]),
                    "message": "Kein Merger-Callback registriert (Dry-Run).",
                }
            )
        try:
            result = on_merge(job)
        except ValueError:
            raise
        except Exception as exc:
            return (
                jsonify(
                    {
                        "ok": False,
                        "code": "merge_handler_error",
                        "error": str(exc) or exc.__class__.__name__,
                    }
                ),
                500,
            )

        body: dict[str, Any] = {
            "ok": True,
            "output_path": job["output_path"],
            "input_count": len(job["inputs"]),
            "message": "MKV erfolgreich zusammengeführt.",
        }
        if isinstance(result, dict):
            body.update(result)
        elif isinstance(result, str) and result.strip():
            body["message"] = result.strip()
        return jsonify(body)

    return app


def run_ui(
    *,
    on_item: Callable[[str, dict[str, Any]], Any] | None = None,
    on_submit: Callable[[list[str], list[dict[str, Any]]], Any] | None = None,
    on_merge: Callable[[dict[str, Any]], Any] | None = None,
    initial_settings: dict[str, Any] | None = None,
    on_settings_change: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    status_provider: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    host: str = "127.0.0.1",
    port: int = 5050,
    base_url: str = DEFAULT_BASE_URL,
    open_browser: bool = False,
    blocking: bool = True,
) -> Flask | threading.Thread:
    app = create_app(
        on_item=on_item,
        on_submit=on_submit,
        on_merge=on_merge,
        initial_settings=initial_settings,
        on_settings_change=on_settings_change,
        status_provider=status_provider,
        base_url=base_url,
    )
    url = f"http://{host}:{port}"
    print(f"MaLoader läuft auf {url} (Quelle: {base_url})")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    if not blocking:
        thread = threading.Thread(
            target=app.run,
            kwargs={"host": host, "port": port, "debug": False, "use_reloader": False},
            name="aniworld-ui-server",
            daemon=True,
        )
        thread.start()
        return thread

    app.run(host=host, port=port, debug=False, use_reloader=False)
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Startet MaLoader (Dry-Run).")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args(argv)
    run_ui(host=args.host, port=args.port, base_url=args.base_url, open_browser=args.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
