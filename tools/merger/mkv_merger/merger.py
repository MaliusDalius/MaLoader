"""High-level public API for embedding mkv_merger in a Python application."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from .backends import ProgressCallback, create_backend
from .models import (
    BackendChoice,
    MediaInfo,
    MergeConfig,
    MergePlan,
    MergeResult,
    SourceSlot,
)
from .planner import build_merge_plan
from .prober import probe_file
from .tools import resolve_backend


class MkvMerger:
    """Reusable MKV merger that selects the highest-quality tracks across two files."""

    def __init__(self, config: MergeConfig | None = None) -> None:
        self.config = config or MergeConfig()

    def inspect(self, file_path: str | Path) -> MediaInfo:
        """Inspect a single MKV file using the configured/auto-resolved backend."""
        backend_name, tool_paths = resolve_backend(self.config)
        return probe_file(
            file_path,
            SourceSlot.FILE_A,
            backend_name,
            tool_paths,
            infer_language=self.config.infer_language_from_title,
        )

    def plan(self, file_a: str | Path, file_b: str | Path) -> MergePlan:
        """Inspect both files and return the MergePlan without modifying any file."""
        backend_name, tool_paths = resolve_backend(self.config)
        media_a = probe_file(
            file_a,
            SourceSlot.FILE_A,
            backend_name,
            tool_paths,
            infer_language=self.config.infer_language_from_title,
        )
        media_b = probe_file(
            file_b,
            SourceSlot.FILE_B,
            backend_name,
            tool_paths,
            infer_language=self.config.infer_language_from_title,
        )
        return build_merge_plan(media_a, media_b, self.config, backend_name)

    def merge(
        self,
        file_a: str | Path,
        file_b: str | Path,
        output_path: str | Path,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> MergeResult:
        """Plan and execute the lossless merge of two MKV files."""
        out_path = Path(output_path)
        if out_path.exists() and not self.config.overwrite:
            raise FileExistsError(f"Output file already exists: {out_path}")

        backend_name, tool_paths = resolve_backend(self.config)
        media_a = probe_file(
            file_a,
            SourceSlot.FILE_A,
            backend_name,
            tool_paths,
            infer_language=self.config.infer_language_from_title,
        )
        media_b = probe_file(
            file_b,
            SourceSlot.FILE_B,
            backend_name,
            tool_paths,
            infer_language=self.config.infer_language_from_title,
        )
        merge_plan = build_merge_plan(media_a, media_b, self.config, backend_name)
        backend = create_backend(backend_name, tool_paths)
        return backend.execute(
            merge_plan,
            out_path,
            overwrite=self.config.overwrite,
            progress_callback=progress_callback,
        )


def _build_config(
    *,
    config: MergeConfig | None = None,
    audio_languages: Iterable[str] | None = None,
    subtitle_languages: Iterable[str] | None = None,
    backend: BackendChoice | None = None,
    overwrite: bool | None = None,
) -> MergeConfig:
    if config is not None:
        return config
    kwargs: dict[str, object] = {}
    if audio_languages is not None:
        kwargs["audio_languages"] = tuple(audio_languages)
    if subtitle_languages is not None:
        kwargs["subtitle_languages"] = tuple(subtitle_languages)
    if backend is not None:
        kwargs["backend"] = backend
    if overwrite is not None:
        kwargs["overwrite"] = overwrite
    return MergeConfig(**kwargs)  # type: ignore[arg-type]


def inspect_mkv(file_path: str | Path, *, config: MergeConfig | None = None) -> MediaInfo:
    """Convenience function to inspect a single MKV file."""
    return MkvMerger(config).inspect(file_path)


def plan_merge(
    file_a: str | Path,
    file_b: str | Path,
    *,
    config: MergeConfig | None = None,
    audio_languages: Iterable[str] | None = None,
    subtitle_languages: Iterable[str] | None = None,
    backend: BackendChoice | None = None,
) -> MergePlan:
    """Convenience function to preview a merge plan without executing it."""
    cfg = _build_config(
        config=config,
        audio_languages=audio_languages,
        subtitle_languages=subtitle_languages,
        backend=backend,
    )
    return MkvMerger(cfg).plan(file_a, file_b)


def merge_mkv(
    file_a: str | Path,
    file_b: str | Path,
    output_path: str | Path,
    *,
    config: MergeConfig | None = None,
    audio_languages: Iterable[str] | None = None,
    subtitle_languages: Iterable[str] | None = None,
    backend: BackendChoice | None = None,
    overwrite: bool | None = None,
    progress_callback: ProgressCallback | None = None,
) -> MergeResult:
    """Convenience function to merge two MKV files into `output_path`."""
    cfg = _build_config(
        config=config,
        audio_languages=audio_languages,
        subtitle_languages=subtitle_languages,
        backend=backend,
        overwrite=overwrite,
    )
    return MkvMerger(cfg).merge(file_a, file_b, output_path, progress_callback=progress_callback)
