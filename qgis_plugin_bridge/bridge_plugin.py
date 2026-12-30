"""QGIS plugin running a daemon ThreadingTCPServer and dispatching commands to the Qt main thread."""

from __future__ import annotations

import contextlib
import io
import json
import os
import queue
import socketserver
import threading
import traceback
from typing import Any

from qgis.core import Qgis, QgsMessageLog, QgsProject, QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import QInputDialog

try:
    from qgis.PyQt.QtWidgets import QAction
except ImportError:  # PyQt6 (QGIS 4)
    from qgis.PyQt.QtGui import QAction

MENU_NAME = "&MCP Bridge"
LOG_TAG = "TheGeo MCP Bridge"
SETTINGS_HOST_KEY = "thegeo_mcp_bridge/host"
SETTINGS_PORT_KEY = "thegeo_mcp_bridge/port"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9876

_MSG_LEVEL = getattr(Qgis, "MessageLevel", Qgis)
_MSG_INFO = _MSG_LEVEL.Info
_MSG_WARNING = _MSG_LEVEL.Warning
_MSG_CRITICAL = _MSG_LEVEL.Critical


class _BridgeTCPServer(socketserver.ThreadingTCPServer):
    """Threaded TCP server allowing fast socket reuse and daemon worker threads."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        request_handler_class: type[socketserver.BaseRequestHandler],
        task_queue: queue.Queue[tuple[dict[str, Any], threading.Event, dict[str, Any]]],
    ) -> None:
        self.task_queue = task_queue
        super().__init__(server_address, request_handler_class)


class _BridgeRequestHandler(socketserver.StreamRequestHandler):
    """Handle newline-delimited JSON requests from MCP server clients."""

    def handle(self) -> None:
        while True:
            raw_line = self.rfile.readline()
            if not raw_line:
                break

            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            try:
                request = json.loads(line)
                if not isinstance(request, dict):
                    raise ValueError("JSON payload must be an object.")
            except Exception as exc:
                self._write_response({"ok": False, "error": f"Invalid JSON request: {exc}"})
                continue

            done_event = threading.Event()
            holder: dict[str, Any] = {}
            self.server.task_queue.put((request, done_event, holder))  # type: ignore[attr-defined]

            if not done_event.wait(timeout=60.0):
                self._write_response(
                    {"ok": False, "error": "Timed out waiting for QGIS main thread execution."}
                )
                continue

            response = holder.get("response", {"ok": False, "error": "No response produced."})
            self._write_response(response)

    def _write_response(self, payload: dict[str, Any]) -> None:
        encoded = (json.dumps(payload, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        self.wfile.write(encoded)
        self.wfile.flush()


class McpBridgePlugin:
    """QGIS plugin managing the TCP bridge server and main-thread Qt queue."""

    def __init__(self, iface: Any) -> None:
        self.iface = iface
        self.toggle_action: QAction | None = None
        self.config_action: QAction | None = None
        self.task_queue: queue.Queue[tuple[dict[str, Any], threading.Event, dict[str, Any]]] = (
            queue.Queue()
        )
        self.timer: QTimer | None = None
        self.server: _BridgeTCPServer | None = None
        self.server_thread: threading.Thread | None = None

    def initGui(self) -> None:
        """Create checkable menu action, settings action, and start the bridge server."""
        main_window = self.iface.mainWindow()

        self.toggle_action = QAction("Enable MCP Bridge Server", main_window)
        self.toggle_action.setCheckable(True)
        self.toggle_action.toggled.connect(self._on_toggled)
        self.iface.addPluginToMenu(MENU_NAME, self.toggle_action)

        self.config_action = QAction("Configure Host / Port...", main_window)
        self.config_action.triggered.connect(self._configure_endpoint)
        self.iface.addPluginToMenu(MENU_NAME, self.config_action)

        self.timer = QTimer(main_window)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._process_queue)

        self.toggle_action.setChecked(True)

    def unload(self) -> None:
        """Stop the bridge server, timer, and remove plugin menu items."""
        self._stop_server()
        if self.timer is not None:
            self.timer.stop()
            self.timer.deleteLater()
            self.timer = None

        for action in (self.toggle_action, self.config_action):
            if action is not None:
                self.iface.removePluginMenu(MENU_NAME, action)
                action.deleteLater()

        self.toggle_action = None
        self.config_action = None

    def _on_toggled(self, checked: bool) -> None:
        if checked:
            started = self._start_server()
            if not started and self.toggle_action is not None:
                self.toggle_action.blockSignals(True)
                self.toggle_action.setChecked(False)
                self.toggle_action.blockSignals(False)
        else:
            self._stop_server()

    def _configure_endpoint(self) -> None:
        """Prompt the user to configure host and port in QgsSettings."""
        settings = QgsSettings()
        current_host, current_port = self._get_bind_address()
        main_window = self.iface.mainWindow()

        host, ok_host = QInputDialog.getText(
            main_window,
            "MCP Bridge Host",
            "Bind host (overridden by QGIS_BRIDGE_HOST if set):",
            text=current_host,
        )
        if not ok_host:
            return

        port, ok_port = QInputDialog.getInt(
            main_window,
            "MCP Bridge Port",
            "Bind port (overridden by QGIS_BRIDGE_PORT if set):",
            value=current_port,
            min=1024,
            max=65535,
        )
        if not ok_port:
            return

        clean_host = host.strip() or DEFAULT_HOST
        settings.setValue(SETTINGS_HOST_KEY, clean_host)
        settings.setValue(SETTINGS_PORT_KEY, port)

        was_running = self.server is not None
        if was_running:
            self._stop_server()
            started = self._start_server()
            if self.toggle_action is not None:
                self.toggle_action.blockSignals(True)
                self.toggle_action.setChecked(started)
                self.toggle_action.blockSignals(False)

    def _get_bind_address(self) -> tuple[str, int]:
        settings = QgsSettings()
        stored_host = str(settings.value(SETTINGS_HOST_KEY, DEFAULT_HOST)).strip() or DEFAULT_HOST
        try:
            stored_port = int(settings.value(SETTINGS_PORT_KEY, DEFAULT_PORT))
        except (TypeError, ValueError):
            stored_port = DEFAULT_PORT

        host = os.environ.get("QGIS_BRIDGE_HOST", "").strip() or stored_host
        raw_env_port = os.environ.get("QGIS_BRIDGE_PORT", "").strip()
        if raw_env_port:
            try:
                port = int(raw_env_port)
            except ValueError:
                port = stored_port
        else:
            port = stored_port

        return host, port

    def _start_server(self) -> bool:
        if self.server is not None:
            return True

        host, port = self._get_bind_address()
        try:
            self.server = _BridgeTCPServer((host, port), _BridgeRequestHandler, self.task_queue)
        except OSError as exc:
            QgsMessageLog.logMessage(
                f"Failed to start MCP Bridge on {host}:{port}: {exc}",
                LOG_TAG,
                _MSG_CRITICAL,
            )
            self.server = None
            return False

        self.server_thread = threading.Thread(
            target=self.server.serve_forever,
            name="TheGeoQgisMcpBridge",
            daemon=True,
        )
        self.server_thread.start()

        if self.timer is not None and not self.timer.isActive():
            self.timer.start()

        QgsMessageLog.logMessage(
            f"MCP Bridge listening on {host}:{port}",
            LOG_TAG,
            _MSG_INFO,
        )
        return True

    def _stop_server(self) -> None:
        if self.timer is not None and self.timer.isActive():
            self.timer.stop()

        if self.server is not None:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception as exc:
                QgsMessageLog.logMessage(
                    f"Error stopping MCP Bridge: {exc}",
                    LOG_TAG,
                    _MSG_WARNING,
                )
            finally:
                self.server = None
                self.server_thread = None

            QgsMessageLog.logMessage("MCP Bridge stopped.", LOG_TAG, _MSG_INFO)

    def _process_queue(self) -> None:
        """Drain queued socket commands on the QGIS main thread."""
        while True:
            try:
                request, done_event, holder = self.task_queue.get_nowait()
            except queue.Empty:
                break

            try:
                holder["response"] = self._dispatch_command(request)
            except Exception as exc:
                holder["response"] = {
                    "ok": False,
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                }
            finally:
                done_event.set()

    def _dispatch_command(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request.get("command")
        if command == "ping":
            return self._handle_ping()
        if command == "project_info":
            return self._handle_project_info()
        if command == "exec":
            return self._handle_exec(request.get("code", ""))
        return {"ok": False, "error": f"Unknown command: {command!r}"}

    def _handle_ping(self) -> dict[str, Any]:
        project = QgsProject.instance()
        return {
            "ok": True,
            "status": "running",
            "qgis_version": Qgis.QGIS_VERSION,
            "project_title": project.title() or "",
            "project_file": project.fileName() or "",
        }

    def _handle_project_info(self) -> dict[str, Any]:
        project = QgsProject.instance()
        layers_info: list[dict[str, Any]] = []

        for layer in project.mapLayers().values():
            layer_entry: dict[str, Any] = {
                "id": layer.id(),
                "name": layer.name(),
                "type": layer.type().name if hasattr(layer.type(), "name") else str(layer.type()),
                "source": layer.source(),
                "crs": layer.crs().authid() if layer.crs().isValid() else "",
                "is_valid": layer.isValid(),
            }
            if isinstance(layer, QgsVectorLayer):
                layer_entry["feature_count"] = layer.featureCount()
            layers_info.append(layer_entry)

        return {
            "ok": True,
            "title": project.title() or "",
            "file_name": project.fileName() or "",
            "crs": project.crs().authid() if project.crs().isValid() else "",
            "layer_count": len(layers_info),
            "layers": layers_info,
        }

    def _handle_exec(self, code: Any) -> dict[str, Any]:
        if not isinstance(code, str) or not code.strip():
            return {"ok": False, "error": "Field 'code' must be a non-empty string."}

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        exec_globals: dict[str, Any] = {
            "__name__": "__main__",
            "iface": self.iface,
            "project": QgsProject.instance(),
            "QgsProject": QgsProject,
            "Qgis": Qgis,
        }

        try:
            compiled = compile(code, "<mcp_pyqgis>", "exec")
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                exec(compiled, exec_globals)
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "traceback": traceback.format_exc(),
                "stdout": stdout_buf.getvalue(),
                "stderr": stderr_buf.getvalue(),
            }

        response: dict[str, Any] = {
            "ok": True,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
        }
        if "result" in exec_globals:
            response["result"] = exec_globals["result"]
        return response
