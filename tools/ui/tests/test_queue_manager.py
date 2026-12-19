"""Unit tests for the strictly sequential single-worker QueueManager."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.ui.queue_manager import QueueManager


def _make_item(ep: int, slug: str = "naruto") -> dict:
    return {
        "url": f"https://aniworld.to/anime/{slug}/staffel-1/episode-{ep}",
        "slug": slug,
        "anime": "Naruto",
        "seasonKey": "1",
        "seasonLabel": "Staffel 1",
        "episode": ep,
        "title_de": f"Folge {ep}",
        "title_en": f"Episode {ep}",
        "languages": ["ger-dub"],
    }


def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out waiting for queue state.")


class QueueManagerTests(unittest.TestCase):
    def test_strictly_sequential_execution_and_progress(self) -> None:
        lock = threading.Lock()
        active = 0
        max_active = 0
        order: list[str] = []

        def handler(url: str, _item: dict) -> dict:
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
                order.append(url)
            time.sleep(0.03)
            with lock:
                active -= 1
            return {"ok": True, "message": "OK"}

        qm = QueueManager(handler=handler)
        qm.add_items([_make_item(1), _make_item(2), _make_item(3), _make_item(1)])  # duplicate ignored
        snap0 = qm.snapshot()
        self.assertEqual(snap0["total"], 3)
        self.assertEqual(snap0["pending"], 3)
        self.assertEqual(snap0["progress_percent"], 0)

        qm.start()
        _wait_until(lambda: not qm.snapshot()["running"] and qm.snapshot()["processed"] == 3)

        final = qm.snapshot()
        self.assertEqual(max_active, 1)
        self.assertEqual(final["done"], 3)
        self.assertEqual(final["error"], 0)
        self.assertEqual(final["progress_percent"], 100)
        self.assertEqual(
            order,
            [
                "https://aniworld.to/anime/naruto/staffel-1/episode-1",
                "https://aniworld.to/anime/naruto/staffel-1/episode-2",
                "https://aniworld.to/anime/naruto/staffel-1/episode-3",
            ],
        )

    def test_error_isolation_and_retry(self) -> None:
        attempts: dict[str, int] = {}

        def handler(url: str, _item: dict) -> dict:
            attempts[url] = attempts.get(url, 0) + 1
            if url.endswith("episode-2") and attempts[url] == 1:
                raise RuntimeError("Temporärer Fehler")
            return {"ok": True, "message": "Fertig"}

        qm = QueueManager(handler=handler)
        qm.add_items([_make_item(1), _make_item(2), _make_item(3)])
        qm.start()
        _wait_until(lambda: not qm.snapshot()["running"])

        mid = qm.snapshot()
        self.assertEqual(mid["done"], 2)
        self.assertEqual(mid["error"], 1)
        self.assertEqual(mid["processed"], 3)
        self.assertEqual(mid["progress_percent"], 100)

        qm.retry_failed()
        self.assertEqual(qm.snapshot()["pending"], 1)
        self.assertEqual(qm.snapshot()["error"], 0)

        qm.start()
        _wait_until(lambda: not qm.snapshot()["running"])
        end = qm.snapshot()
        self.assertEqual(end["done"], 3)
        self.assertEqual(end["error"], 0)

    def test_graceful_stop_and_protect_running_item(self) -> None:
        first_started = threading.Event()
        release_first = threading.Event()
        processed_urls: list[str] = []

        def handler(url: str, _item: dict) -> dict:
            processed_urls.append(url)
            if url.endswith("episode-1"):
                first_started.set()
                release_first.wait(timeout=2.0)
            return {"ok": True}

        qm = QueueManager(handler=handler)
        qm.add_items([_make_item(1), _make_item(2)])
        qm.start()
        self.assertTrue(first_started.wait(timeout=2.0))

        # Running item cannot be removed; stop waits until current finishes.
        ep1_url = _make_item(1)["url"]
        qm.remove_urls([ep1_url])
        self.assertEqual(qm.snapshot()["total"], 2)
        qm.stop()
        self.assertTrue(qm.snapshot()["stop_requested"])

        release_first.set()
        _wait_until(lambda: not qm.snapshot()["running"])

        snap = qm.snapshot()
        self.assertEqual(processed_urls, [ep1_url])
        self.assertEqual(snap["done"], 1)
        self.assertEqual(snap["pending"], 1)
        self.assertEqual(snap["progress_percent"], 50)

    def test_reorder_and_clear_scopes(self) -> None:
        qm = QueueManager(handler=lambda _u, _i: {"ok": True})
        qm.add_items([_make_item(1), _make_item(2), _make_item(3)])

        qm.reorder(_make_item(3)["url"], "up")
        self.assertEqual(
            [i["episode"] for i in qm.snapshot()["items"]],
            [1, 3, 2],
        )

        qm.start()
        _wait_until(lambda: not qm.snapshot()["running"])
        qm.add_items([_make_item(4)])
        qm.clear("done")
        self.assertEqual([i["episode"] for i in qm.snapshot()["items"]], [4])

        qm.clear("all")
        self.assertEqual(qm.snapshot()["total"], 0)

    def test_validation_errors(self) -> None:
        qm = QueueManager(handler=lambda _u, _i: {"ok": True})
        with self.assertRaises(ValueError):
            qm.add_items([{"url": "javascript:alert(1)"}])
        with self.assertRaises(ValueError):
            qm.reorder(_make_item(1)["url"], "sideways")
        with self.assertRaises(ValueError):
            qm.clear("invalid")

    def test_settings_snapshot_passed_per_episode(self) -> None:
        lock = threading.Lock()
        active_settings = {
            "download_dir": "first",
            "preferred_languages": ["ger-dub"],
            "concurrent_fragments": 4,
        }
        first_started = threading.Event()
        release_first = threading.Event()
        captured: list[tuple[int | None, dict]] = []

        def provider() -> dict:
            with lock:
                return dict(active_settings)

        def handler(_url: str, item: dict) -> dict:
            captured.append((item.get("episode"), item.get("settings")))
            if item.get("episode") == 1:
                first_started.set()
                release_first.wait(timeout=2.0)
            return {"ok": True}

        qm = QueueManager(handler=handler, settings_provider=provider)
        qm.add_items([_make_item(1), _make_item(2)])
        qm.start()
        self.assertTrue(first_started.wait(timeout=2.0))

        # Mutate settings while episode 1 is running; episode 2 must see the new snapshot.
        with lock:
            active_settings["download_dir"] = "second"
            active_settings["concurrent_fragments"] = 8

        release_first.set()
        _wait_until(lambda: not qm.snapshot()["running"])

        self.assertEqual(len(captured), 2)
        self.assertEqual(captured[0][0], 1)
        self.assertEqual(captured[0][1]["download_dir"], "first")
        self.assertEqual(captured[0][1]["concurrent_fragments"], 4)
        self.assertEqual(captured[1][0], 2)
        self.assertEqual(captured[1][1]["download_dir"], "second")
        self.assertEqual(captured[1][1]["concurrent_fragments"], 8)

    def test_live_progress_updates_and_overall_percent(self) -> None:
        reported = threading.Event()
        release = threading.Event()

        def handler(_url: str, item: dict) -> dict:
            if item.get("episode") == 1:
                report = item["report_progress"]
                report(-5, "Start", stage="Prep")
                report(50, "Downloading...", stage="Download")
                reported.set()
                release.wait(timeout=2.0)
                report(150, "Finalizing", stage="Merge")
            return {"ok": True, "message": "Fertig"}

        qm = QueueManager(handler=handler)
        qm.add_items([_make_item(1), _make_item(2)])
        qm.start()
        self.assertTrue(reported.wait(timeout=2.0))

        mid = qm.snapshot()
        self.assertEqual(mid["current_item"]["progress"], 50.0)
        self.assertEqual(mid["current_item"]["stage"], "Download")
        self.assertEqual(mid["current_item"]["message"], "Downloading...")
        self.assertEqual(mid["running_progress_percent"], 25.0)
        self.assertEqual(mid["progress_percent"], 25)

        release.set()
        _wait_until(lambda: not qm.snapshot()["running"])
        end = qm.snapshot()
        self.assertEqual(end["done"], 2)
        self.assertEqual(end["progress_percent"], 100)
        self.assertEqual(end["items"][0]["progress"], 100.0)
        self.assertEqual(end["items"][1]["progress"], 100.0)

        with self.assertRaises(ValueError):
            qm.update_progress(_make_item(1)["url"], progress=True)


if __name__ == "__main__":
    unittest.main()
