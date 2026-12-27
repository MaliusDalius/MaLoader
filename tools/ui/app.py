from __future__ import annotations

import argparse
import copy
import logging
import sys
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request, send_from_directory

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from i18n import DEFAULT_LANG, SUPPORTED_LANGS, AppError, AppValueError, get_catalog, normalize_lang, t

if __package__:
    from .aniworld_client import (
        DEFAULT_BASE_URL,
        AniworldClient,
    )
    from .queue_manager import QueueManager
    from .settings_manager import SettingsManager
else:
    from aniworld_client import (
        DEFAULT_BASE_URL,
        AniworldClient,
    )
    from queue_manager import QueueManager
    from settings_manager import SettingsManager

logger = logging.getLogger(__name__)


def _resolve_static_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            frozen_static = Path(meipass) / "tools" / "ui" / "static"
            if frozen_static.is_dir():
                return frozen_static
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()


def _query_opts() -> tuple[str | None, bool]:
    refresh = (request.args.get("refresh") or "").strip().lower() in {"1", "true", "yes", "on"}
    return request.args.get("base_url"), refresh


def _json_dict(
    error_code: str = "errors.validation.expected_json_object",
    error_msg: str = "Expected a JSON object.",
) -> dict[str, Any]:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise AppValueError(error_code, error_msg)
    return payload


def _parse_accept_language(header: str | None) -> str | None:
    if not header:
        return None
    for part in header.split(","):
        tag = part.split(";", 1)[0].strip().lower().replace("_", "-")
        primary = tag.split("-", 1)[0]
        if primary in SUPPORTED_LANGS:
            return primary
    return None


def _default_item_handler(url: str, item: dict[str, Any]) -> dict[str, Any]:
    lang = normalize_lang(item.get("lang") if isinstance(item, dict) else None)
    print(f"[tools.ui] No on_item callback registered (dry-run): {url}")
    return {"ok": True, "message": t("queue.dry_run_msg", lang=lang)}


def _default_submit_handler(
    urls: list[str],
    items: list[dict[str, Any]],
    *,
    lang: str = DEFAULT_LANG,
) -> dict[str, Any]:
    by_url = {str(e.get("url", "")).strip(): e for e in items if isinstance(e, dict)}
    for url in urls:
        entry = dict(by_url.get(url, {"url": url}))
        entry.setdefault("lang", lang)
        _default_item_handler(url, entry)
    return {
        "ok": True,
        "count": len(urls),
        "urls": urls,
        "message": t("queue.submit_dry_run", lang=lang, count=len(urls)),
    }


def _validate_submit_payload(payload: Any) -> tuple[list[str], list[dict[str, Any]]]:
    if not isinstance(payload, dict):
        raise AppValueError(
            "errors.validation.submit_expected_object",
            "Expected a JSON object with field 'urls'.",
        )
    raw_urls = payload.get("urls")
    if not isinstance(raw_urls, list) or not raw_urls:
        raise AppValueError(
            "errors.validation.submit_urls_required",
            "At least one episode URL is required in 'urls'.",
        )

    urls: list[str] = []
    seen: set[str] = set()
    for entry in raw_urls:
        if not isinstance(entry, str):
            raise AppValueError(
                "errors.validation.submit_url_not_str",
                "Each entry in 'urls' must be a string.",
            )
        cleaned = entry.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise AppValueError(
                "errors.validation.submit_invalid_url",
                f"Invalid URL: {entry!r}",
                {"url": repr(entry)},
            )
        if cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)

    raw_items = payload.get("items")
    if raw_items is None:
        return urls, []
    if not (isinstance(raw_items, list) and all(isinstance(i, dict) for i in raw_items)):
        raise AppValueError(
            "errors.validation.submit_items_invalid",
            "Optional field 'items' must be a list of objects.",
        )
    return urls, raw_items


def _validate_merge_payload(
    payload: Any,
    current_settings: dict[str, Any],
    *,
    lang: str = DEFAULT_LANG,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise AppValueError(
            "errors.validation.merge_expected_object",
            "Expected a JSON object for the merge job.",
        )

    raw_output = payload.get("output_path")
    if not isinstance(raw_output, str) or not raw_output.strip() or "\x00" in raw_output:
        raise AppValueError(
            "errors.validation.merge_output_empty",
            "Output path ('output_path') must not be empty.",
        )
    output_path = raw_output.strip()

    raw_inputs = payload.get("inputs")
    if not isinstance(raw_inputs, list) or not raw_inputs:
        raise AppValueError(
            "errors.validation.merge_inputs_required",
            "At least one input file ('inputs') is required.",
        )

    inputs: list[dict[str, Any]] = []
    for entry in raw_inputs:
        if not isinstance(entry, dict):
            raise AppValueError(
                "errors.validation.merge_input_not_object",
                "Each input track must be an object.",
            )
        raw_path = entry.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
            raise AppValueError(
                "errors.validation.merge_input_path_invalid",
                "Each input track requires a valid file path ('path').",
            )
        raw_lang = entry.get("language")
        track_lang = raw_lang.strip().lower() if isinstance(raw_lang, str) and raw_lang.strip() else "und"
        raw_title = entry.get("title")
        title = raw_title.strip() if isinstance(raw_title, str) else ""
        default_flag = entry.get("default", False)
        if not isinstance(default_flag, bool):
            raise AppValueError(
                "errors.validation.merge_default_not_bool",
                "Track option 'default' must be a boolean (true/false).",
            )
        inputs.append(
            {
                "path": raw_path.strip(),
                "language": track_lang,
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
        raise AppValueError(
            "errors.validation.merge_invalid_backend",
            "Invalid merger backend. Allowed: auto, mkvmerge, ffmpeg.",
        )

    overwrite = payload.get("overwrite", current_settings.get("overwrite", True))
    if not isinstance(overwrite, bool):
        raise AppValueError(
            "errors.validation.merge_overwrite_not_bool",
            "Option 'overwrite' must be a boolean (true/false).",
        )

    delete_sources = payload.get("delete_sources", False)
    if not isinstance(delete_sources, bool):
        raise AppValueError(
            "errors.validation.merge_delete_sources_not_bool",
            "Option 'delete_sources' must be a boolean (true/false).",
        )

    return {
        "output_path": output_path,
        "inputs": inputs,
        "backend": backend,
        "overwrite": overwrite,
        "delete_sources": delete_sources,
        "settings": copy.deepcopy(current_settings),
        "lang": lang,
    }


def create_app(
    *,
    on_item: Callable[[str, dict[str, Any]], Any] | None = None,
    on_submit: Callable[[list[str], list[dict[str, Any]]], Any] | None = None,
    on_merge: Callable[[dict[str, Any]], Any] | None = None,
    on_probe: Callable[[dict[str, Any]], Any] | None = None,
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
    lang_lock = threading.Lock()
    last_ui_lang = [DEFAULT_LANG]

    def _get_last_lang() -> str:
        with lang_lock:
            return last_ui_lang[0]

    def _set_last_lang(lang: str) -> str:
        norm = normalize_lang(lang)
        with lang_lock:
            last_ui_lang[0] = norm
        return norm

    def _request_lang() -> str:
        explicit = request.args.get("lang")
        if explicit and explicit.strip():
            return _set_last_lang(explicit)
        header = request.headers.get("X-Lang")
        if header and header.strip():
            return _set_last_lang(header)
        accepted = _parse_accept_language(request.headers.get("Accept-Language"))
        if accepted:
            return accepted
        return DEFAULT_LANG

    settings = SettingsManager(initial_settings=initial_settings, on_change=on_settings_change)
    queue = queue_manager or QueueManager(
        handler=on_item or _default_item_handler,
        settings_provider=settings.snapshot,
        lang_provider=_get_last_lang,
    )

    def _status(current: dict[str, Any], lang: str) -> dict[str, Any] | None:
        if status_provider is None:
            return None
        try:
            return status_provider(copy.deepcopy(current))
        except Exception:
            logger.exception("Unexpected error in status_provider")
            return {
                "ok": False,
                "error_code": "errors.unexpected",
                "error_params": {},
                "error": t("errors.unexpected", lang=lang),
            }

    def _settings_action(action: Callable[[], dict[str, Any]], message_key: str) -> tuple[Response, int] | Response:
        lang = _request_lang()
        try:
            updated = action()
        except AppError:
            raise
        except ValueError:
            raise
        except Exception:
            logger.exception("Unexpected error in settings callback")
            return (
                jsonify(
                    {
                        "ok": False,
                        "code": "settings_handler_error",
                        "error_code": "errors.unexpected",
                        "error_params": {},
                        "error": t("errors.unexpected", lang=lang),
                    }
                ),
                500,
            )
        return jsonify(
            {
                "ok": True,
                "settings": updated,
                "defaults": settings.defaults(),
                "status": _status(updated, lang),
                "message": t(message_key, lang=lang),
            }
        )

    @app.after_request
    def _cors(response: Response) -> Response:
        if request.path.startswith("/api/"):
            response.headers["Access-Control-Allow-Origin"] = "*"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Lang"
        return response

    @app.errorhandler(AppError)
    def _handle_app_error(exc: AppError) -> tuple[Response, int]:
        lang = _request_lang()
        return (
            jsonify(
                {
                    "ok": False,
                    "code": exc.error_type,
                    "error_code": exc.code,
                    "error_params": exc.params,
                    "error": exc.localize(lang),
                }
            ),
            exc.http_status,
        )

    @app.errorhandler(ValueError)
    def _handle_value_error(exc: ValueError) -> tuple[Response, int]:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "invalid_request",
                    "error_code": "errors.invalid_request",
                    "error_params": {},
                    "error": str(exc),
                }
            ),
            400,
        )

    @app.get("/")
    def index() -> Response:
        return send_from_directory(STATIC_DIR, "index.html")

    @app.get("/favicon.ico")
    def favicon() -> tuple[str, int]:
        return "", 204

    @app.get("/api/i18n")
    def api_i18n() -> Response:
        lang = _request_lang()
        return jsonify(
            {
                "lang": lang,
                "default_lang": DEFAULT_LANG,
                "supported_langs": list(SUPPORTED_LANGS),
                "messages": get_catalog(lang),
            }
        )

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
            raise AppValueError(
                "errors.validation.invalid_offset",
                "Parameter 'offset' must be an integer >= 0.",
            ) from exc
        if offset < 0:
            raise AppValueError(
                "errors.validation.invalid_offset",
                "Parameter 'offset' must be an integer >= 0.",
            )

        limit: int | None = None
        if raw_limit:
            try:
                limit = int(raw_limit)
            except ValueError as exc:
                raise AppValueError(
                    "errors.validation.invalid_limit",
                    "Parameter 'limit' must be an integer between 1 and 200.",
                ) from exc
            if not (1 <= limit <= 200):
                raise AppValueError(
                    "errors.validation.invalid_limit",
                    "Parameter 'limit' must be an integer between 1 and 200.",
                )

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
        lang = _request_lang()
        urls, items = _validate_submit_payload(request.get_json(silent=True))
        try:
            if on_submit is None:
                result = _default_submit_handler(urls, items, lang=lang)
            else:
                result = on_submit(urls, items)
        except AppError:
            raise
        except Exception:
            logger.exception("Unexpected error in submit handler")
            return (
                jsonify(
                    {
                        "ok": False,
                        "code": "handler_error",
                        "error_code": "errors.unexpected",
                        "error_params": {},
                        "error": t("errors.unexpected", lang=lang),
                    }
                ),
                500,
            )
        body: dict[str, Any] = {
            "ok": True,
            "count": len(urls),
            "urls": urls,
            "message": t("queue.submit_received", lang=lang, count=len(urls)),
        }
        if isinstance(result, dict):
            body.update(result)
        return jsonify(body)

    @app.get("/api/queue")
    def api_queue_get() -> Response:
        return jsonify(queue.snapshot())

    @app.post("/api/queue/items")
    def api_queue_add() -> Response:
        payload = _json_dict(
            "errors.queue.expected_items",
            "Expected a JSON object with field 'items' (list).",
        )
        if not isinstance(payload.get("items"), list):
            raise AppValueError(
                "errors.queue.expected_items",
                "Expected a JSON object with field 'items' (list).",
            )
        return jsonify(queue.add_items(payload["items"]))

    @app.post("/api/queue/remove")
    def api_queue_remove() -> Response:
        payload = _json_dict(
            "errors.queue.expected_urls",
            "Expected a JSON object with field 'urls' (list).",
        )
        if not isinstance(payload.get("urls"), list):
            raise AppValueError(
                "errors.queue.expected_urls",
                "Expected a JSON object with field 'urls' (list).",
            )
        return jsonify(queue.remove_urls(payload["urls"]))

    @app.post("/api/queue/reorder")
    def api_queue_reorder() -> Response:
        payload = _json_dict(
            "errors.queue.expected_reorder",
            "Expected a JSON object with 'url' and 'direction'.",
        )
        return jsonify(queue.reorder(str(payload.get("url") or ""), str(payload.get("direction") or "")))

    @app.post("/api/queue/progress")
    def api_queue_progress() -> Response:
        payload = _json_dict(
            "errors.queue.expected_url",
            "Expected a JSON object with 'url'.",
        )
        progress = payload.get("progress")
        if progress is not None and (isinstance(progress, bool) or not isinstance(progress, (int, float))):
            raise AppValueError(
                "errors.queue.invalid_progress",
                "Progress ('progress') must be a number between 0 and 100.",
            )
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
        _request_lang()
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
            raise AppValueError(
                "errors.validation.expected_json_object",
                "Expected a JSON object.",
            )
        return jsonify(queue.clear(str(payload.get("scope") or "all")))

    @app.get("/api/settings")
    def api_settings_get() -> Response:
        lang = _request_lang()
        current = settings.snapshot()
        return jsonify({"settings": current, "defaults": settings.defaults(), "status": _status(current, lang)})

    @app.post("/api/settings")
    def api_settings_update() -> tuple[Response, int] | Response:
        return _settings_action(lambda: settings.update(request.get_json(silent=True)), "settings.saved")

    @app.post("/api/settings/reset")
    def api_settings_reset() -> tuple[Response, int] | Response:
        return _settings_action(settings.reset, "settings.reset_done")

    @app.post("/api/merge")
    def api_merge() -> tuple[Response, int] | Response:
        lang = _request_lang()
        job = _validate_merge_payload(request.get_json(silent=True), settings.snapshot(), lang=lang)
        if on_merge is None:
            return jsonify(
                {
                    "ok": True,
                    "dry_run": True,
                    "output_path": job["output_path"],
                    "input_count": len(job["inputs"]),
                    "message": t("merger.dry_run_msg", lang=lang),
                }
            )
        try:
            result = on_merge(job)
        except AppError:
            raise
        except ValueError:
            raise
        except Exception:
            logger.exception("Unexpected error in merge handler")
            return (
                jsonify(
                    {
                        "ok": False,
                        "code": "merge_handler_error",
                        "error_code": "errors.unexpected",
                        "error_params": {},
                        "error": t("errors.unexpected", lang=lang),
                    }
                ),
                500,
            )

        body: dict[str, Any] = {
            "ok": True,
            "output_path": job["output_path"],
            "input_count": len(job["inputs"]),
            "message": t("merger.success", lang=lang),
        }
        if isinstance(result, dict):
            body.update(result)
        elif isinstance(result, str) and result.strip():
            body["message"] = result.strip()
        return jsonify(body)

    @app.post("/api/probe")
    def api_probe() -> tuple[Response, int] | Response:
        lang = _request_lang()
        payload = _json_dict(
            "errors.validation.expected_json_object",
            "Expected a JSON object.",
        )
        raw_url = payload.get("url")
        raw_path = payload.get("path")
        has_url = isinstance(raw_url, str) and bool(raw_url.strip())
        has_path = isinstance(raw_path, str) and bool(raw_path.strip())
        if not has_url and not has_path:
            raise AppValueError(
                "errors.probe.invalid_target",
                "Either 'url' or 'path' must be provided.",
            )
        if has_url:
            parsed = urlparse(str(raw_url).strip())
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise AppValueError(
                    "errors.validation.submit_invalid_url",
                    f"Invalid URL: {raw_url!r}",
                    {"url": repr(raw_url)},
                )

        all_langs = payload.get("all_languages", True)
        if not isinstance(all_langs, bool):
            raise AppValueError(
                "errors.settings.bool_invalid",
                "Setting 'all_languages' must be a boolean (true/false).",
                {"field": "all_languages"},
            )

        job: dict[str, Any] = {
            "url": str(raw_url).strip() if has_url else "",
            "path": str(raw_path).strip() if has_path else "",
            "all_languages": all_langs,
            "settings": settings.snapshot(),
            "lang": lang,
        }
        if on_probe is None:
            return jsonify(
                {
                    "ok": True,
                    "dry_run": True,
                    "target": job["url"] or job["path"],
                    "variants": [],
                    "best_video": None,
                    "errors": [],
                    "message": t("probe.dry_run_msg", lang=lang),
                }
            )
        try:
            result = on_probe(job)
        except AppError:
            raise
        except ValueError:
            raise
        except Exception:
            logger.exception("Unexpected error in probe handler")
            return (
                jsonify(
                    {
                        "ok": False,
                        "code": "probe_handler_error",
                        "error_code": "errors.unexpected",
                        "error_params": {},
                        "error": t("errors.unexpected", lang=lang),
                    }
                ),
                500,
            )
        if isinstance(result, dict):
            return jsonify(result)
        return jsonify({"ok": True, "result": result})

    return app


def run_ui(
    *,
    on_item: Callable[[str, dict[str, Any]], Any] | None = None,
    on_submit: Callable[[list[str], list[dict[str, Any]]], Any] | None = None,
    on_merge: Callable[[dict[str, Any]], Any] | None = None,
    on_probe: Callable[[dict[str, Any]], Any] | None = None,
    initial_settings: dict[str, Any] | None = None,
    on_settings_change: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    status_provider: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    host: str = "127.0.0.1",
    port: int = 5050,
    base_url: str = DEFAULT_BASE_URL,
    open_browser: bool = False,
    blocking: bool = True,
    quiet_http: bool = True,
) -> Flask | threading.Thread:
    app = create_app(
        on_item=on_item,
        on_submit=on_submit,
        on_merge=on_merge,
        on_probe=on_probe,
        initial_settings=initial_settings,
        on_settings_change=on_settings_change,
        status_provider=status_provider,
        base_url=base_url,
    )
    if quiet_http:
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        try:
            import flask.cli as _flask_cli

            _flask_cli.show_server_banner = lambda *args, **kwargs: None  # type: ignore[assignment]
        except Exception:
            pass
    url = f"http://{host}:{port}"
    print(f"MaLoader running at {url} (source: {base_url})")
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
    parser = argparse.ArgumentParser(description="Start MaLoader UI (dry-run).")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args(argv)
    run_ui(host=args.host, port=args.port, base_url=args.base_url, open_browser=args.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
