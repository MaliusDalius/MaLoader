#!/usr/bin/env python3
"""Minimal, high-performance HLS (.m3u8) and DASH (.mpd) stream URL detector.

Mimics "The Stream Detector" browser extension using Chrome/Edge headless mode
via the Chrome DevTools Protocol (CDP) over raw asyncio WebSockets — zero
external Python dependencies required.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
from dataclasses import dataclass
import json
import os
import re
import shutil
import struct
import sys
import tempfile
from typing import AsyncIterator, Awaitable, Callable, Iterable
from urllib.parse import urlsplit

__all__ = [
    "DetectionResult",
    "StreamDetector",
    "detect_stream",
    "detect_stream_sync",
    "detect_streams",
    "detect_streams_sync",
    "find_browser",
]

DEFAULT_FORMATS: tuple[str, ...] = ("m3u8", "mpd")

FORMAT_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "m3u8": (".m3u8",),
    "mpd": (".mpd",),
}

FORMAT_MIME_TYPES: dict[str, frozenset[str]] = {
    "m3u8": frozenset(
        {
            "application/vnd.apple.mpegurl",
            "application/x-mpegurl",
            "audio/mpegurl",
            "audio/x-mpegurl",
        }
    ),
    "mpd": frozenset(
        {
            "application/dash+xml",
            "video/vnd.mpeg.dash.mpd",
        }
    ),
}

BLOCKED_ASSET_PATTERNS: tuple[str, ...] = (
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.webp",
    "*.ico",
    "*.woff",
    "*.woff2",
    "*.ttf",
    "*.otf",
)

AUTOPLAY_JS = """
(() => {
  try {
    for (const v of document.querySelectorAll('video')) {
      v.muted = true;
      const p = v.play && v.play();
      if (p && typeof p.catch === 'function') p.catch(() => {});
    }
    const selectors = [
      '.vjs-big-play-button',
      '.jw-icon-display',
      '.plyr__control--overlaid',
      '.ytp-large-play-button',
      '[aria-label*="Play" i]',
      '[title*="Play" i]',
      'button[class*="play" i]',
      'div[class*="play-button" i]',
      'div[class*="playBtn" i]'
    ];
    for (const sel of selectors) {
      for (const el of document.querySelectorAll(sel)) {
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          el.click();
        }
      }
    }
  } catch (_) {}
})();
"""

_DEVTOOLS_WS_RE = re.compile(r"DevTools listening on (ws://\S+)")


@dataclass(slots=True)
class DetectionResult:
    """Result for a single inspected input URL."""

    url: str
    streams: list[str]
    error: str | None = None

    @property
    def stream(self) -> str | None:
        """Return the highest-priority detected stream URL, if any."""
        return self.streams[0] if self.streams else None


def normalize_formats(formats: Iterable[str] | str) -> tuple[str, ...]:
    """Validate and normalize requested manifest formats."""
    if isinstance(formats, str):
        items = [part.strip().lower().lstrip(".") for part in formats.split(",") if part.strip()]
    else:
        items = [str(part).strip().lower().lstrip(".") for part in formats if str(part).strip()]
    if not items:
        raise ValueError("At least one format must be specified (e.g. 'm3u8', 'mpd').")
    deduped: list[str] = []
    for fmt in items:
        if fmt not in FORMAT_EXTENSIONS:
            supported = ", ".join(sorted(FORMAT_EXTENSIONS))
            raise ValueError(f"Unsupported format {fmt!r}. Supported: {supported}.")
        if fmt not in deduped:
            deduped.append(fmt)
    return tuple(deduped)


def is_http_url(url: str) -> bool:
    """Return True only for http:// and https:// URLs."""
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        return False
    return scheme in ("http", "https")


def matches_stream_extension(url: str, formats: tuple[str, ...] = DEFAULT_FORMATS) -> bool:
    """Check whether a URL's path (ignoring query string/fragment) ends with a stream extension."""
    if not is_http_url(url):
        return False
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    for fmt in formats:
        if path.endswith(FORMAT_EXTENSIONS[fmt]):
            return True
    return False


def matches_stream_mime(
    mime_type: str | None,
    headers: dict[str, str] | None = None,
    formats: tuple[str, ...] = DEFAULT_FORMATS,
) -> bool:
    """Check whether response mimeType or Content-Type header indicates a stream manifest."""
    allowed: set[str] = set()
    for fmt in formats:
        allowed.update(FORMAT_MIME_TYPES[fmt])

    candidates: list[str] = []
    if mime_type:
        candidates.append(mime_type)
    if headers:
        for key, value in headers.items():
            if key.lower() == "content-type" and value:
                candidates.append(value)

    for raw in candidates:
        normalized = raw.split(";", 1)[0].strip().lower()
        if normalized in allowed:
            return True
    return False


def is_master_manifest(url: str) -> bool:
    """Heuristic for master/index playlist URLs."""
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    filename = path.rsplit("/", 1)[-1]
    return "master" in filename


def prioritize_streams(streams: Iterable[str]) -> list[str]:
    """Deduplicate stream URLs and place master manifests first while preserving order."""
    masters: list[str] = []
    others: list[str] = []
    seen: set[str] = set()
    for url in streams:
        if url in seen:
            continue
        seen.add(url)
        if is_master_manifest(url):
            masters.append(url)
        else:
            others.append(url)
    return masters + others


def find_browser(explicit: str | None = None) -> str:
    """Locate Chrome, Edge, Chromium, or Brave executable on the system."""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    for env_key in ("CHROME_PATH", "BROWSER_PATH"):
        env_val = os.environ.get(env_key)
        if env_val:
            candidates.append(env_val)

    if sys.platform == "win32":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app_data = os.environ.get("LocalAppData", "")
        rel_paths = (
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"Chromium\Application\chrome.exe",
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
        )
        for base in (program_files, program_files_x86, local_app_data):
            if base:
                for rel in rel_paths:
                    candidates.append(os.path.join(base, rel))
        which_names = ("chrome", "chrome.exe", "msedge", "msedge.exe", "chromium", "brave")
    elif sys.platform == "darwin":
        candidates.extend(
            (
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
                "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            )
        )
        which_names = ("google-chrome", "chromium", "microsoft-edge")
    else:
        which_names = (
            "google-chrome",
            "google-chrome-stable",
            "chromium",
            "chromium-browser",
            "microsoft-edge",
            "microsoft-edge-stable",
            "brave-browser",
        )

    for path in candidates:
        if path and os.path.isfile(path):
            return path
    for name in which_names:
        resolved = shutil.which(name)
        if resolved:
            return resolved

    raise FileNotFoundError(
        "No Chromium-based browser found (Chrome/Edge/Chromium/Brave). "
        "Pass browser_path/--browser or set CHROME_PATH."
    )


class _CDPError(RuntimeError):
    """Error returned by a CDP command."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"CDP error {code}: {message}")
        self.code = code
        self.message = message


class _CDPWebSocket:
    """Minimal RFC 6455 asyncio WebSocket client for local ws:// CDP endpoints."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._send_lock = asyncio.Lock()
        self._closed = False

    @classmethod
    async def connect(cls, ws_url: str, timeout: float = 10.0) -> _CDPWebSocket:
        parsed = urlsplit(ws_url)
        if parsed.scheme != "ws" or not parsed.hostname or not parsed.port:
            raise ValueError(f"Unsupported CDP WebSocket URL: {ws_url!r}")

        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(parsed.hostname, parsed.port),
            timeout=timeout,
        )
        try:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            handshake = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {parsed.hostname}:{parsed.port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "\r\n"
            )
            writer.write(handshake.encode("ascii"))
            await asyncio.wait_for(writer.drain(), timeout=timeout)

            raw_headers = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout)
            status_line = raw_headers.split(b"\r\n", 1)[0].decode("latin1")
            if " 101 " not in status_line:
                raise ConnectionError(f"WebSocket upgrade failed: {status_line}")
        except BaseException:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            raise

        return cls(reader, writer)

    async def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise ConnectionError("WebSocket is closed.")
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))

        mask = os.urandom(4)
        header.extend(mask)
        masked_payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))

        async with self._send_lock:
            if self._closed:
                raise ConnectionError("WebSocket is closed.")
            self._writer.write(bytes(header) + masked_payload)
            await self._writer.drain()

    async def send_text(self, text: str) -> None:
        await self._send_frame(0x1, text.encode("utf-8"))

    async def recv_text(self) -> str | None:
        fragments: list[bytes] = []
        message_opcode: int | None = None

        while True:
            try:
                b1, b2 = await self._reader.readexactly(2)
            except (asyncio.IncompleteReadError, ConnectionError, OSError):
                self._closed = True
                return None

            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F

            if length == 126:
                (length,) = struct.unpack("!H", await self._reader.readexactly(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", await self._reader.readexactly(8))

            mask_key = await self._reader.readexactly(4) if masked else b""
            payload = await self._reader.readexactly(length) if length else b""
            if masked and payload:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                if not self._closed:
                    with contextlib.suppress(Exception):
                        await self._send_frame(0x8, payload[:2])
                    self._closed = True
                return None
            if opcode == 0x9:  # Ping
                with contextlib.suppress(Exception):
                    await self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue

            if opcode != 0x0:
                message_opcode = opcode
                fragments = [payload]
            else:
                if message_opcode is None:
                    continue
                fragments.append(payload)

            if fin:
                data = b"".join(fragments)
                if message_opcode == 0x1:
                    return data.decode("utf-8", errors="replace")
                fragments.clear()
                message_opcode = None

    async def close(self) -> None:
        if not self._closed:
            with contextlib.suppress(Exception):
                await self._send_frame(0x8, b"")
            self._closed = True
        self._writer.close()
        with contextlib.suppress(Exception):
            await self._writer.wait_closed()


class _CDPClient:
    """Async multiplexed CDP client supporting flattened target sessions."""

    def __init__(
        self,
        ws: _CDPWebSocket,
        on_event: Callable[[str, dict, str | None], Awaitable[None] | None],
    ) -> None:
        self._ws = ws
        self._on_event = on_event
        self._next_id = 0
        self._pending: dict[int, asyncio.Future[dict]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._closed = False

    def start(self) -> None:
        self._reader_task = asyncio.create_task(self._read_loop(), name="cdp-reader")

    async def send(
        self,
        method: str,
        params: dict | None = None,
        session_id: str | None = None,
        timeout: float = 10.0,
    ) -> dict:
        if self._closed:
            raise ConnectionError("CDP client is closed.")
        self._next_id += 1
        cmd_id = self._next_id
        payload: dict[str, object] = {"id": cmd_id, "method": method}
        if params:
            payload["params"] = params
        if session_id:
            payload["sessionId"] = session_id

        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict] = loop.create_future()
        self._pending[cmd_id] = future
        try:
            await self._ws.send_text(json.dumps(payload, separators=(",", ":")))
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(cmd_id, None)

    async def _read_loop(self) -> None:
        try:
            while True:
                raw = await self._ws.recv_text()
                if raw is None:
                    break
                msg = json.loads(raw)
                cmd_id = msg.get("id")
                if cmd_id is not None:
                    fut = self._pending.pop(cmd_id, None)
                    if fut is not None and not fut.done():
                        err = msg.get("error")
                        if err is not None:
                            fut.set_exception(
                                _CDPError(int(err.get("code", -1)), str(err.get("message", "Unknown")))
                            )
                        else:
                            fut.set_result(msg.get("result") or {})
                    continue

                method = msg.get("method")
                if method:
                    res = self._on_event(method, msg.get("params") or {}, msg.get("sessionId"))
                    if asyncio.iscoroutine(res):
                        await res
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail_pending(exc)
        finally:
            self._closed = True
            self._fail_pending(ConnectionError("CDP connection closed."))

    def _fail_pending(self, exc: BaseException) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def close(self) -> None:
        self._closed = True
        if self._reader_task is not None:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader_task
            self._reader_task = None
        self._fail_pending(ConnectionError("CDP client closed."))
        await self._ws.close()


@dataclass(slots=True)
class _TabState:
    target_id: str
    root_session_id: str
    child_sessions: set[str]
    request_methods: dict[str, str]
    streams: list[str]
    seen_streams: set[str]
    fallback_streams: list[str]
    seen_fallback: set[str]
    done_event: asyncio.Event
    load_event: asyncio.Event
    settle_task: asyncio.Task[None] | None = None


class StreamDetector:
    """High-performance headless browser sniffer for HLS/DASH stream manifest URLs."""

    def __init__(
        self,
        *,
        concurrency: int = 4,
        timeout: float = 15.0,
        formats: Iterable[str] = DEFAULT_FORMATS,
        first_only: bool = True,
        settle_ms: int = 0,
        autoplay: bool = True,
        block_assets: bool = True,
        headless: bool = True,
        browser_path: str | None = None,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        if timeout <= 0:
            raise ValueError("timeout must be > 0")
        if settle_ms < 0:
            raise ValueError("settle_ms must be >= 0")

        self.concurrency = concurrency
        self.timeout = float(timeout)
        self.formats = normalize_formats(formats)
        self.first_only = first_only
        self.settle_ms = settle_ms
        self.autoplay = autoplay
        self.block_assets = block_assets
        self.headless = headless
        self.browser_path = browser_path

        self._proc: asyncio.subprocess.Process | None = None
        self._user_data_dir: str | None = None
        self._stderr_drain_task: asyncio.Task[None] | None = None
        self._cdp: _CDPClient | None = None
        self._browser_context_id: str | None = None
        self._semaphore = asyncio.Semaphore(self.concurrency)
        self._tabs: dict[str, _TabState] = {}
        self._session_to_root: dict[str, str] = {}
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._started = False

    async def __aenter__(self) -> StreamDetector:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def start(self) -> None:
        """Start the headless browser and establish the CDP connection."""
        if self._started:
            return

        executable = find_browser(self.browser_path)
        self._user_data_dir = tempfile.mkdtemp(prefix="stream_detector_")
        args = [
            executable,
            "--remote-debugging-port=0",
            f"--user-data-dir={self._user_data_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--disable-sync",
            "--disable-extensions",
            "--disable-default-apps",
            "--disable-component-update",
            "--mute-audio",
            "--autoplay-policy=no-user-gesture-required",
            "--disable-gpu",
        ]
        if self.headless:
            args.insert(1, "--headless=new")

        try:
            self._proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            ws_url = await self._read_devtools_ws_url(timeout=10.0)
            self._stderr_drain_task = asyncio.create_task(
                self._drain_stderr(), name="chrome-stderr-drain"
            )

            ws = await _CDPWebSocket.connect(ws_url, timeout=10.0)
            self._cdp = _CDPClient(ws, self._handle_cdp_event)
            self._cdp.start()

            ctx = await self._cdp.send(
                "Target.createBrowserContext",
                {"disposeOnDetach": True},
            )
            self._browser_context_id = ctx["browserContextId"]
            self._started = True
        except BaseException:
            await self.close()
            raise

    async def _read_devtools_ws_url(self, timeout: float) -> str:
        assert self._proc is not None and self._proc.stderr is not None
        stderr_lines: list[str] = []

        async def _scan() -> str:
            assert self._proc is not None and self._proc.stderr is not None
            while True:
                raw = await self._proc.stderr.readline()
                if not raw:
                    tail = " | ".join(stderr_lines[-5:])
                    raise RuntimeError(
                        f"Browser exited before exposing DevTools endpoint ({tail or 'no stderr'})."
                    )
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    stderr_lines.append(line)
                    match = _DEVTOOLS_WS_RE.search(line)
                    if match:
                        return match.group(1)

        return await asyncio.wait_for(_scan(), timeout=timeout)

    async def _drain_stderr(self) -> None:
        if self._proc is None or self._proc.stderr is None:
            return
        try:
            while await self._proc.stderr.read(4096):
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def close(self) -> None:
        """Close the browser context, shutdown browser process, and remove temp files."""
        self._started = False

        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
        self._background_tasks.clear()

        for tab in list(self._tabs.values()):
            if tab.settle_task is not None:
                tab.settle_task.cancel()
        self._tabs.clear()
        self._session_to_root.clear()

        if self._cdp is not None:
            if self._browser_context_id:
                with contextlib.suppress(Exception):
                    await self._cdp.send(
                        "Target.disposeBrowserContext",
                        {"browserContextId": self._browser_context_id},
                        timeout=2.0,
                    )
                self._browser_context_id = None
            with contextlib.suppress(Exception):
                await self._cdp.send("Browser.close", timeout=2.0)
            await self._cdp.close()
            self._cdp = None

        if self._proc is not None:
            if self._proc.returncode is None:
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        self._proc.terminate()
                    try:
                        await asyncio.wait_for(self._proc.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        with contextlib.suppress(ProcessLookupError):
                            self._proc.kill()
                        with contextlib.suppress(Exception):
                            await self._proc.wait()
            self._proc = None

        if self._stderr_drain_task is not None:
            self._stderr_drain_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._stderr_drain_task
            self._stderr_drain_task = None

        if self._user_data_dir:
            self._cleanup_user_data_dir(self._user_data_dir)
            self._user_data_dir = None

    @staticmethod
    def _cleanup_user_data_dir(path: str) -> None:
        import time

        for attempt in range(5):
            try:
                shutil.rmtree(path)
                return
            except FileNotFoundError:
                return
            except PermissionError:
                if attempt < 4:
                    time.sleep(0.05 * (attempt + 1))
        shutil.rmtree(path, ignore_errors=True)

    def _spawn_background(self, coro: Awaitable[None]) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _configure_session(self, session_id: str, include_page: bool = False) -> None:
        assert self._cdp is not None
        await self._cdp.send("Network.enable", session_id=session_id, timeout=5.0)
        if include_page:
            await self._cdp.send("Page.enable", session_id=session_id, timeout=5.0)
        if self.block_assets:
            with contextlib.suppress(_CDPError):
                await self._cdp.send(
                    "Network.setBlockedURLs",
                    {"urls": list(BLOCKED_ASSET_PATTERNS)},
                    session_id=session_id,
                    timeout=5.0,
                )
        await self._cdp.send(
            "Target.setAutoAttach",
            {
                "autoAttach": True,
                "waitForDebuggerOnStart": True,
                "flatten": True,
            },
            session_id=session_id,
            timeout=5.0,
        )

    async def _setup_child_session(
        self,
        child_session_id: str,
        waiting_for_debugger: bool,
        target_type: str,
    ) -> None:
        assert self._cdp is not None
        try:
            if target_type in ("page", "iframe", "webview", "worker", "shared_worker", "service_worker"):
                with contextlib.suppress(_CDPError, TimeoutError, ConnectionError):
                    await self._configure_session(
                        child_session_id,
                        include_page=target_type in ("page", "iframe"),
                    )
        finally:
            if waiting_for_debugger:
                with contextlib.suppress(_CDPError, TimeoutError, ConnectionError):
                    await self._cdp.send(
                        "Runtime.runIfWaitingForDebugger",
                        session_id=child_session_id,
                        timeout=3.0,
                    )

    def _handle_cdp_event(self, method: str, params: dict, session_id: str | None) -> None:
        if method == "Target.attachedToTarget":
            child_session_id = params.get("sessionId")
            waiting = bool(params.get("waitingForDebugger"))
            target_info = params.get("targetInfo") or {}
            target_type = str(target_info.get("type", ""))
            parent_root = self._session_to_root.get(session_id) if session_id else None

            if child_session_id:
                if parent_root and parent_root in self._tabs:
                    self._session_to_root[child_session_id] = parent_root
                    self._tabs[parent_root].child_sessions.add(child_session_id)
                self._spawn_background(
                    self._setup_child_session(child_session_id, waiting, target_type)
                )
            return

        if method == "Target.detachedFromTarget":
            detached_id = params.get("sessionId")
            if detached_id:
                root_id = self._session_to_root.pop(detached_id, None)
                if root_id and root_id in self._tabs:
                    self._tabs[root_id].child_sessions.discard(detached_id)
            return

        if not session_id:
            return
        root_id = self._session_to_root.get(session_id)
        if not root_id:
            return
        tab = self._tabs.get(root_id)
        if tab is None:
            return

        if method == "Page.loadEventFired" and session_id == root_id:
            tab.load_event.set()
            return

        if method == "Network.requestWillBeSent":
            request = params.get("request") or {}
            req_id = params.get("requestId")
            req_method = str(request.get("method", "GET")).upper()
            if req_id:
                tab.request_methods[req_id] = req_method
            req_url = str(request.get("url", ""))
            if req_method != "OPTIONS" and matches_stream_extension(req_url, self.formats):
                if req_url not in tab.seen_fallback:
                    tab.seen_fallback.add(req_url)
                    tab.fallback_streams.append(req_url)
            return

        if method == "Network.responseReceived":
            req_id = params.get("requestId")
            req_method = tab.request_methods.pop(req_id, "GET") if req_id else "GET"
            if req_method == "OPTIONS":
                return

            response = params.get("response") or {}
            status = int(response.get("status", 0))
            if not (200 <= status < 400):
                return

            resp_url = str(response.get("url", ""))
            if not is_http_url(resp_url):
                return

            mime_type = response.get("mimeType")
            headers = response.get("headers")
            if matches_stream_extension(resp_url, self.formats) or matches_stream_mime(
                mime_type,
                headers if isinstance(headers, dict) else None,
                self.formats,
            ):
                if resp_url not in tab.seen_streams:
                    tab.seen_streams.add(resp_url)
                    tab.streams.append(resp_url)
                    self._on_stream_hit(tab, resp_url)

    def _on_stream_hit(self, tab: _TabState, url: str) -> None:
        if not self.first_only:
            return
        if self.settle_ms <= 0 or is_master_manifest(url):
            if tab.settle_task is not None:
                tab.settle_task.cancel()
                tab.settle_task = None
            tab.done_event.set()
            return
        if tab.settle_task is None:
            delay = self.settle_ms / 1000.0

            async def _finish_after_settle() -> None:
                try:
                    await asyncio.sleep(delay)
                    tab.done_event.set()
                except asyncio.CancelledError:
                    pass

            tab.settle_task = asyncio.create_task(_finish_after_settle())

    async def _run_autoplay(self, tab: _TabState, deadline: float) -> None:
        assert self._cdp is not None
        loop = asyncio.get_running_loop()

        async def _wait_for_load_or_delay() -> None:
            try:
                await asyncio.wait_for(tab.load_event.wait(), timeout=2.5)
                await asyncio.sleep(0.35)
            except asyncio.TimeoutError:
                pass

        load_task = asyncio.create_task(_wait_for_load_or_delay())
        done_task = asyncio.create_task(tab.done_event.wait())
        try:
            finished, _ = await asyncio.wait(
                (load_task, done_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if done_task in finished or tab.done_event.is_set():
                return
            if loop.time() >= deadline:
                return
        finally:
            load_task.cancel()
            done_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.gather(load_task, done_task, return_exceptions=True)

        sessions = [tab.root_session_id, *list(tab.child_sessions)]
        for sid in sessions:
            if tab.done_event.is_set() or loop.time() >= deadline:
                break
            with contextlib.suppress(_CDPError, TimeoutError, ConnectionError):
                await self._cdp.send(
                    "Runtime.evaluate",
                    {"expression": AUTOPLAY_JS, "silent": True},
                    session_id=sid,
                    timeout=1.5,
                )

    async def detect(self, url: str) -> DetectionResult:
        """Load a single URL and return detected HLS/DASH stream URLs."""
        if not self._started:
            await self.start()
        assert self._cdp is not None and self._browser_context_id is not None

        if not is_http_url(url):
            return DetectionResult(url=url, streams=[], error="URL must start with http:// or https://")

        async with self._semaphore:
            target_id: str | None = None
            root_session_id: str | None = None
            autoplay_task: asyncio.Task[None] | None = None
            tab: _TabState | None = None
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self.timeout

            try:
                created = await self._cdp.send(
                    "Target.createTarget",
                    {
                        "url": "about:blank",
                        "browserContextId": self._browser_context_id,
                    },
                    timeout=5.0,
                )
                target_id = created["targetId"]

                attached = await self._cdp.send(
                    "Target.attachToTarget",
                    {"targetId": target_id, "flatten": True},
                    timeout=5.0,
                )
                root_session_id = attached["sessionId"]

                tab = _TabState(
                    target_id=target_id,
                    root_session_id=root_session_id,
                    child_sessions=set(),
                    request_methods={},
                    streams=[],
                    seen_streams=set(),
                    fallback_streams=[],
                    seen_fallback=set(),
                    done_event=asyncio.Event(),
                    load_event=asyncio.Event(),
                )
                self._tabs[root_session_id] = tab
                self._session_to_root[root_session_id] = root_session_id

                await self._configure_session(root_session_id, include_page=True)

                nav = await self._cdp.send(
                    "Page.navigate",
                    {"url": url},
                    session_id=root_session_id,
                    timeout=max(1.0, min(self.timeout, 10.0)),
                )
                if nav.get("errorText") and not tab.streams:
                    return DetectionResult(url=url, streams=[], error=str(nav["errorText"]))

                if self.autoplay and not tab.done_event.is_set():
                    autoplay_task = asyncio.create_task(self._run_autoplay(tab, deadline))

                remaining = max(0.05, deadline - loop.time())
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(tab.done_event.wait(), timeout=remaining)

                streams = tab.streams if tab.streams else tab.fallback_streams
                return DetectionResult(url=url, streams=prioritize_streams(streams))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                return DetectionResult(url=url, streams=[], error=str(exc))
            finally:
                if autoplay_task is not None:
                    autoplay_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await autoplay_task
                if tab is not None:
                    if tab.settle_task is not None:
                        tab.settle_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await tab.settle_task
                    for child_id in list(tab.child_sessions):
                        self._session_to_root.pop(child_id, None)
                    tab.child_sessions.clear()
                if root_session_id is not None:
                    self._session_to_root.pop(root_session_id, None)
                    self._tabs.pop(root_session_id, None)
                if target_id is not None and self._cdp is not None:
                    with contextlib.suppress(Exception):
                        await self._cdp.send(
                            "Target.closeTarget",
                            {"targetId": target_id},
                            timeout=2.0,
                        )

    async def iter_detect(self, urls: Iterable[str]) -> AsyncIterator[DetectionResult]:
        """Detect streams for multiple URLs concurrently, yielding results as they finish."""
        if not self._started:
            await self.start()

        tasks = [asyncio.create_task(self.detect(url)) for url in urls]
        if not tasks:
            return
        try:
            for finished in asyncio.as_completed(tasks):
                yield await finished
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def detect_many(self, urls: Iterable[str]) -> list[DetectionResult]:
        """Detect streams for multiple URLs concurrently, preserving input order."""
        url_list = list(urls)
        if not url_list:
            return []
        if not self._started:
            await self.start()
        tasks = [asyncio.create_task(self.detect(url)) for url in url_list]
        return list(await asyncio.gather(*tasks))


async def detect_stream(url: str, **kwargs) -> DetectionResult:
    """Detect stream URL(s) for a single page URL."""
    async with StreamDetector(**kwargs) as detector:
        return await detector.detect(url)


async def detect_streams(urls: Iterable[str], **kwargs) -> list[DetectionResult]:
    """Detect stream URL(s) for multiple page URLs using a shared browser."""
    async with StreamDetector(**kwargs) as detector:
        return await detector.detect_many(urls)


def detect_stream_sync(url: str, **kwargs) -> DetectionResult:
    """Synchronous wrapper around detect_stream."""
    return asyncio.run(detect_stream(url, **kwargs))


def detect_streams_sync(urls: Iterable[str], **kwargs) -> list[DetectionResult]:
    """Synchronous wrapper around detect_streams."""
    return asyncio.run(detect_streams(urls, **kwargs))


def _load_urls_from_args(args: argparse.Namespace) -> list[str]:
    urls: list[str] = []
    if args.urls:
        urls.extend(u.strip() for u in args.urls if u.strip())
    if args.file:
        with open(args.file, "r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    urls.append(stripped)
    if not urls and not args.file and not sys.stdin.isatty():
        for line in sys.stdin:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                urls.append(stripped)
    return urls


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stream_detector.py",
        description="Extract HLS (.m3u8) / DASH (.mpd) manifest URLs from web pages.",
    )
    parser.add_argument("urls", nargs="*", help="One or more page URLs to inspect.")
    parser.add_argument("-f", "--file", help="Path to a text file with one URL per line.")
    parser.add_argument(
        "-c",
        "--concurrency",
        type=int,
        default=4,
        help="Maximum parallel tabs (default: 4).",
    )
    parser.add_argument(
        "-t",
        "--timeout",
        type=float,
        default=15.0,
        help="Per-URL timeout in seconds (default: 15.0).",
    )
    parser.add_argument(
        "--formats",
        default="m3u8,mpd",
        help="Comma-separated formats to detect: m3u8,mpd (default: m3u8,mpd).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Collect all matching manifests until timeout instead of stopping on the first hit.",
    )
    parser.add_argument(
        "--settle-ms",
        type=int,
        default=0,
        help="Optional ms to wait after first non-master hit for a master manifest (default: 0).",
    )
    parser.add_argument(
        "--no-autoplay",
        action="store_true",
        help="Disable automatic play-button clicks / video.play() triggers.",
    )
    parser.add_argument(
        "--no-block-assets",
        action="store_true",
        help="Do not block images and fonts.",
    )
    parser.add_argument(
        "--browser",
        help="Explicit path to Chrome/Edge/Chromium executable.",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Run browser with a visible window instead of headless mode.",
    )
    output_group = parser.add_mutually_exclusive_group()
    output_group.add_argument(
        "--json",
        action="store_true",
        help="Output results as a JSON array.",
    )
    output_group.add_argument(
        "--ndjson",
        action="store_true",
        help="Stream one JSON object per line as each URL finishes.",
    )
    return parser


async def _run_cli(args: argparse.Namespace, urls: list[str]) -> int:
    formats = normalize_formats(args.formats)
    found_any = False

    async with StreamDetector(
        concurrency=args.concurrency,
        timeout=args.timeout,
        formats=formats,
        first_only=not args.all,
        settle_ms=args.settle_ms,
        autoplay=not args.no_autoplay,
        block_assets=not args.no_block_assets,
        headless=not args.headed,
        browser_path=args.browser,
    ) as detector:
        if args.json:
            results = await detector.detect_many(urls)
            payload = [
                {"url": r.url, "streams": r.streams, "error": r.error}
                for r in results
            ]
            found_any = any(bool(r.streams) for r in results)
            sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        elif args.ndjson:
            async for r in detector.iter_detect(urls):
                if r.streams:
                    found_any = True
                obj = {"url": r.url, "streams": r.streams, "error": r.error}
                sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        else:
            async for r in detector.iter_detect(urls):
                if r.streams:
                    found_any = True
                    for stream_url in r.streams:
                        sys.stdout.write(stream_url + "\n")
                    sys.stdout.flush()

    return 0 if found_any else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        urls = _load_urls_from_args(args)
    except OSError as exc:
        sys.stderr.write(f"Error reading input file: {exc}\n")
        return 2

    if not urls:
        parser.print_usage(sys.stderr)
        sys.stderr.write("Error: provide at least one URL, -f/--file, or stdin input.\n")
        return 2

    try:
        return asyncio.run(_run_cli(args, urls))
    except (ValueError, FileNotFoundError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
