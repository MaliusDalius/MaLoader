"""API and route tests for the Flask server."""

from __future__ import annotations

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
    AniworldClient,
    QueueManager,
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
        self.assertIn("AniWorld Übersicht", html_body)
        for element_id in (
            "tab-catalog-btn",
            "tab-queue-btn",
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
        app_js.close()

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
        self.assertIn("Dry-Run", def_res.get_json()["message"])

        # Handler exception -> 500
        def failing_handler(_urls: list[str], _items: list[dict]) -> None:
            raise RuntimeError("Tool abgestürzt")

        err_client = create_app(client=self.mock_client, on_submit=failing_handler).test_client()
        err_res = err_client.post(
            "/api/submit",
            json={"urls": ["https://aniworld.to/anime/naruto/staffel-1/episode-1"]},
        )
        self.assertEqual(err_res.status_code, 500)
        self.assertEqual(err_res.get_json()["code"], "handler_error")
        self.assertIn("Tool abgestürzt", err_res.get_json()["error"])

    def test_error_mapping(self) -> None:
        self.mock_client.search.side_effect = ValueError("Ungültige Anfrage")
        r400 = self.client.get("/api/search?q=")
        self.assertEqual(r400.status_code, 400)
        self.assertEqual(r400.get_json()["code"], "invalid_request")

        self.mock_client.get_series.side_effect = AniworldNotFoundError("Nicht gefunden")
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


if __name__ == "__main__":
    unittest.main()
