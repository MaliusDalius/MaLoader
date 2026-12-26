"""MaLoader source package connecting UI, resolver, stream extractor, downloader, and MKV merger."""

from typing import TYPE_CHECKING, Any

from .config import LANGUAGE_PROFILES, AppConfig, LanguageProfile
from .pipeline import EpisodePipeline

if TYPE_CHECKING:
    from .main import build_ui_status, check_preflight, create_ui_app

__version__ = "0.1.0"

__all__ = [
    "AppConfig",
    "EpisodePipeline",
    "LANGUAGE_PROFILES",
    "LanguageProfile",
    "__version__",
    "build_ui_status",
    "check_preflight",
    "create_ui_app",
]


def __getattr__(name: str) -> Any:
    if name in {"build_ui_status", "check_preflight", "create_ui_app"}:
        from . import main as _main

        return getattr(_main, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
