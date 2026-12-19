"""Cross-platform, zero-dependency MKV track merger."""

from .exceptions import (
    MergeError,
    MkvMergerError,
    NoMatchingTracksError,
    ProbeError,
    ToolNotFoundError,
    ValidationError,
)
from .languages import infer_language_from_title, normalize_language
from .merger import MkvMerger, inspect_mkv, merge_mkv, plan_merge
from .models import (
    EnvironmentStatus,
    MediaInfo,
    MergeConfig,
    MergePlan,
    MergeResult,
    PlannedTrack,
    SourceSlot,
    SubtitleKind,
    ToolPaths,
    TrackInfo,
    TrackScore,
    TrackType,
)
from .tools import check_environment

__all__ = [
    "EnvironmentStatus",
    "MediaInfo",
    "MergeConfig",
    "MergeError",
    "MergePlan",
    "MergeResult",
    "MkvMerger",
    "MkvMergerError",
    "NoMatchingTracksError",
    "PlannedTrack",
    "ProbeError",
    "SourceSlot",
    "SubtitleKind",
    "ToolNotFoundError",
    "ToolPaths",
    "TrackInfo",
    "TrackScore",
    "TrackType",
    "ValidationError",
    "check_environment",
    "infer_language_from_title",
    "inspect_mkv",
    "merge_mkv",
    "normalize_language",
    "plan_merge",
]

__version__ = "0.1.0"
