"""API and route tests for the Flask server."""

from __future__ import annotations

import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.ui import (
    DEFAULT_BASE_URL,
    DEFAULT_SETTINGS,
    AniworldClient,
    QueueManager,
    SettingsManager,
    create_app,
    run_ui,
)
from tools.ui.aniworld_client import (
    AniworldBlockedError,
    AniworldNetworkError,
    AniworldNotFoundError,
)


class AppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_client = MagicMock()
        self.mock_client.default_base_url = "https://aniworld.to"
        self.submitted_calls: list[tuple[list[str], list[dict]]] = []
        self.single_item_calls: list[str] = []

        def fake_submit(urls: list[str], items: list[dict]) -> dict:
            self.submitted_calls.append((urls, items))
            return {"ok": True, "message": f"{len(urls)} URL(s) verarbeitet."}

        def fake_item(url: str, _item: dict) -> dict:
            self.single_item_calls.append(url)
            return {"ok": True, "message": "OK"}

        self.app = create_app(
            client=self.mock_client,
            on_submit=fake_submit,
            on_item=fake_item,
        )
        self.client = self.app.test_client()

    def test_index_favicon_and_health(self) -> None:
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        html_body = root.get_data(as_text=True)
        root.close()
        self.assertIn("MaLoader", html_body)
        for element_id in (
            "browse-section",
            "browse-grid",
            "queue-progress-running",
            "merger-progress-wrap",
            "tab-catalog-btn",
            "tab-queue-btn",
            "tab-merger-btn",
            "tab-settings-btn",
            "merger-tab-panel",
            "merger-tracks-list",
            "merger-output-path",
            "merger-run-btn",
            "settings-tab-panel",
            "settings-dirty-dot",
            "settings-queue-running-notice",
            "settings-feedback",
            "setting-download-dir",
            "setting-organize-folders",
            "setting-overwrite",
            "setting-keep-temp-files",
            "setting-download-all-languages",
            "setting-merge-languages",
            "setting-deduplicate-audio",
            "settings-languages-list",
            "settings-hosters-list",
            "settings-add-hoster-input",
            "settings-add-hoster-btn",
            "settings-hoster-suggestions",
            "setting-downloader-backend",
            "setting-merger-backend",
            "setting-concurrent-fragments",
            "setting-extractor-timeout",
            "setting-extractor-headless",
            "settings-status-card",
            "settings-status-summary",
            "settings-status-list",
            "refresh-status-btn",
            "queue-tab-panel",
            "queue-progress-done",
            "queue-progress-error",
            "queue-start-btn",
            "queue-stop-btn",
            "queue-items-list",
            "select-anime-checkbox",
            "select-visible-checkbox",
            "selection-section",
            "go-to-queue-btn",
        ):
            self.assertIn(f'id="{element_id}"', html_body)

        app_js = self.client.get("/static/app.js")
        self.assertEqual(app_js.status_code, 200)
        js_body = app_js.get_data(as_text=True)
        app_js.close()
        for js_id in re.findall(r'document\.getElementById\("([^"]+)"\)', js_body):
            self.assertIn(f'id="{js_id}"', html_body, f"Missing DOM id referenced in app.js: {js_id}")

        fav = self.client.get("/favicon.ico")
        self.assertEqual(fav.status_code, 204)

        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.headers.get("Access-Control-Allow-Origin"), "*")
        self.assertEqual(
            health.get_json(),
            {
                "ok": True,
                "default_base_url": "https://aniworld.to",
                "has_handler": True,
            },
        )

        # Public package exports exist and default app reports has_handler=False
        self.assertTrue(callable(run_ui))
        self.assertEqual(AniworldClient.__name__, "AniworldClient")
        self.assertEqual(QueueManager.__name__, "QueueManager")
        self.assertEqual(SettingsManager.__name__, "SettingsManager")
        self.assertEqual(len(DEFAULT_SETTINGS), 14)
        self.assertEqual(DEFAULT_BASE_URL, "https://aniworld.to")
        default_health = create_app(client=self.mock_client).test_client().get("/api/health")
        self.assertEqual(default_health.status_code, 200)
        self.assertFalse(default_health.get_json()["has_handler"])

    def test_search_and_catalog_endpoints(self) -> None:
        self.mock_client.search.return_value = {
            "query": "naruto",
            "base_url": "https://aniworld.to",
            "source": "suggest",
            "count": 1,
            "results": [{"slug": "naruto", "title": "Naruto"}],
        }
        resp = self.client.get("/api/search?q=naruto&refresh=1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["count"], 1)
        self.mock_client.search.assert_called_once_with(
            "naruto", base_url=None, refresh=True
        )

        self.mock_client.get_catalog.return_value = [{"slug": "naruto", "title": "Naruto"}]
        cat = self.client.get("/api/catalog")
        self.assertEqual(cat.status_code, 200)
        self.assertEqual(cat.get_json()["count"], 1)

    def test_series_season_cover_and_cache_clear(self) -> None:
        self.mock_client.get_series.return_value = {"slug": "naruto", "title": "Naruto"}
        s_resp = self.client.get("/api/anime/naruto")
        self.assertEqual(s_resp.status_code, 200)
        self.assertEqual(s_resp.get_json()["slug"], "naruto")

        self.mock_client.get_season.return_value = {"season": "0", "episode_count": 3}
        ep_resp = self.client.get("/api/anime/naruto/season/0")
        self.assertEqual(ep_resp.status_code, 200)
        self.assertEqual(ep_resp.get_json()["episode_count"], 3)

        self.mock_client.fetch_cover.return_value = (b"IMGDATA", "image/jpeg")
        cov_resp = self.client.get(
            "/api/cover?path=/media/images/channel/desktop/naruto?format=jpg"
        )
        self.assertEqual(cov_resp.status_code, 200)
        self.assertEqual(cov_resp.mimetype, "image/jpeg")
        self.assertEqual(cov_resp.data, b"IMGDATA")

        clr_resp = self.client.post("/api/cache/clear")
        self.assertEqual(clr_resp.status_code, 200)
        self.assertEqual(clr_resp.get_json(), {"ok": True})
        self.mock_client.clear_cache.assert_called_once()

    def test_queue_endpoints_end_to_end(self) -> None:
        empty = self.client.get("/api/queue")
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.get_json()["total"], 0)

        items = [
            {
                "url": "https://aniworld.to/anime/naruto/staffel-1/episode-1",
                "slug": "naruto",
                "anime": "Naruto",
                "seasonKey": "1",
                "seasonLabel": "Staffel 1",
                "episode": 1,
                "title_de": "Folge 1",
            },
            {
                "url": "https://aniworld.to/anime/naruto/staffel-1/episode-2",
                "slug": "naruto",
                "anime": "Naruto",
                "seasonKey": "1",
                "seasonLabel": "Staffel 1",
                "episode": 2,
                "title_de": "Folge 2",
            },
        ]
        add_res = self.client.post("/api/queue/items", json={"items": items})
        self.assertEqual(add_res.status_code, 200)
        self.assertEqual(add_res.get_json()["total"], 2)

        re_res = self.client.post(
            "/api/queue/reorder",
            json={"url": items[1]["url"], "direction": "up"},
        )
        self.assertEqual(re_res.status_code, 200)
        self.assertEqual(
            [i["episode"] for i in re_res.get_json()["items"]],
            [2, 1],
        )

        start_res = self.client.post("/api/queue/start")
        self.assertEqual(start_res.status_code, 200)

        deadline = time.monotonic() + 2.0
        snap = {}
        while time.monotonic() < deadline:
            snap = self.client.get("/api/queue").get_json()
            if not snap["running"] and snap["processed"] == 2:
                break
            time.sleep(0.02)

        self.assertEqual(snap["done"], 2)
        self.assertEqual(snap["progress_percent"], 100)
        self.assertEqual(self.single_item_calls, [items[1]["url"], items[0]["url"]])

        clr_done = self.client.post("/api/queue/clear", json={"scope": "done"})
        self.assertEqual(clr_done.status_code, 200)
        self.assertEqual(clr_done.get_json()["total"], 0)

        bad_add = self.client.post("/api/queue/items", json={"items": "nope"})
        self.assertEqual(bad_add.status_code, 400)

    def test_submit_endpoint_custom_default_and_errors(self) -> None:
        payload = {
            "urls": [
                "https://aniworld.to/anime/naruto/staffel-1/episode-1",
                "https://aniworld.to/anime/naruto/staffel-1/episode-1",
                "https://aniworld.to/anime/naruto/staffel-1/episode-2",
            ],
            "items": [{"url": "https://aniworld.to/anime/naruto/staffel-1/episode-1"}],
        }
        res = self.client.post("/api/submit", json=payload)
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["message"], "2 URL(s) verarbeitet.")
        self.assertEqual(
            self.submitted_calls[0][0],
            [
                "https://aniworld.to/anime/naruto/staffel-1/episode-1",
                "https://aniworld.to/anime/naruto/staffel-1/episode-2",
            ],
        )

        # Validation errors -> 400
        bad_empty = self.client.post("/api/submit", json={"urls": []})
        self.assertEqual(bad_empty.status_code, 400)
        self.assertEqual(bad_empty.get_json()["code"], "invalid_request")

        bad_scheme = self.client.post("/api/submit", json={"urls": ["javascript:alert(1)"]})
        self.assertEqual(bad_scheme.status_code, 400)

        # Default dry-run handler when on_submit is omitted
        default_app = create_app(client=self.mock_client).test_client()
        def_res = default_app.post(
            "/api/submit",
            json={"urls": ["https://aniworld.to/anime/naruto/staffel-1/episode-1"]},
        )
        self.assertEqual(def_res.status_code, 200)
        self.assertTrue(def_res.get_json()["ok"])
        self.assertIn("dry-run", def_res.get_json()["message"])

        # Handler exception -> 500
        def failing_handler(_urls: list[str], _items: list[dict]) -> None:
            raise RuntimeError("Tool crashed")

        err_client = create_app(client=self.mock_client, on_submit=failing_handler).test_client()
        err_res = err_client.post(
            "/api/submit",
            json={"urls": ["https://aniworld.to/anime/naruto/staffel-1/episode-1"]},
        )
        self.assertEqual(err_res.status_code, 500)
        self.assertEqual(err_res.get_json()["code"], "handler_error")
        self.assertEqual(err_res.get_json()["error_code"], "errors.unexpected")
        self.assertNotIn("Tool crashed", err_res.get_json()["error"])

    def test_error_mapping(self) -> None:
        self.mock_client.search.side_effect = ValueError("Invalid request")
        r400 = self.client.get("/api/search?q=")
        self.assertEqual(r400.status_code, 400)
        self.assertEqual(r400.get_json()["code"], "invalid_request")

        self.mock_client.get_series.side_effect = AniworldNotFoundError("Not found")
        r404 = self.client.get("/api/anime/unknown")
        self.assertEqual(r404.status_code, 404)
        self.assertEqual(r404.get_json()["code"], "not_found")

        self.mock_client.get_series.side_effect = AniworldNetworkError("Timeout")
        r502 = self.client.get("/api/anime/naruto")
        self.assertEqual(r502.status_code, 502)
        self.assertEqual(r502.get_json()["code"], "network_error")

        self.mock_client.get_series.side_effect = AniworldBlockedError("Cloudflare")
        r503 = self.client.get("/api/anime/naruto")
        self.assertEqual(r503.status_code, 503)
        self.assertEqual(r503.get_json()["code"], "blocked")

    def test_settings_endpoints_callbacks_and_status(self) -> None:
        # Default app without status_provider -> status is None
        plain_client = create_app(client=self.mock_client).test_client()
        plain_get = plain_client.get("/api/settings")
        self.assertEqual(plain_get.status_code, 200)
        plain_data = plain_get.get_json()
        self.assertEqual(plain_data["settings"], DEFAULT_SETTINGS)
        self.assertEqual(plain_data["defaults"], DEFAULT_SETTINGS)
        self.assertIsNone(plain_data["status"])

        # App with initial_settings (including Path), on_settings_change, status_provider
        callback_calls: list[dict] = []

        def on_change(new_settings: dict) -> dict | None:
            callback_calls.append(dict(new_settings))
            if new_settings["download_dir"] == "normalize-me":
                return {**new_settings, "download_dir": "normalized/dir"}
            return None

        def status_fn(settings: dict) -> dict:
            return {
                "browser": {"available": True, "detail": "Chromium"},
                "downloader": {"available": True, "backend": settings["downloader_backend"]},
                "mkvmerge": {"available": False},
            }

        custom_initial = {
            "download_dir": Path("custom_downloads"),
            "preferred_languages": ["ger-sub", "ger-dub"],
            "concurrent_fragments": 6,
            "extractor_timeout": 35,
        }
        received_items: list[dict] = []

        app = create_app(
            client=self.mock_client,
            initial_settings=custom_initial,
            on_settings_change=on_change,
            status_provider=status_fn,
            on_item=lambda _u, item: received_items.append(item) or {"ok": True},
        )
        client = app.test_client()

        get_res = client.get("/api/settings")
        self.assertEqual(get_res.status_code, 200)
        data = get_res.get_json()
        self.assertEqual(data["settings"]["download_dir"], "custom_downloads")
        self.assertEqual(data["settings"]["preferred_languages"], ["ger-sub", "ger-dub"])
        self.assertEqual(data["settings"]["concurrent_fragments"], 6)
        self.assertEqual(data["settings"]["extractor_timeout"], 35.0)
        self.assertEqual(data["defaults"]["download_dir"], "custom_downloads")
        self.assertTrue(data["status"]["browser"]["available"])
        self.assertEqual(data["status"]["downloader"]["backend"], "auto")

        # Update settings via POST /api/settings (dedupes languages & hosters, normalizes case)
        upd_res = client.post(
            "/api/settings",
            json={
                "download_dir": "  my_anime  ",
                "organize_folders": False,
                "preferred_languages": ["GER-DUB", "eng-sub", "ger-dub"],
                "merge_languages": False,
                "deduplicate_audio_languages": False,
                "preferred_hosters": ["VOE", "VidMoly", "voe"],
                "downloader_backend": "yt-dlp",
                "concurrent_fragments": 8,
                "merger_backend": "mkvmerge",
                "extractor_timeout": 45.5,
                "extractor_headless": False,
                "overwrite": False,
                "keep_temp_files": True,
            },
        )
        self.assertEqual(upd_res.status_code, 200)
        upd_data = upd_res.get_json()
        self.assertTrue(upd_data["ok"])
        self.assertEqual(upd_data["settings"]["download_dir"], "my_anime")
        self.assertEqual(upd_data["settings"]["preferred_languages"], ["ger-dub", "eng-sub"])
        self.assertEqual(upd_data["settings"]["preferred_hosters"], ["voe", "vidmoly"])
        self.assertEqual(upd_data["settings"]["downloader_backend"], "yt-dlp")
        self.assertEqual(upd_data["settings"]["merger_backend"], "mkvmerge")
        self.assertEqual(upd_data["settings"]["concurrent_fragments"], 8)
        self.assertEqual(upd_data["settings"]["extractor_timeout"], 45.5)
        self.assertEqual(upd_data["status"]["downloader"]["backend"], "yt-dlp")
        self.assertEqual(len(callback_calls), 1)

        # Callback returning normalized dict overrides committed settings
        norm_res = client.post("/api/settings", json={"download_dir": "normalize-me"})
        self.assertEqual(norm_res.status_code, 200)
        self.assertEqual(norm_res.get_json()["settings"]["download_dir"], "normalized/dir")

        # Queued episode receives current settings snapshot under item["settings"]
        client.post(
            "/api/queue/items",
            json={"items": [{"url": "https://aniworld.to/anime/naruto/staffel-1/episode-1"}]},
        )
        client.post("/api/queue/start")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not received_items:
            time.sleep(0.02)
        self.assertEqual(len(received_items), 1)
        self.assertEqual(received_items[0]["settings"]["download_dir"], "normalized/dir")
        self.assertEqual(received_items[0]["settings"]["downloader_backend"], "yt-dlp")

        # Reset restores initial_settings and calls on_settings_change
        reset_res = client.post("/api/settings/reset")
        self.assertEqual(reset_res.status_code, 200)
        reset_data = reset_res.get_json()
        self.assertTrue(reset_data["ok"])
        self.assertEqual(reset_data["settings"]["download_dir"], "custom_downloads")
        self.assertEqual(reset_data["settings"]["preferred_languages"], ["ger-sub", "ger-dub"])
        self.assertEqual(len(callback_calls), 3)
        self.assertEqual(callback_calls[-1]["download_dir"], "custom_downloads")

    def test_settings_validation_and_callback_errors(self) -> None:
        invalid_payloads = [
            "not-a-dict",
            {"unknown_field": 123},
            {"download_dir": "   "},
            {"preferred_languages": []},
            {"preferred_languages": ["klingon-dub"]},
            {"preferred_hosters": []},
            {"preferred_hosters": ["bad hoster!"]},
            {"downloader_backend": "wget"},
            {"merger_backend": "handbrake"},
            {"concurrent_fragments": 0},
            {"concurrent_fragments": 17},
            {"concurrent_fragments": True},
            {"extractor_timeout": 1.0},
            {"extractor_timeout": 200.0},
            {"extractor_timeout": False},
            {"merge_languages": "yes"},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                res = self.client.post("/api/settings", json=payload)
                self.assertEqual(res.status_code, 400)
                body = res.get_json()
                self.assertEqual(body["code"], "invalid_request")
                self.assertTrue(body["error"])

        # Callback exception returns 500 and leaves active settings unchanged
        def failing_change(_settings: dict) -> None:
            raise RuntimeError("Save failed")

        err_client = create_app(
            client=self.mock_client,
            on_settings_change=failing_change,
        ).test_client()
        res_err = err_client.post("/api/settings", json={"download_dir": "new_dir"})
        self.assertEqual(res_err.status_code, 500)
        self.assertEqual(res_err.get_json()["code"], "settings_handler_error")
        self.assertEqual(res_err.get_json()["error_code"], "errors.unexpected")
        self.assertNotIn("Save failed", res_err.get_json()["error"])
        after = err_client.get("/api/settings").get_json()["settings"]
        self.assertEqual(after["download_dir"], DEFAULT_SETTINGS["download_dir"])

    def test_merge_endpoint_callbacks_dry_run_and_validation(self) -> None:
        dry_client = create_app(client=self.mock_client).test_client()
        dry_res = dry_client.post(
            "/api/merge",
            json={
                "output_path": "downloads/ep1.mkv",
                "inputs": [{"path": "tmp/ep1_ger.mp4", "language": "GER", "title": "Deutsch", "default": True}],
            },
        )
        self.assertEqual(dry_res.status_code, 200)
        dry_data = dry_res.get_json()
        self.assertTrue(dry_data["ok"])
        self.assertTrue(dry_data["dry_run"])
        self.assertEqual(dry_data["input_count"], 1)

        seen_jobs: list[dict] = []

        def fake_merge(job: dict) -> dict:
            seen_jobs.append(job)
            return {"ok": True, "message": "Merged"}

        custom_client = create_app(
            client=self.mock_client,
            on_merge=fake_merge,
            initial_settings={"merger_backend": "mkvmerge", "overwrite": False},
        ).test_client()
        res = custom_client.post(
            "/api/merge",
            json={
                "output_path": "  downloads/ep1.mkv  ",
                "inputs": [
                    {"path": " tmp/ger.mp4 ", "language": "GER", "title": "Deutsch", "default": True},
                    {"path": "tmp/jpn.mp4"},
                ],
                "delete_sources": True,
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["message"], "Merged")
        self.assertEqual(len(seen_jobs), 1)
        job = seen_jobs[0]
        self.assertEqual(job["output_path"], "downloads/ep1.mkv")
        self.assertEqual(job["backend"], "mkvmerge")
        self.assertFalse(job["overwrite"])
        self.assertTrue(job["delete_sources"])
        self.assertEqual(job["inputs"][0], {"path": "tmp/ger.mp4", "language": "ger", "title": "Deutsch", "default": True})
        self.assertEqual(job["inputs"][1], {"path": "tmp/jpn.mp4", "language": "und", "title": "", "default": False})
        self.assertEqual(job["settings"]["merger_backend"], "mkvmerge")

        for bad in (
            "nope",
            {"output_path": " ", "inputs": [{"path": "a.mp4"}]},
            {"output_path": "out.mkv", "inputs": []},
            {"output_path": "out.mkv", "inputs": [{"path": ""}]},
            {"output_path": "out.mkv", "inputs": [{"path": "a.mp4"}], "backend": "invalid"},
        ):
            with self.subTest(bad=bad):
                r = custom_client.post("/api/merge", json=bad)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.get_json()["code"], "invalid_request")

        def broken_merge(_job: dict) -> None:
            raise RuntimeError("mkvmerge crashed")

        err_client = create_app(client=self.mock_client, on_merge=broken_merge).test_client()
        err_res = err_client.post(
            "/api/merge",
            json={"output_path": "out.mkv", "inputs": [{"path": "a.mp4"}]},
        )
        self.assertEqual(err_res.status_code, 500)
        self.assertEqual(err_res.get_json()["code"], "merge_handler_error")
        self.assertEqual(err_res.get_json()["error_code"], "errors.unexpected")
        self.assertNotIn("mkvmerge crashed", err_res.get_json()["error"])

    def test_browse_and_queue_progress_endpoints(self) -> None:
        self.mock_client.get_browse.return_value = {
            "category": "popular",
            "base_url": "https://aniworld.to",
            "source": "/beliebte-animes",
            "count": 3,
            "results": [
                {"slug": "a", "title": "A"},
                {"slug": "b", "title": "B"},
                {"slug": "c", "title": "C"},
            ],
        }
        res = self.client.get("/api/browse?category=popular&offset=1&limit=1")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["total"], 3)
        self.assertEqual(body["count"], 1)
        self.assertTrue(body["has_more"])
        self.assertEqual(body["results"][0]["slug"], "b")

        self.assertEqual(self.client.get("/api/browse?offset=-1").status_code, 400)
        self.assertEqual(self.client.get("/api/browse?limit=999").status_code, 400)

        url = "https://aniworld.to/anime/naruto/staffel-1/episode-1"
        self.client.post("/api/queue/items", json={"items": [{"url": url}]})
        prog_res = self.client.post(
            "/api/queue/progress",
            json={"url": url, "progress": 42.5, "message": "Downloading", "stage": "dl"},
        )
        self.assertEqual(prog_res.status_code, 200)
        bad_prog = self.client.post("/api/queue/progress", json={"url": url, "progress": "fifty"})
        self.assertEqual(bad_prog.status_code, 400)

    def test_probe_endpoint_callbacks_dry_run_and_validation(self) -> None:
        dry_client = create_app(client=self.mock_client).test_client()
        dry_res = dry_client.post(
            "/api/probe",
            json={"url": "https://aniworld.to/anime/naruto/staffel-1/episode-1"},
        )
        self.assertEqual(dry_res.status_code, 200)
        dry_body = dry_res.get_json()
        self.assertTrue(dry_body["ok"])
        self.assertTrue(dry_body["dry_run"])

        seen_jobs: list[dict] = []

        def fake_probe(job: dict) -> dict:
            seen_jobs.append(job)
            return {
                "ok": True,
                "target": job["url"] or job["path"],
                "variants": [{"label": "GerDub", "video": {"summary": "1080p H264"}, "audio": []}],
                "best_video": {"summary": "1080p H264"},
                "errors": [],
            }

        custom_client = create_app(client=self.mock_client, on_probe=fake_probe).test_client()
        res = custom_client.post(
            "/api/probe",
            json={"url": "https://aniworld.to/anime/naruto/staffel-1/episode-1", "all_languages": True},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["best_video"]["summary"], "1080p H264")
        self.assertEqual(len(seen_jobs), 1)
        self.assertTrue(seen_jobs[0]["all_languages"])

        # Validation errors -> 400
        self.assertEqual(custom_client.post("/api/probe", json={}).status_code, 400)
        self.assertEqual(custom_client.post("/api/probe", json={"url": "javascript:alert(1)"}).status_code, 400)
        self.assertEqual(
            custom_client.post(
                "/api/probe",
                json={"url": "https://aniworld.to/anime/naruto/staffel-1/episode-1", "all_languages": "yes"},
            ).status_code,
            400,
        )


if __name__ == "__main__":
    unittest.main()
