from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from tools.extractor import detect_stream_sync
from tools.ui import run_ui

DOWNLOAD_DIR = Path(__file__).resolve().parents[1] / "downloads"
_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _sanitize_filename(name: str) -> str:
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", name)
    return " ".join(cleaned.split()).rstrip(". ")


def _build_output_template(output_dir: Path, item: dict[str, Any] | None) -> str:
    output_dir.mkdir(parents=True, exist_ok=True)
    if item:
        parts: list[str] = []
        series_name = str(item.get("anime") or item.get("slug") or "").strip()
        if series_name:
            parts.append(series_name)

        season_key = str(item.get("seasonKey") or "").strip()
        episode = item.get("episode")
        ep_num: int | None = None
        if episode is not None and not isinstance(episode, bool):
            try:
                ep_num = int(episode)
            except (TypeError, ValueError):
                ep_num = None

        season_lower = season_key.lower()
        if season_lower in {"0", "filme"} and ep_num is not None:
            tag = f"Film_{ep_num:02d}"
        elif season_key.isdigit() and ep_num is not None:
            tag = f"S{int(season_key):02d}E{ep_num:02d}"
        elif ep_num is not None:
            tag = f"E{ep_num:02d}"
        else:
            tag = season_key

        if tag:
            parts.append(tag)

        ep_title = str(item.get("title_de") or item.get("title_en") or "").strip()
        if ep_title:
            parts.append(ep_title)

        safe_stem = _sanitize_filename(" - ".join(parts)).replace("%", "%%")
        if safe_stem:
            return str(output_dir / f"{safe_stem}.%(ext)s")

    return str(output_dir / "%(title)s [%(id)s].%(ext)s")


def download_episode(
    m3u8_url: str,
    *,
    output_dir: Path | str = DOWNLOAD_DIR,
    item: dict[str, Any] | None = None,
) -> Path:
    if not isinstance(m3u8_url, str) or not m3u8_url.strip():
        raise ValueError("Keine gültige Stream-URL übergeben.")

    cleaned_url = m3u8_url.strip()
    target_dir = Path(output_dir)
    outtmpl = _build_output_template(target_dir, item)

    try:
        import yt_dlp
    except ImportError:
        yt_dlp_bin = shutil.which("yt-dlp")
        if not yt_dlp_bin:
            raise RuntimeError(
                "yt-dlp wurde nicht gefunden. Bitte installieren mit "
                "'pip install yt-dlp' oder 'winget install yt-dlp.yt-dlp'."
            )

        cmd = [
            yt_dlp_bin,
            "--no-playlist",
            "--no-simulate",
            "--concurrent-fragments",
            "4",
            "-o",
            outtmpl,
            "--print",
            "after_move:filepath",
            cleaned_url,
        ]
        completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            raw_err = (completed.stderr or completed.stdout or "").strip()
            lines = [line.strip() for line in raw_err.splitlines() if line.strip()]
            err_detail = lines[-1] if lines else "Unbekannter Fehler"
            raise RuntimeError(
                f"yt-dlp fehlgeschlagen (Exit-Code {completed.returncode}): {err_detail}"
            )

        out_lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
        return Path(out_lines[-1]) if out_lines else target_dir

    ydl_opts: dict[str, Any] = {
        "outtmpl": outtmpl,
        "noplaylist": True,
        "concurrent_fragment_downloads": 4,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(cleaned_url, download=True)
        filepath = ""
        if isinstance(info, dict):
            requested = info.get("requested_downloads")
            if isinstance(requested, list) and requested and isinstance(requested[0], dict):
                filepath = str(requested[0].get("filepath") or "")
            if not filepath:
                filepath = ydl.prepare_filename(info)

    return Path(filepath) if filepath else target_dir


def process_episode(url: str, item: dict[str, Any]) -> dict[str, Any]:
    res = detect_stream_sync(url)
    if not res.stream:
        return {
            "ok": False,
            "error": res.error or "Kein Stream für diese Episode gefunden.",
        }

    downloaded_path = download_episode(res.stream, item=item)
    return {"ok": True, "message": f"Fertig: {downloaded_path.name}"}


if __name__ == "__main__":
    run_ui(
        on_item=process_episode,
        host="127.0.0.1",
        port=5050,
        open_browser=True,
    )
