# thegeo-qgis-mcp

Server MCP (Model Context Protocol) portabile per QGIS (Windows, Linux e macOS), senza percorsi hardcoded, collegato al plugin QGIS **TheGeo QGIS MCP Bridge** tramite socket TCP locale.

## Architettura

- **Server MCP (`thegeo-qgis-mcp`)**: espone i tool `qgis_ping`, `qgis_project_info` e `qgis_run_pyqgis` tramite `FastMCP` su `stdio`.
- **Plugin QGIS (`qgis_plugin_bridge`)**: avvia un `ThreadingTCPServer` in background (daemon) su `127.0.0.1:9876` (configurabile da menu QGIS o variabili d'ambiente) e smista le richieste sul main thread di Qt tramite `queue.Queue` e `QTimer` per eseguire in sicurezza codice PyQGIS e interrogare `QgsProject.instance()`. Compatibile con QGIS 3.40+ e QGIS 4.

## Variabili d'ambiente

| Variabile | Default | Descrizione |
| --- | --- | --- |
| `QGIS_BRIDGE_HOST` | `127.0.0.1` | Host su cui è in ascolto il bridge TCP di QGIS |
| `QGIS_BRIDGE_PORT` | `9876` | Porta TCP del bridge QGIS |
| `QGIS_BRIDGE_TIMEOUT` | `10.0` | Timeout in secondi delle richieste socket dal server MCP |

> Nel plugin QGIS puoi anche modificare host e porta direttamente da **Plugin → MCP Bridge → Configure Host / Port...** (salvati in `QgsSettings`). Le variabili d'ambiente hanno la priorità se impostate.

## Installazione

Clona il repository in una cartella a tua scelta (`<PATH_TO_REPO>`) e sincronizza l'ambiente Python con `uv`:

```bash
git clone https://github.com/AntonioDiSipio/thegeo-qgis-mcp.git
cd thegeo-qgis-mcp
uv sync
```

## Installazione del plugin in QGIS

Collega (o copia) la cartella `qgis_plugin_bridge` nella directory `python/plugins` del tuo profilo QGIS attivo (sostituendo `QGIS4` con `QGIS3` se usi QGIS 3.40+):

### Windows (`cmd.exe`, junction)

```cmd
mklink /J "%APPDATA%\QGIS\QGIS4\profiles\default\python\plugins\qgis_plugin_bridge" "<PATH_TO_REPO>\qgis_plugin_bridge"
```

### Linux (symlink)

```bash
ln -s "<PATH_TO_REPO>/qgis_plugin_bridge" "$HOME/.local/share/QGIS/QGIS4/profiles/default/python/plugins/qgis_plugin_bridge"
```

### macOS (symlink)

```bash
ln -s "<PATH_TO_REPO>/qgis_plugin_bridge" "$HOME/Library/Application Support/QGIS/QGIS4/profiles/default/python/plugins/qgis_plugin_bridge"
```

Avvia QGIS, apri **Plugin → Gestisci e installa plugin**, attiva **TheGeo QGIS MCP Bridge** e verifica che **Plugin → MCP Bridge → Enable MCP Bridge Server** sia selezionato.

## Configurazione client MCP

Aggiungi il server alla configurazione del tuo client MCP sostituendo `<PATH_TO_REPO>` con il percorso locale del repository:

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

## Tool MCP disponibili

- `qgis_ping()`: verifica la connessione al plugin QGIS e restituisce stato, versione di QGIS e titolo del progetto attivo.
- `qgis_project_info()`: restituisce metadati del progetto attivo (titolo, percorso file, CRS, numero di layer e dettagli di ciascun layer).
- `qgis_run_pyqgis(code: str)`: esegue codice PyQGIS sul main thread di QGIS catturando `stdout`, `stderr`, eventuale valore di ritorno (`result`) e traceback in caso di errore.

## Licenza

Distribuito con licenza [MIT](LICENSE).
