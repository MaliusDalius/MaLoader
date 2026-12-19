"""Unit and end-to-end tests for stream_detector.py using local HTTP servers."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

try:
    from . import stream_detector as sd
except ImportError:
    import stream_detector as sd


EXAMPLE_QUERY = (
    "t=9mwvBzYwG8w63ZJ_duZB7oMci4Mxa5F2IKwH_erKSEU&s=1797537165&e=14400"
    "&f=95861531&node=TXWk/zzYItfWWwTa7lZdmD/qWq20WSWk3SuDLOC7sjM=&i=92.211"
    "&sp=2500&asn=3209&q=h,n,l&rq=BKtz2uTt9qgsqnRSoll46SzsPfzpnQhVVe6lGByY"
)

SAMPLE_M3U8 = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nindex.m3u8\n"
SAMPLE_MPD = '<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011"></MPD>'


class _LocalSite:
    """Thread-backed local HTTP server serving dynamic route handlers."""

    def __init__(self, host: str = "127.0.0.1") -> None:
        self.host = host
        self.routes: dict[str, tuple[int, str, bytes, dict[str, str]]] = {}

        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                path_only = self.path.split("?", 1)[0]
                entry = site.routes.get(self.path) or site.routes.get(path_only)
                if entry is None:
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain")
                    self.end_headers()
                    self.wfile.write(b"not found")
                    return

                status, content_type, body, extra_headers = entry
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                for k, v in extra_headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
                self.end_headers()

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

        self._server = ThreadingHTTPServer((host, 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def add(
        self,
        path: str,
        body: str | bytes,
        content_type: str = "text/html; charset=utf-8",
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.routes[path] = (status, content_type, raw, headers or {})

    def url(self, path: str, host: str | None = None) -> str:
        return f"http://{host or self.host}:{self.port}{path}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


class UnitMatchingTests(unittest.TestCase):
    def test_extension_matching_and_false_positives(self) -> None:
        example = (
            "https://usercontent-media-cdn-w6d2kuc3ehpz4wnczfyz.latencywriter-uplink.com"
            f"/engine/hls2-c/01/19172/jaes3uipe71c_,h,n,l,.urlset/master.m3u8?{EXAMPLE_QUERY}"
        )
        self.assertTrue(sd.matches_stream_extension(example, ("m3u8", "mpd")))
        self.assertFalse(sd.matches_stream_extension(example, ("mpd",)))

        # .m3u8 inside query param only must NOT match
        self.assertFalse(
            sd.matches_stream_extension(
                "https://tracker.example.com/pixel?ref=https://cdn.example.com/master.m3u8",
                ("m3u8", "mpd"),
            )
        )
        # Non-http schemes must NOT match
        self.assertFalse(sd.matches_stream_extension("blob:https://example.com/master.m3u8"))
        self.assertFalse(sd.matches_stream_extension("data:application/vnd.apple.mpegurl,master.m3u8"))

    def test_mime_matching_and_prioritization(self) -> None:
        self.assertTrue(
            sd.matches_stream_mime("application/vnd.apple.mpegurl; charset=utf-8", None, ("m3u8",))
        )
        self.assertTrue(
            sd.matches_stream_mime(
                "application/octet-stream",
                {"Content-Type": "application/dash+xml; charset=utf-8"},
                ("m3u8", "mpd"),
            )
        )
        self.assertFalse(sd.matches_stream_mime("text/html", {"Content-Type": "text/html"}, ("m3u8", "mpd")))

        ordered = sd.prioritize_streams(
            [
                "https://cdn.example.com/seg/index.m3u8",
                "https://cdn.example.com/master.m3u8?t=1",
                "https://cdn.example.com/seg/index.m3u8",
            ]
        )
        self.assertEqual(
            ordered,
            [
                "https://cdn.example.com/master.m3u8?t=1",
                "https://cdn.example.com/seg/index.m3u8",
            ],
        )


class HeadlessBrowserE2ETests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.browser_path = sd.find_browser()
        cls.site_primary = _LocalSite("127.0.0.1")
        cls.site_embed = _LocalSite("127.0.0.1")

        # 1) Direct HLS fetch with full query string
        hls_path = f"/engine/hls2-c/01/19172/jaes3uipe71c_,h,n,l,.urlset/master.m3u8?{EXAMPLE_QUERY}"
        cls.site_primary.add(hls_path, SAMPLE_M3U8, "application/vnd.apple.mpegurl")
        cls.site_primary.add(
            "/direct",
            f"""<!doctype html><html><body>
            <script>fetch({json.dumps(hls_path)});</script>
            </body></html>""",
        )

        # 2) Extensionless endpoint detected by MIME type
        cls.site_primary.add("/api/stream/42", SAMPLE_M3U8, "application/vnd.apple.mpegurl")
        cls.site_primary.add(
            "/mime-only",
            """<!doctype html><html><body>
            <script>fetch("/api/stream/42?token=xyz987");</script>
            </body></html>""",
        )

        # 3) DASH .mpd endpoint
        cls.site_primary.add("/video/manifest.mpd", SAMPLE_MPD, "application/dash+xml")
        cls.site_primary.add(
            "/dash",
            """<!doctype html><html><body>
            <script>fetch("/video/manifest.mpd?id=99");</script>
            </body></html>""",
        )

        # 4) Cross-origin OOPIF iframe (127.0.0.1 -> localhost)
        cls.site_embed.add("/cdn/embed/master.m3u8", SAMPLE_M3U8, "application/vnd.apple.mpegurl")
        cls.site_embed.add(
            "/embed",
            """<!doctype html><html><body>
            <script>fetch("/cdn/embed/master.m3u8?sig=oopif");</script>
            </body></html>""",
        )
        embed_url = cls.site_embed.url("/embed", host="localhost")
        cls.site_primary.add(
            "/oopif",
            f"""<!doctype html><html><body>
            <iframe src="{embed_url}"></iframe>
            </body></html>""",
        )

        # 5) Play-button click required (autoplay trigger)
        cls.site_primary.add("/clicked/master.m3u8", SAMPLE_M3U8, "application/vnd.apple.mpegurl")
        cls.site_primary.add(
            "/click-play",
            """<!doctype html><html><body>
            <button class="vjs-big-play-button" style="width:80px;height:40px"
              onclick="fetch('/clicked/master.m3u8?auto=1')">Play</button>
            </body></html>""",
        )

        # 6) Page without any stream
        cls.site_primary.add("/empty", "<!doctype html><html><body><p>No video</p></body></html>")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.site_primary.close()
        cls.site_embed.close()

    async def test_direct_hls_preserves_query_string(self) -> None:
        expected = self.site_primary.url(
            f"/engine/hls2-c/01/19172/jaes3uipe71c_,h,n,l,.urlset/master.m3u8?{EXAMPLE_QUERY}"
        )
        async with sd.StreamDetector(concurrency=2, timeout=8.0, browser_path=self.browser_path) as det:
            res = await det.detect(self.site_primary.url("/direct"))
        self.assertIsNone(res.error)
        self.assertEqual(res.stream, expected)

    async def test_extensionless_mime_detection(self) -> None:
        expected = self.site_primary.url("/api/stream/42?token=xyz987")
        async with sd.StreamDetector(concurrency=2, timeout=8.0, browser_path=self.browser_path) as det:
            res = await det.detect(self.site_primary.url("/mime-only"))
        self.assertIsNone(res.error)
        self.assertEqual(res.stream, expected)

    async def test_dash_and_format_filtering(self) -> None:
        expected_mpd = self.site_primary.url("/video/manifest.mpd?id=99")
        async with sd.StreamDetector(
            concurrency=2, timeout=6.0, formats=("m3u8", "mpd"), browser_path=self.browser_path
        ) as det:
            res_both = await det.detect(self.site_primary.url("/dash"))
        self.assertEqual(res_both.stream, expected_mpd)

        async with sd.StreamDetector(
            concurrency=2, timeout=1.5, formats=("m3u8",), autoplay=False, browser_path=self.browser_path
        ) as det:
            res_m3u8_only = await det.detect(self.site_primary.url("/dash"))
        self.assertEqual(res_m3u8_only.streams, [])

    async def test_cross_origin_oopif_iframe(self) -> None:
        expected = self.site_embed.url("/cdn/embed/master.m3u8?sig=oopif", host="localhost")
        async with sd.StreamDetector(concurrency=2, timeout=8.0, browser_path=self.browser_path) as det:
            res = await det.detect(self.site_primary.url("/oopif"))
        self.assertIsNone(res.error)
        self.assertEqual(res.stream, expected)

    async def test_autoplay_play_button_click(self) -> None:
        expected = self.site_primary.url("/clicked/master.m3u8?auto=1")
        async with sd.StreamDetector(
            concurrency=2, timeout=8.0, autoplay=True, browser_path=self.browser_path
        ) as det:
            res = await det.detect(self.site_primary.url("/click-play"))
        self.assertIsNone(res.error)
        self.assertEqual(res.stream, expected)

    async def test_concurrent_batch_preserves_order_and_isolates_tabs(self) -> None:
        urls = [
            self.site_primary.url("/direct"),
            self.site_primary.url("/empty"),
            self.site_primary.url("/dash"),
            self.site_primary.url("/mime-only"),
        ]
        async with sd.StreamDetector(
            concurrency=4, timeout=2.0, autoplay=False, browser_path=self.browser_path
        ) as det:
            results = await det.detect_many(urls)

        self.assertEqual([r.url for r in results], urls)
        self.assertIn("master.m3u8", results[0].stream or "")
        self.assertEqual(results[1].streams, [])
        self.assertIn("manifest.mpd", results[2].stream or "")
        self.assertIn("/api/stream/42?token=xyz987", results[3].stream or "")

    def test_cli_plain_json_ndjson_and_file_input(self) -> None:
        script = os.path.join(os.path.dirname(__file__), "stream_detector.py")
        direct_url = self.site_primary.url("/direct")
        dash_url = self.site_primary.url("/dash")

        # Plain output
        proc = subprocess.run(
            [sys.executable, script, "-t", "8", direct_url],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertIn(EXAMPLE_QUERY, lines[0])

        # File input + --json
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as tf:
            tf.write(f"# comment\n{direct_url}\n\n{dash_url}\n")
            temp_path = tf.name
        try:
            proc_json = subprocess.run(
                [sys.executable, script, "-f", temp_path, "-c", "2", "-t", "8", "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_json.returncode, 0, proc_json.stderr)
            parsed = json.loads(proc_json.stdout)
            self.assertEqual([item["url"] for item in parsed], [direct_url, dash_url])
            self.assertEqual(len(parsed[0]["streams"]), 1)
            self.assertEqual(len(parsed[1]["streams"]), 1)
        finally:
            os.remove(temp_path)

        # --ndjson
        proc_ndjson = subprocess.run(
            [sys.executable, script, "-t", "8", "--ndjson", direct_url, dash_url],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_ndjson.returncode, 0, proc_ndjson.stderr)
        nd_items = [json.loads(line) for line in proc_ndjson.stdout.splitlines() if line.strip()]
        self.assertEqual(len(nd_items), 2)
        self.assertEqual({item["url"] for item in nd_items}, {direct_url, dash_url})


if __name__ == "__main__":
    unittest.main()
