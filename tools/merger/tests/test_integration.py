"""End-to-end integration tests using real synthetic MKV files."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from mkv_merger import MergeConfig, MkvMerger, SourceSlot, check_environment


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr}")


def _create_synthetic_inputs(workdir: Path, ffmpeg_path: Path) -> tuple[Path, Path]:
    """Generate two synthetic MKV files for cross-file quality merging tests."""
    srt_eng = workdir / "eng.srt"
    srt_eng.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nHello world\n",
        encoding="utf-8",
    )
    srt_deu_forced = workdir / "deu_forced.srt"
    srt_deu_forced.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nHallo Welt\n",
        encoding="utf-8",
    )
    chapters_file = workdir / "chapters.txt"
    chapters_file.write_text(
        ";FFMETADATA1\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Intro\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Main\n",
        encoding="utf-8",
    )

    file_a = workdir / "file_a.mkv"
    # File A: higher-res video (1280x720) + English AC3 5.1 audio + English SRT
    _run(
        [
            str(ffmpeg_path), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
            "-i", str(srt_eng),
            "-map", "0:v:0", "-map", "1:a:0", "-map", "2:s:0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "ac3", "-ac", "6", "-b:a", "384k",
            "-c:s", "srt",
            "-metadata:s:a:0", "language=eng",
            "-metadata:s:s:0", "language=eng",
            "-disposition:a:0", "default",
            str(file_a),
        ]
    )

    file_b = workdir / "file_b.mkv"
    # File B: lower-res video (640x360) + German FLAC audio + German forced SRT + chapters
    _run(
        [
            str(ffmpeg_path), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
            "-i", str(srt_deu_forced),
            "-i", str(chapters_file),
            "-map", "0:v:0", "-map", "1:a:0", "-map", "2:s:0",
            "-map_chapters", "3",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "flac", "-ac", "2",
            "-c:s", "srt",
            "-metadata:s:a:0", "language=deu",
            "-metadata:s:s:0", "language=deu",
            "-disposition:a:0", "default",
            "-disposition:s:0", "forced",
            str(file_b),
        ]
    )
    return file_a, file_b


def _ffprobe_json(ffprobe_path: Path, path: Path) -> dict:
    proc = subprocess.run(
        [
            str(ffprobe_path),
            "-v", "error",
            "-print_format", "json",
            "-show_streams",
            "-show_chapters",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return json.loads(proc.stdout)


class TestIntegration(unittest.TestCase):
    def _verify_merged_output(self, ffprobe_path: Path, output_path: Path) -> None:
        self.assertTrue(output_path.is_file())
        info = _ffprobe_json(ffprobe_path, output_path)
        streams = info["streams"]
        videos = [s for s in streams if s["codec_type"] == "video"]
        audios = [s for s in streams if s["codec_type"] == "audio"]
        subs = [s for s in streams if s["codec_type"] == "subtitle"]

        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0]["width"], 1280)
        self.assertEqual(videos[0]["height"], 720)

        self.assertEqual(len(audios), 2)
        self.assertEqual(audios[0]["tags"]["language"], "deu")
        self.assertEqual(audios[0]["disposition"]["default"], 1)
        self.assertEqual(audios[1]["tags"]["language"], "eng")
        self.assertEqual(audios[1]["disposition"]["default"], 0)

        self.assertEqual(len(subs), 2)
        self.assertEqual(subs[0]["tags"]["language"], "deu")
        self.assertEqual(subs[0]["disposition"]["forced"], 1)
        self.assertEqual(subs[1]["tags"]["language"], "eng")

        self.assertEqual(len(info.get("chapters", [])), 2)

    def test_end_to_end_ffmpeg_backend(self) -> None:
        env = check_environment()
        if not (env.ffmpeg_available and env.ffprobe_available):
            self.skipTest("ffmpeg/ffprobe not installed")
        assert env.paths.ffmpeg is not None and env.paths.ffprobe is not None

        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            file_a, file_b = _create_synthetic_inputs(workdir, env.paths.ffmpeg)
            output_path = workdir / "merged_ffmpeg.mkv"
            progress_events: list[float] = []

            merger = MkvMerger(
                MergeConfig(
                    audio_languages=("de", "en"),
                    backend="ffmpeg",
                    overwrite=True,
                )
            )
            result = merger.merge(
                file_a,
                file_b,
                output_path,
                progress_callback=progress_events.append,
            )

            self.assertEqual(result.backend, "ffmpeg")
            self.assertEqual(result.plan.video_track.track.source_slot, SourceSlot.FILE_A)
            self.assertEqual(result.plan.audio_tracks[0].track.source_slot, SourceSlot.FILE_B)
            self.assertEqual(result.plan.chapters_source, SourceSlot.FILE_B)
            self.assertTrue(progress_events)
            self.assertEqual(progress_events[-1], 100.0)
            self._verify_merged_output(env.paths.ffprobe, output_path)

    def test_end_to_end_mkvmerge_backend(self) -> None:
        env = check_environment()
        if not (env.mkvmerge_available and env.ffmpeg_available and env.ffprobe_available):
            self.skipTest("mkvmerge not installed")
        assert env.paths.ffmpeg is not None and env.paths.ffprobe is not None

        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            file_a, file_b = _create_synthetic_inputs(workdir, env.paths.ffmpeg)
            output_path = workdir / "merged_mkvmerge.mkv"

            merger = MkvMerger(
                MergeConfig(
                    audio_languages=("de", "en"),
                    backend="mkvmerge",
                    overwrite=True,
                )
            )
            result = merger.merge(file_a, file_b, output_path)

            self.assertEqual(result.backend, "mkvmerge")
            self._verify_merged_output(env.paths.ffprobe, output_path)


if __name__ == "__main__":
    unittest.main()
