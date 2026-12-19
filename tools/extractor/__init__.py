"""HLS/DASH stream URL detector package."""

from .stream_detector import (
    DetectionResult,
    StreamDetector,
    detect_stream,
    detect_stream_sync,
    detect_streams,
    detect_streams_sync,
    find_browser,
)

__all__ = [
    "DetectionResult",
    "StreamDetector",
    "detect_stream",
    "detect_stream_sync",
    "detect_streams",
    "detect_streams_sync",
    "find_browser",
]
