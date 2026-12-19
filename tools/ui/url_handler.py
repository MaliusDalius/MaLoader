"""Zentrale Schnittstelle zur Weiterverarbeitung ausgewählter Episoden-URLs in Python."""

from __future__ import annotations

from typing import Any


def handle_single_url(
    url: str,
    item: dict[str, Any],
) -> dict[str, Any]:
    """Verarbeitet genau eine Episode aus der Warteschlange.

    Die Warteschlange ruft diese Funktion streng nacheinander (sequenziell) auf:
    Die nächste Folge wird erst übergeben, wenn dieser Aufruf vollständig beendet ist.

    Beispiel:
        from mein_tool import verarbeite_folge
        verarbeite_folge(url)

    Args:
        url: Episoden-URL der aktuellen Folge.
        item: Metadaten-Dict der Folge (``url``, ``slug``, ``anime``,
            ``seasonKey``, ``seasonLabel``, ``episode``, ``title_de``,
            ``title_en``, ``languages``).

    Returns:
        Dict mit optionalem ``ok`` (bool) und ``message`` (str) für den Statusbalken.
    """
    label = item.get("anime") or item.get("slug") or "Anime"
    season_label = item.get("seasonLabel") or f"Staffel {item.get('seasonKey', '?')}"
    episode = item.get("episode")
    ep_part = f" Folge {episode}" if episode is not None else ""
    print(f"[url_handler] Verarbeite {label} ({season_label}{ep_part}): {url}")

    return {
        "ok": True,
        "message": "Verarbeitet",
    }


def handle_selected_urls(
    urls: list[str],
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Legacy-Sammelübergabe für POST /api/submit.

    Standardmäßig werden die URLs auch hier einzeln nacheinander an
    ``handle_single_url`` weitergereicht.
    """
    items_by_url = {
        str(entry.get("url", "")).strip(): entry
        for entry in items
        if isinstance(entry, dict)
    }
    for url in urls:
        handle_single_url(url, items_by_url.get(url, {"url": url}))

    return {
        "ok": True,
        "count": len(urls),
        "urls": urls,
        "message": f"{len(urls)} Folge(n) an url_handler übergeben.",
    }
