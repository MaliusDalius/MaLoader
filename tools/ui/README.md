# AniWorld Übersicht (`tools.ui`)

Ein eigenständiges, importierbares UI-Modul zur Anzeige von Animes, Staffeln, Filmen, Episoden sowie verfügbaren Dubs/Subs (`GerDub`, `GerSub`, `EngSub`, `EngDub`) auf **AniWorld.to** inklusive Auswahl-Checkboxen, **Warteschlange** und Statusbalken.

Dieses Modul **importiert keine anderen Projekt-Tools**. Stattdessen wird es von außen – z. B. in `src/main.py` – importiert und erhält dort den Callback (`on_item`), an den jede ausgewählte Episoden-URL streng nacheinander übergeben wird.

## Projektstruktur

```text
MaLoader/
├── src/
│   └── main.py          # Importiert tools.ui + deine anderen Tools und verbindet alles
└── tools/
    └── ui/
        ├── __init__.py  # Öffentliche Exports: create_app, run_ui, AniworldClient, QueueManager, DEFAULT_BASE_URL
        ├── app.py       # Flask-App-Factory & Server-Starter (ohne externe Tool-Imports)
        ├── aniworld_client.py
        ├── queue_manager.py
        ├── static/
        └── tests/
```

## Einbindung in `src/main.py`

### Variante A – Direkt starten mit `run_ui(...)` (empfohlen)

```python
# MaLoader/src/main.py
from tools.ui import run_ui
from tools.downloader import download_episode  # Beispiel für dein eigenes Tool


def process_episode(url: str, item: dict) -> dict:
    # Wird von der Warteschlange streng nacheinander aufgerufen:
    # Die nächste Folge startet erst, wenn diese Funktion zurückkehrt.
    download_episode(url)
    return {"ok": True, "message": "Fertig"}


if __name__ == "__main__":
    run_ui(
        on_item=process_episode,
        host="127.0.0.1",
        port=5050,
        open_browser=True,
    )
```

Starten aus dem Projektroot `C:\Users\bckin\Documents\antigravity\MaLoader`:

```powershell
python -m src.main
```

*(Wenn du `python src/main.py` direkt aufrufen möchtest, füge oben ggf. `sys.path.insert(0, str(Path(__file__).resolve().parents[1]))` hinzu.)*

Optional kannst du `blocking=False` an `run_ui(...)` übergeben; dann läuft der Webserver in einem Daemon-Thread und `run_ui` gibt den `threading.Thread` zurück.

### Variante B – Flask-App mit `create_app(...)` (z. B. für `waitress`)

```python
# MaLoader/src/main.py
from waitress import serve
from tools.ui import create_app


def process_episode(url: str, item: dict) -> dict:
    ...
    return {"ok": True, "message": "Verarbeitet"}


app = create_app(on_item=process_episode)
serve(app, host="127.0.0.1", port=5050)
```

## Vertrag für `on_item(url, item)`

- **`url`** (`str`): Vollständige Episoden-URL (z. B. `https://aniworld.to/anime/attack-on-titan/staffel-1/episode-1`).
- **`item`** (`dict`): Zusatzinfos zur Folge:
  - `url`, `slug`, `anime`, `seasonKey`, `seasonLabel`, `episode`, `title_de`, `title_en`, `languages`
- **Rückgabewert:**
  - `None` oder `str` → Eintrag gilt als **Fertig** (ein `str` wird als Statusmeldung angezeigt).
  - `dict` mit `{"ok": True, "message": "..."}` → **Fertig**.
  - `dict` mit `{"ok": False, "error": "..."}` → **Fehler** (Statusbalken zählt ihn als Fehler; danach geht die Warteschlange zur nächsten Folge über).
- **Exceptions:** Werden abgefangen, als **Fehler** am jeweiligen Eintrag angezeigt und können in der UI über *„Fehler wiederholen“* erneut gestartet werden.

*(Für die optionale Sammelübergabe per `POST /api/submit` akzeptieren `create_app` und `run_ui` zusätzlich `on_submit(urls, items)`.)*

## Öffentliche Exports von `tools.ui`

- `create_app(*, on_item=None, on_submit=None, client=None, queue_manager=None, base_url=DEFAULT_BASE_URL) -> Flask`
- `run_ui(*, on_item=None, on_submit=None, host="127.0.0.1", port=5050, base_url=DEFAULT_BASE_URL, open_browser=False, blocking=True) -> Flask | threading.Thread`
- `AniworldClient`
- `QueueManager`
- `DEFAULT_BASE_URL`

## Standalone-Start (Dry-Run ohne Callback)

Zum reinen Testen der Oberfläche ohne eingebundenes Tool:

```powershell
python tools/ui/app.py --open
```

oder per Doppelklick auf `start.bat`. Ohne `on_item`-Callback werden übergebene URLs nur im Terminal geloggt (`Dry-Run`).

## Basis-URL & Webelement / Embed-Modus

- **Basis-URL ändern:** Über **Einstellungen** oben rechts (gespeichert im Browser unter `localStorage`).
- **Einbetten (`?embed=1`):** `http://127.0.0.1:5050/?embed=1` für kompakte Darstellung; `?tab=queue` öffnet direkt die Warteschlange; `?q=<Suchbegriff>` oder `?slug=<anime-slug>` lädt direkt einen Treffer/Anime vor.

## Tests ausführen

Aus dem Projektroot `C:\Users\bckin\Documents\antigravity\MaLoader`:

```powershell
python -m unittest discover -s tools/ui/tests -v
```
