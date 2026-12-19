# `tools.ui`

Eigenständige Web-UI für **MaLoader** (Katalog, Warteschlange, MKV-Merger, Einstellungen). Importiert keine anderen Projektmodule; alle Anbindungen laufen über Callbacks.

## Einbindung

```python
from tools.ui import run_ui  # oder create_app


def on_item(url: str, item: dict) -> dict:
    # Läuft sequenziell; aktive Einstellungen liegen in item["settings"].
    item["report_progress"](50, "Lädt...", stage="Download")
    return {"ok": True, "message": "Fertig"}


def on_merge(job: dict) -> dict:
    # job: output_path, inputs, backend, overwrite, delete_sources, settings
    return {"ok": True, "message": "MKV erstellt"}


def on_settings_change(settings: dict) -> dict | None:
    return None


def status_provider(settings: dict) -> dict:
    return {"browser": {"available": True}, "mkvmerge": {"available": False}}


run_ui(
    on_item=on_item,
    on_merge=on_merge,
    initial_settings={"download_dir": "downloads"},
    on_settings_change=on_settings_change,
    status_provider=status_provider,
    open_browser=True,
)
```

Exports: `create_app`, `run_ui`, `AniworldClient`, `QueueManager`, `SettingsManager`, `DEFAULT_SETTINGS`, `DEFAULT_BASE_URL`.

## API & URL-Parameter

- **Katalog:** `GET /api/health`, `/api/browse?category=popular|new|all&offset=&limit=`, `/api/search?q=`, `/api/catalog`, `/api/anime/<slug>`, `/api/anime/<slug>/season/<key>`, `/api/cover?path=`, `POST /api/cache/clear`, `POST /api/submit`
- **Warteschlange:** `GET /api/queue`, `POST /api/queue/{items,remove,reorder,progress,start,stop,retry,clear}`
- **MKV-Merger:** `POST /api/merge`
- **Einstellungen:** `GET /api/settings`, `POST /api/settings`, `POST /api/settings/reset`
- **UI-Parameter:** `?embed=1`, `?tab=queue|merger|settings`, `?q=<Suche>`, `?slug=<slug>`

## Standalone & Tests

```powershell
python tools/ui/app.py --open
python -m unittest discover -s tools/ui/tests -v
```
