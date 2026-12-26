# `tools.ui`

Standalone Flask web UI for **MaLoader** (Catalog, Queue, MKV Merger, Settings). It does not import other project modules; all integrations are injected via callbacks.

## Integration

```python
from tools.ui import run_ui  # or create_app


def on_item(url: str, item: dict) -> dict:
    # Runs sequentially; active settings are available in item["settings"].
    item["report_progress"](50, "Downloading...", stage="Download")
    return {"ok": True, "message": "Done"}


def on_merge(job: dict) -> dict:
    # job: output_path, inputs, backend, overwrite, delete_sources, settings
    return {"ok": True, "message": "MKV created"}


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

## API & URL Parameters

- **Catalog:** `GET /api/health`, `/api/browse?category=popular|new|all&offset=&limit=`, `/api/search?q=`, `/api/catalog`, `/api/anime/<slug>`, `/api/anime/<slug>/season/<key>`, `/api/cover?path=`, `POST /api/cache/clear`, `POST /api/submit`
- **Queue:** `GET /api/queue`, `POST /api/queue/{items,remove,reorder,progress,start,stop,retry,clear}`
- **MKV Merger:** `POST /api/merge`
- **Settings:** `GET /api/settings`, `POST /api/settings`, `POST /api/settings/reset`
- **i18n:** `GET /api/i18n?lang=en|de` (also accepts `X-Lang` and `Accept-Language` headers)
- **UI Parameters:** `?embed=1`, `?tab=queue|merger|settings`, `?q=<query>`, `?slug=<slug>`

## Standalone & Tests

```bash
python tools/ui/app.py --open
python -m unittest discover -s tools/ui/tests -v
```
