"""Local Flask server providing a read-only AniWorld.to catalog UI and API."""

from __future__ import annotations

import argparse
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request, send_from_directory

from aniworld_client import (
    DEFAULT_BASE_URL,
    AniworldBlockedError,
    AniworldClient,
    AniworldNetworkError,
    AniworldNotFoundError,
)
from queue_manager import QueueManager
from url_handler import handle_selected_urls, handle_single_url

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _is_truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


def _validate_submit_payload(payload: Any) -> tuple[list[str], list[dict[str, Any]]]:
    """Validate and deduplicate the JSON payload sent to POST /api/submit."""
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
        items: list[dict[str, Any]] = []
    elif isinstance(raw_items, list) and all(isinstance(item, dict) for item in raw_items):
        items = raw_items
    else:
        raise ValueError("Optionales Feld 'items' muss eine Liste von Objekten sein.")

    return urls, items


def create_app(
    client: AniworldClient | None = None,
    on_submit: Callable[[list[str], list[dict[str, Any]]], Any] | None = None,
    on_item: Callable[[str, dict[str, Any]], Any] | None = None,
    queue_manager: QueueManager | None = None,
) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    active_client = client or AniworldClient()
    submit_handler = on_submit or handle_selected_urls
    active_queue = queue_manager or QueueManager(handler=on_item or handle_single_url)

    @app.after_request
    def _add_cors_headers(response: Response) -> Response:
        if request.path.startswith("/api/"):
            response.headers["Access-Control-Allow-Origin"] = "*"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return response

    @app.errorhandler(ValueError)
    def _handle_value_error(exc: ValueError) -> tuple[Response, int]:
        return jsonify({"code": "invalid_request", "error": str(exc)}), 400

    @app.errorhandler(AniworldNotFoundError)
    def _handle_not_found(exc: AniworldNotFoundError) -> tuple[Response, int]:
        return jsonify({"code": "not_found", "error": str(exc)}), 404

    @app.errorhandler(AniworldBlockedError)
    def _handle_blocked(exc: AniworldBlockedError) -> tuple[Response, int]:
        return jsonify({"code": "blocked", "error": str(exc)}), 503

    @app.errorhandler(AniworldNetworkError)
    def _handle_network(exc: AniworldNetworkError) -> tuple[Response, int]:
        return jsonify({"code": "network_error", "error": str(exc)}), 502

    @app.get("/")
    def index() -> Response:
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/favicon.ico")
    def favicon() -> tuple[str, int]:
        return "", 204

    @app.get("/api/health")
    def api_health() -> Response:
        return jsonify(
            {
                "ok": True,
                "default_base_url": active_client.default_base_url,
            }
        )

    @app.get("/api/search")
    def api_search() -> Response:
        query = request.args.get("q", "")
        base_url = request.args.get("base_url")
        refresh = _is_truthy(request.args.get("refresh"))
        result = active_client.search(query, base_url=base_url, refresh=refresh)
        return jsonify(result)

    @app.get("/api/catalog")
    def api_catalog() -> Response:
        base_url = request.args.get("base_url")
        refresh = _is_truthy(request.args.get("refresh"))
        entries = active_client.get_catalog(base_url=base_url, refresh=refresh)
        return jsonify({"count": len(entries), "results": entries})

    @app.get("/api/anime/<slug>")
    def api_anime_detail(slug: str) -> Response:
        base_url = request.args.get("base_url")
        refresh = _is_truthy(request.args.get("refresh"))
        data: dict[str, Any] = active_client.get_series(
            slug, base_url=base_url, refresh=refresh
        )
        return jsonify(data)

    @app.get("/api/anime/<slug>/season/<season_key>")
    def api_anime_season(slug: str, season_key: str) -> Response:
        base_url = request.args.get("base_url")
        refresh = _is_truthy(request.args.get("refresh"))
        data = active_client.get_season(
            slug, season_key, base_url=base_url, refresh=refresh
        )
        return jsonify(data)

    @app.get("/api/cover")
    def api_cover() -> Response:
        path = request.args.get("path", "")
        base_url = request.args.get("base_url")
        content, content_type = active_client.fetch_cover(path, base_url=base_url)
        return Response(
            content,
            mimetype=content_type,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.post("/api/cache/clear")
    def api_cache_clear() -> Response:
        active_client.clear_cache()
        return jsonify({"ok": True})

    @app.post("/api/submit")
    def api_submit() -> tuple[Response, int] | Response:
        payload = request.get_json(silent=True)
        urls, items = _validate_submit_payload(payload)
        try:
            result = submit_handler(urls, items)
        except Exception as exc:
            return (
                jsonify({"ok": False, "code": "handler_error", "error": str(exc)}),
                500,
            )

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
        return jsonify(active_queue.snapshot())

    @app.post("/api/queue/items")
    def api_queue_add_items() -> Response:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise ValueError("Erwartet wird ein JSON-Objekt mit dem Feld 'items' (Liste).")
        return jsonify(active_queue.add_items(payload["items"]))

    @app.post("/api/queue/remove")
    def api_queue_remove() -> Response:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("urls"), list):
            raise ValueError("Erwartet wird ein JSON-Objekt mit dem Feld 'urls' (Liste).")
        return jsonify(active_queue.remove_urls(payload["urls"]))

    @app.post("/api/queue/reorder")
    def api_queue_reorder() -> Response:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ValueError("Erwartet wird ein JSON-Objekt mit 'url' und 'direction'.")
        return jsonify(
            active_queue.reorder(
                str(payload.get("url") or ""),
                str(payload.get("direction") or ""),
            )
        )

    @app.post("/api/queue/start")
    def api_queue_start() -> Response:
        return jsonify(active_queue.start())

    @app.post("/api/queue/stop")
    def api_queue_stop() -> Response:
        return jsonify(active_queue.stop())

    @app.post("/api/queue/retry")
    def api_queue_retry() -> Response:
        return jsonify(active_queue.retry_failed())

    @app.post("/api/queue/clear")
    def api_queue_clear() -> Response:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            raise ValueError("Erwartet wird ein JSON-Objekt.")
        scope = str(payload.get("scope") or "all")
        return jsonify(active_queue.clear(scope))

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Startet die lokale AniWorld.to Katalog-Übersicht."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind-Host (Standard: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5050, help="Port (Standard: 5050)")
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"Standard-Basis-URL (Standard: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Öffnet die Web-UI automatisch im Standardbrowser.",
    )
    args = parser.parse_args(argv)

    client = AniworldClient(default_base_url=args.base_url)
    app = create_app(client=client)

    url = f"http://{args.host}:{args.port}"
    print(f"AniWorld Übersicht läuft auf {url} (Basis-URL: {client.default_base_url})")

    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    app.run(host=args.host, port=args.port, debug=False, use_reloader=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
