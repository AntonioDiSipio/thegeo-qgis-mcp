<img src="qgis_plugin_bridge/icon.svg" alt="TheGeo QGIS MCP Bridge" width="84" align="right" />

# TheGeo QGIS MCP

[![License: CC BY 4.0](https://img.shields.io/badge/License-CC%20BY%204.0-lightgrey.svg)](https://creativecommons.org/licenses/by/4.0/)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![QGIS 3.40+ / 4](https://img.shields.io/badge/QGIS-3.40%2B%20%7C%204-589632?logo=qgis&logoColor=white)](qgis_plugin_bridge/metadata.txt)
[![MCP](https://img.shields.io/badge/Protocol-MCP-black)](https://modelcontextprotocol.io)

Server **Model Context Protocol (MCP)** portabile per **QGIS** (Windows, Linux e macOS), senza percorsi hardcoded, collegato al plugin **TheGeo QGIS MCP Bridge** tramite socket TCP locale.

Permette a qualsiasi client MCP compatibile di ispezionare il progetto QGIS attivo ed eseguire codice **PyQGIS** in sicurezza sul main thread di Qt.

---

## Caratteristiche principali

- **Zero percorsi hardcoded**: configurazione portabile tra Windows, Linux e macOS.
- **Thread-safe**: il plugin esegue il server TCP (`ThreadingTCPServer`) in background e smista i comandi sul main thread di QGIS tramite `queue.Queue` e `QTimer`.
- **Compatibile con QGIS 3.40+ e QGIS 4**: gestisce automaticamente PyQt5/PyQt6 e `Qgis.MessageLevel`.
- **Configurabile da GUI o ambiente**: host e porta modificabili sia dal menu di QGIS (**Configure Host / Port...**) sia tramite variabili d'ambiente.

---

## Architettura

```mermaid
flowchart LR
    A["Client MCP"] <-- "stdio" --> B["thegeo-qgis-mcp"]
    B <-- "JSON over TCP (127.0.0.1:9876)" --> C["Bridge TCP Thread"]
    C -- "queue.Queue" --> D["QTimer / Main Thread QGIS"]
    D -- "PyQGIS & QgsProject" --> C
```

---

## Installazione rapida

### Prerequisiti

- **Python 3.10+** e **[uv](https://docs.astral.sh/uv/)** installati e disponibili nel `PATH`
- **Git** installato e disponibile nel `PATH`
- **QGIS 3.40+** o **QGIS 4**

<details>
<summary>Verifica e installazione di <code>uv</code> (Windows / Linux / macOS)</summary>

#### 1. Verifica se `uv` è già installato

- **Windows (`cmd.exe`)**:
  ```cmd
  uv --version
  where uv
  ```
  Se non viene trovato nel `PATH`, controlla se `uv.exe` è già presente nelle cartelle standard:
  ```cmd
  dir "%USERPROFILE%\.local\bin\uv.exe" "%USERPROFILE%\.cargo\bin\uv.exe" 2>nul
  ```
  Se esiste già in una di queste cartelle, aggiungi quella cartella al `PATH` di Windows e riapri il terminale.

- **Linux / macOS**:
  ```bash
  uv --version
  which uv
  ```

#### 2. Se non è installato, installa `uv`

- **Windows** (da **PowerShell** oppure tramite `winget` anche da `cmd.exe`):
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
  Oppure:
  ```cmd
  winget install --id=astral-sh.uv -e
  ```

- **Linux / macOS**:
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

> Dopo l'installazione, **chiudi e riapri** il terminale per ricaricare il `PATH` e verifica con `uv --version`.

</details>

### 1. Clona il repository e installa le dipendenze

Apri un terminale (**Prompt dei comandi `cmd.exe`** o **PowerShell** su Windows, **Terminale** su Linux/macOS), spostati nella cartella in cui vuoi salvare il progetto (es. `C:\dev-lab` su Windows o `~/dev` su Linux/macOS) ed esegui:

```bash
git clone https://github.com/AntonioDiSipio/thegeo-qgis-mcp.git
cd thegeo-qgis-mcp
uv sync
```

> - `uv sync` crea e gestisce automaticamente il virtual environment `.venv` nella cartella del progetto: **non serve** eseguire `python -m venv` manualmente.
> - Il percorso completo della cartella appena creata (es. `C:\dev-lab\thegeo-qgis-mcp`) è quello da sostituire a `<PATH_TO_REPO>` nei passaggi successivi.

### 2. Collega il plugin in QGIS

Collega (o copia) la cartella `qgis_plugin_bridge` nella directory `python/plugins` del tuo profilo QGIS attivo *(sostituisci `QGIS4` con `QGIS3` se usi QGIS 3.40+)*:

<details>
<summary><strong>Windows</strong> (eseguire nel <strong>Prompt dei comandi <code>cmd.exe</code></strong>)</summary>

`mklink` è un comando interno di `cmd.exe` (non va lanciato direttamente in PowerShell):

```cmd
mklink /J "%APPDATA%\QGIS\QGIS4\profiles\default\python\plugins\qgis_plugin_bridge" "<PATH_TO_REPO>\qgis_plugin_bridge"
```

Se preferisci **PowerShell**, usa:

```powershell
New-Item -ItemType Junction -Path "$env:APPDATA\QGIS\QGIS4\profiles\default\python\plugins\qgis_plugin_bridge" -Target "<PATH_TO_REPO>\qgis_plugin_bridge"
```

</details>

<details>
<summary><strong>Linux</strong> (symlink)</summary>

```bash
ln -s "<PATH_TO_REPO>/qgis_plugin_bridge" "$HOME/.local/share/QGIS/QGIS4/profiles/default/python/plugins/qgis_plugin_bridge"
```

</details>

<details>
<summary><strong>macOS</strong> (symlink)</summary>

```bash
ln -s "<PATH_TO_REPO>/qgis_plugin_bridge" "$HOME/Library/Application Support/QGIS/QGIS4/profiles/default/python/plugins/qgis_plugin_bridge"
```

</details>

### 3. Attiva il plugin in QGIS

1. Avvia QGIS e apri **Plugin → Gestisci e installa plugin**.
2. Abilita **TheGeo QGIS MCP Bridge**.
3. Verifica che **Plugin → MCP Bridge → Enable MCP Bridge Server** sia selezionato.

---

## Configurazione client MCP

Aggiungi il server alla configurazione del tuo client MCP sostituendo `<PATH_TO_REPO>` con il **percorso della cartella principale del repository** (quella che contiene `pyproject.toml` e `.venv`, **non** `qgis_plugin_bridge`):

```json
{
  "mcpServers": {
    "thegeo-qgis": {
      "command": "uv",
      "args": [
        "--directory",
        "<PATH_TO_REPO>",
        "run",
        "thegeo-qgis-mcp"
      ],
      "env": {
        "QGIS_BRIDGE_HOST": "127.0.0.1",
        "QGIS_BRIDGE_PORT": "9876",
        "QGIS_BRIDGE_TIMEOUT": "10.0"
      }
    }
  }
}
```

> **Attenzione su Windows (JSON):** in un file JSON ogni backslash (`\`) va raddoppiato (`\\`), ad esempio:
> `"C:\\dev-lab\\mcp-servers\\thegeo-qgis-mcp"` (in alternativa puoi usare `/` come `"C:/dev-lab/mcp-servers/thegeo-qgis-mcp"`). Non mettere doppie virgolette `""...""`.

---

## Configurazione e variabili d'ambiente

| Variabile | Default | Descrizione |
| --- | --- | --- |
| `QGIS_BRIDGE_HOST` | `127.0.0.1` | Host su cui è in ascolto il bridge TCP di QGIS |
| `QGIS_BRIDGE_PORT` | `9876` | Porta TCP del bridge QGIS |
| `QGIS_BRIDGE_TIMEOUT` | `10.0` | Timeout in secondi delle richieste socket dal server MCP |

> **Suggerimento:** puoi modificare host e porta anche dall'interfaccia di QGIS tramite **Plugin → MCP Bridge → Configure Host / Port...** (impostazioni salvate in `QgsSettings`). Le variabili d'ambiente hanno comunque la priorità se impostate.

---

## Tool MCP disponibili (31)

### Connessione e Progetto
| Tool | Descrizione |
| --- | --- |
| `qgis_ping` | Verifica la connessione al plugin e restituisce stato, versione di QGIS e progetto attivo |
| `qgis_project_info` | Restituisce metadati del progetto attivo (titolo, file, CRS, numero e dettagli dei layer) |
| `qgis_new_project` | Crea un nuovo progetto vuoto |
| `qgis_open_project` | Apre un progetto `.qgz` / `.qgs` esistente |
| `qgis_save_project` | Salva il progetto corrente (o con nuovo percorso `file_path`) |
| `qgis_set_project_crs` | Imposta il CRS del progetto (es. `EPSG:4326`, `EPSG:32632`) |

### Gestione Layer
| Tool | Descrizione |
| --- | --- |
| `qgis_list_layers` | Elenca i layer del progetto (opzionalmente filtrati per `vector` o `raster`) |
| `qgis_add_vector_layer` | Carica un layer vettoriale (Shapefile, GeoPackage, GeoJSON, ecc.) |
| `qgis_add_raster_layer` | Carica un layer raster (GeoTIFF, COG, ecc.) |
| `qgis_add_xyz_layer` | Aggiunge una mappa di sfondo XYZ tile (es. OpenStreetMap) |
| `qgis_remove_layer` | Rimuove un layer per ID o nome |
| `qgis_set_layer_visibility` | Mostra o nasconde un layer nella legenda e sulla mappa |
| `qgis_set_layer_opacity` | Imposta l'opacità di un layer (`0.0` - `1.0`) |

### Dati, Attributi e Selezione
| Tool | Descrizione |
| --- | --- |
| `qgis_get_layer_schema` | Restituisce campi, tipi, CRS, estensione e metadati di un layer |
| `qgis_get_features` | Legge attributi (e opzionalmente geometria WKT) con filtro espressione e paginazione |
| `qgis_select_by_expression` | Seleziona feature tramite espressione QGIS (`set`, `add`, `remove`, `intersect`) |
| `qgis_clear_selection` | Pulisce la selezione su un layer o su tutti i layer vettoriali |

### Mappa, Navigazione ed Esportazione
| Tool | Descrizione |
| --- | --- |
| `qgis_get_canvas_extent` | Restituisce estensione corrente della mappa, CRS e scala |
| `qgis_set_canvas_extent` | Imposta l'estensione del canvas (con riproiezione automatica se `crs_authid` è diverso) |
| `qgis_zoom_to_layer` | Adatta la vista mappa all'estensione di un layer |
| `qgis_zoom_to_selected` | Centra la mappa sulle feature selezionate |
| `qgis_refresh_canvas` | Forza il refresh dei layer sul canvas |
| `qgis_render_map_image` | Salva la vista mappa corrente su file immagine (PNG/JPG) |

### Processing
| Tool | Descrizione |
| --- | --- |
| `qgis_list_processing_algorithms` | Cerca algoritmi Processing disponibili per parola chiave o provider |
| `qgis_get_processing_algorithm_help` | Mostra parametri, default e output di un algoritmo Processing |
| `qgis_run_processing` | Esegue un algoritmo Processing (es. `native:buffer`) e carica opzionalmente gli output |

### Stile, Etichette e Layout
| Tool | Descrizione |
| --- | --- |
| `qgis_set_layer_simple_style` | Imposta colore riempimento, bordo, spessore o dimensione su un layer a simbolo singolo |
| `qgis_set_layer_labels` | Attiva o disattiva etichette semplici su un campo specifico |
| `qgis_list_layouts` | Elenca i layout di stampa del progetto |
| `qgis_export_layout_pdf` | Esporta un layout di stampa in PDF |

### PyQGIS libero
| Tool | Descrizione |
| --- | --- |
| `qgis_run_pyqgis` | Esegue codice PyQGIS arbitrario sul main thread di QGIS catturando `stdout`, `stderr` e `result` |

<details>
<summary>Esempio di utilizzo con <code>qgis_run_pyqgis</code></summary>

```python
layers = [layer.name() for layer in project.mapLayers().values()]
result = {"count": len(layers), "layers": layers}
```

</details>

---

## Licenza

Distribuito con licenza **Creative Commons Attribution 4.0 International ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/))** — vedi il file [LICENSE](LICENSE).

**Obbligo di citazione:** in caso di utilizzo, redistribuzione o modifica del progetto, è obbligatorio citare l'autore (**Antonio Di Sipio**) e inserire un link al repository originale (`https://github.com/AntonioDiSipio/thegeo-qgis-mcp`), indicando eventuali modifiche apportate.

