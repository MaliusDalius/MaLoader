# AniWorld Übersicht (Lokale Web-UI)

Eine schlanke Weboberfläche zur Anzeige von Animes, Staffeln, Filmen, Episoden sowie verfügbaren Dubs/Subs (`GerDub`, `GerSub`, `EngSub`, `EngDub`) auf **AniWorld.to** inklusive Auswahl-Checkboxen, **Warteschlange** und sequenzieller Übergabe der Episoden-URLs an Python.

## Starten

### Variante 1: Doppelklick
`start.bat` ausführen – startet den lokalen Server auf `http://127.0.0.1:5050` und öffnet automatisch den Browser.

### Variante 2: Terminal
```powershell
python app.py --open
```

Optionale Parameter:
- `--host 127.0.0.1` (Standard: `127.0.0.1`)
- `--port 5050` (Standard: `5050`)
- `--base-url https://aniworld.to` (Standard-Basis-URL festlegen)
- `--open` (Standardbrowser automatisch öffnen)

## Reiter „Warteschlange“ & Python-Integration

1. Im Reiter **Katalog** Folgen einzeln, staffelweise oder für den ganzen Anime über die Checkboxen auswählen – jede Auswahl wird direkt in die Warteschlange übernommen.
2. In den Reiter **Warteschlange** wechseln: Dort siehst du alle ausgewählten Folgen in Reihenfolge, kannst Einträge verschieben (`↑` / `↓`) oder entfernen (`×`) und über **Starten** die Abarbeitung anstoßen.
3. Ein einzelner Worker-Thread übergibt **immer nur genau eine Folge** an deine Python-Funktion und startet die nächste erst, wenn die vorherige fertig ist. Der **Statusbalken** zeigt laufend `verarbeitet / gesamt`, Prozentwert, Fertig/Läuft/Wartend/Fehler und die aktuell bearbeitete Folge an.

### Eigenes Python-Tool einbinden (Variante A – empfohlen)
Bearbeite [url_handler.py](url_handler.py) und importiere dein Tool in `handle_single_url(url, item)`:
```python
from mein_tool import verarbeite_folge

def handle_single_url(url: str, item: dict) -> dict:
    verarbeite_folge(url)
    return {"ok": True, "message": "Fertig"}
```

### Eigenen Callback übergeben (Variante B)
```python
from app import create_app
from mein_tool import verarbeite_folge

app = create_app(on_item=lambda url, item: verarbeite_folge(url))
app.run(host="127.0.0.1", port=5050)
```

*(Der bisherige Endpunkt `POST /api/submit` bleibt aus Kompatibilitätsgründen über `handle_selected_urls` bzw. `on_submit` erhalten.)*

## Basis-URL & Webelement / Embed-Modus

- **Basis-URL ändern:** Über **Einstellungen** oben rechts kann bei Bedarf eine alternative URL hinterlegt werden (gespeichert im Browser unter `localStorage`).
- **Einbetten (`?embed=1`):** Über `http://127.0.0.1:5050/?embed=1` wird die UI kompakt dargestellt. Direktes Öffnen der Warteschlange ist über `?tab=queue` möglich, Vorladen über `?q=<Suchbegriff>` oder `?slug=<anime-slug>`.

## Tests ausführen

```powershell
python -m unittest discover -s tests -v
```
