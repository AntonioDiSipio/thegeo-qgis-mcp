# thegeo-qgis-mcp

Server MCP (Model Context Protocol) portabile per QGIS, progettato per funzionare su Windows, Linux e macOS senza percorsi hardcoded, collegato a un plugin QGIS (`TheGeo QGIS MCP Bridge`) che espone un server socket TCP locale.

## Architettura

- **Server MCP (`thegeo-qgis-mcp`)**: espone i tool `qgis_ping`, `qgis_project_info` e `qgis_run_pyqgis` tramite `FastMCP` su `stdio`.
- **Plugin QGIS (`qgis_plugin_bridge`)**: avvia un `ThreadingTCPServer` in background (daemon) su `127.0.0.1:9876` e smista le richieste sul main thread di Qt tramite `queue.Queue` e `QTimer` per eseguire in sicurezza codice PyQGIS e interrogare `QgsProject.instance()`.

## Variabili d'ambiente

| Variabile | Default | Descrizione |
| --- | --- | --- |
| `QGIS_BRIDGE_HOST` | `127.0.0.1` | Host su cui è in ascolto il bridge TCP di QGIS |
| `QGIS_BRIDGE_PORT` | `9876` | Porta TCP del bridge QGIS |
| `QGIS_BRIDGE_TIMEOUT` | `10.0` | Timeout in secondi delle richieste socket dal server MCP |

## Installazione locale (Windows)

1. Copia o clona il repository in `C:\dev-lab\thegeo-qgis-mcp`.
2. Sincronizza l'ambiente Python con `uv`:

```powershell
cd C:\dev-lab\thegeo-qgis-mcp
uv sync
```

## Collegamento del plugin in QGIS 4 (Junction Windows)

Crea una directory junction nella cartella dei plugin del profilo QGIS 4 (esegui in `cmd.exe`):

```cmd
mklink /J "%APPDATA%\QGIS\QGIS4\profiles\default\python\plugins\qgis_plugin_bridge" "C:\dev-lab\thegeo-qgis-mcp\qgis_plugin_bridge"
```

*(Su Linux/macOS puoi usare un symlink `ln -s` verso `~/.local/share/QGIS/QGIS4/profiles/default/python/plugins/qgis_plugin_bridge` o la cartella equivalente del tuo profilo).*

Avvia QGIS, apri **Plugin → Gestisci e installa plugin**, attiva **TheGeo QGIS MCP Bridge** e verifica che la voce di menu **Plugin → MCP Bridge → Avvia/Attiva MCP Bridge** (checkable) sia abilitata.

## Configurazione MCP (Antigravity / client MCP compatibili)

Aggiungi il server alla configurazione MCP:

```json
{
  "mcpServers": {
    "thegeo-qgis": {
      "command": "uv",
      "args": [
        "--directory",
        "C:\\dev-lab\\thegeo-qgis-mcp",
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

