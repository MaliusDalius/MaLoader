"""Bridge between MaLoader orchestration and tools.extractor.StreamDetector."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from i18n import t
from tools.extractor import StreamDetector
from tools.extractor.stream_detector import matches_stream_extension

from .config import AppConfig
from .resolver import HosterCandidate

ExtractProgressCallback = Callable[[int, int, str], None]


@dataclass(frozen=True)
class ExtractedStream:
    """Stream manifest URL extracted for a specific episode language."""

    lang_code: str
    hoster: str
    page_url: str
    stream_url: str
    all_streams: tuple[str, ...]


@dataclass(frozen=True)
class ExtractionSummary:
    """Result of extracting streams across all target languages."""

    streams: list[ExtractedStream]
    errors: list[str]


async def _extract_with_shared_detector(
    pending_languages: list[str],
    by_language: dict[str, list[HosterCandidate]],
    config: AppConfig,
    *,
    total_languages: int,
    completed_start: int,
    lang: str = "en",
    progress_callback: ExtractProgressCallback | None = None,
) -> tuple[list[ExtractedStream], list[str]]:
    streams: list[ExtractedStream] = []
    errors: list[str] = []
    completed = completed_start

    async with StreamDetector(
        concurrency=1,
        timeout=config.extractor_timeout,
        autoplay=True,
        block_assets=True,
        headless=config.extractor_headless,
        browser_path=config.browser_path,
    ) as detector:
        for lang_code in pending_languages:
            candidates = by_language.get(lang_code, [])
            found_for_lang = False
            for candidate in candidates:
                if progress_callback is not None:
                    progress_callback(
                        completed,
                        total_languages,
                        t(
                            "pipeline.msg.checking_hoster",
                            lang=lang,
                            hoster=candidate.hoster,
                        ).replace("{lang}", lang_code),
                    )
                res = await detector.detect(candidate.url)
                if res.stream:
                    streams.append(
                        ExtractedStream(
                            lang_code=lang_code,
                            hoster=candidate.hoster,
                            page_url=candidate.url,
                            stream_url=res.stream,
                            all_streams=tuple(res.streams),
                        )
                    )
                    completed += 1
                    found_for_lang = True
                    if progress_callback is not None:
                        progress_callback(
                            completed,
                            total_languages,
                            t(
                                "pipeline.msg.stream_found",
                                lang=lang,
                                hoster=candidate.hoster,
                            ).replace("{lang}", lang_code),
                        )
                    break
                reason = res.error or t("pipeline.msg.no_stream_for_hoster", lang=lang)
                errors.append(f"{lang_code}/{candidate.hoster}: {reason}")
            if not found_for_lang and not candidates:
                errors.append(
                    t("pipeline.msg.no_hoster_links", lang=lang).replace("{lang}", lang_code)
                )

    return streams, errors


def extract_streams_for_languages(
    target_languages: list[str],
    by_language: dict[str, list[HosterCandidate]],
    config: AppConfig,
    *,
    lang: str = "en",
    progress_callback: ExtractProgressCallback | None = None,
) -> ExtractionSummary:
    """Extract stream manifest URLs for each requested language using one shared browser."""
    if not target_languages:
        return ExtractionSummary(
            streams=[],
            errors=[t("pipeline.msg.no_target_languages", lang=lang)],
        )

    total_languages = len(target_languages)
    completed = 0
    direct_streams: dict[str, ExtractedStream] = {}
    pending_languages: list[str] = []
    errors: list[str] = []

    for lang_code in target_languages:
        candidates = by_language.get(lang_code, [])
        if not candidates:
            errors.append(
                t("pipeline.msg.no_hoster_links", lang=lang).replace("{lang}", lang_code)
            )
            continue

        direct_candidate = next(
            (c for c in candidates if matches_stream_extension(c.url)),
            None,
        )
        if direct_candidate is not None:
            direct_streams[lang_code] = ExtractedStream(
                lang_code=lang_code,
                hoster=direct_candidate.hoster,
                page_url=direct_candidate.url,
                stream_url=direct_candidate.url,
                all_streams=(direct_candidate.url,),
            )
            completed += 1
            if progress_callback is not None:
                progress_callback(
                    completed,
                    total_languages,
                    t(
                        "pipeline.msg.stream_found",
                        lang=lang,
                        hoster=direct_candidate.hoster,
                    ).replace("{lang}", lang_code),
                )
        else:
            pending_languages.append(lang_code)

    sniffed_map: dict[str, ExtractedStream] = {}
    if pending_languages:
        sniffed_list, sniff_errors = asyncio.run(
            _extract_with_shared_detector(
                pending_languages,
                by_language,
                config,
                total_languages=total_languages,
                completed_start=completed,
                lang=lang,
                progress_callback=progress_callback,
            )
        )
        for item in sniffed_list:
            sniffed_map[item.lang_code] = item
        errors.extend(sniff_errors)

    ordered: list[ExtractedStream] = []
    for lang_code in target_languages:
        if lang_code in direct_streams:
            ordered.append(direct_streams[lang_code])
        elif lang_code in sniffed_map:
            ordered.append(sniffed_map[lang_code])

    return ExtractionSummary(streams=ordered, errors=errors)
