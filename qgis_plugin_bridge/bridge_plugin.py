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

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsLayoutExporter,
    QgsMapLayer,
    QgsMessageLog,
    QgsPalLayerSettings,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor, QIcon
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

            if not done_event.wait(timeout=120.0):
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
        self.toolbar: Any = None
        self.toggle_action: QAction | None = None
        self.config_action: QAction | None = None
        self.task_queue: queue.Queue[tuple[dict[str, Any], threading.Event, dict[str, Any]]] = (
            queue.Queue()
        )
        self.timer: QTimer | None = None
        self.server: _BridgeTCPServer | None = None
        self.server_thread: threading.Thread | None = None

    def initGui(self) -> None:
        """Create dedicated toolbar, Start/Stop server button, settings action, and start server."""
        main_window = self.iface.mainWindow()
        icon_path = os.path.join(os.path.dirname(__file__), "icon.svg")
        icon = QIcon(icon_path)

        self.toolbar = self.iface.addToolBar("TheGeo MCP Bridge")
        self.toolbar.setObjectName("TheGeoMcpBridgeToolbar")

        self.toggle_action = QAction(icon, "Start MCP Bridge Server", main_window)
        self.toggle_action.setCheckable(True)
        self.toggle_action.toggled.connect(self._on_toggled)
        self.iface.addPluginToMenu(MENU_NAME, self.toggle_action)
        self.toolbar.addAction(self.toggle_action)

        self.config_action = QAction("Configure Host / Port...", main_window)
        self.config_action.triggered.connect(self._configure_endpoint)
        self.iface.addPluginToMenu(MENU_NAME, self.config_action)

        self.timer = QTimer(main_window)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._process_queue)

        self._update_action_state(False)
        self.toggle_action.setChecked(True)

    def unload(self) -> None:
        """Stop the bridge server, timer, and remove plugin menu and toolbar items."""
        self._stop_server()
        if self.timer is not None:
            self.timer.stop()
            self.timer.deleteLater()
            self.timer = None

        for action in (self.toggle_action, self.config_action):
            if action is not None:
                self.iface.removePluginMenu(MENU_NAME, action)
                if self.toolbar is not None:
                    self.toolbar.removeAction(action)
                action.deleteLater()

        if self.toolbar is not None:
            self.toolbar.deleteLater()
            self.toolbar = None

        self.toggle_action = None
        self.config_action = None

    def _update_action_state(self, running: bool, host: str = "", port: int = 0) -> None:
        if self.toggle_action is None:
            return
        self.toggle_action.blockSignals(True)
        self.toggle_action.setChecked(running)
        if running:
            self.toggle_action.setText("Stop MCP Bridge Server")
            self.toggle_action.setToolTip(
                f"MCP Bridge ATTIVO su {host}:{port} — Clicca per spegnere il server"
            )
        else:
            self.toggle_action.setText("Start MCP Bridge Server")
            self.toggle_action.setToolTip("MCP Bridge SPENTO — Clicca per avviare il server")
        self.toggle_action.blockSignals(False)

    def _on_toggled(self, checked: bool) -> None:
        if checked:
            started = self._start_server()
            if started:
                host, port = self._get_bind_address()
                self._update_action_state(True, host, port)
                self.iface.messageBar().pushMessage(
                    LOG_TAG,
                    f"Server avviato su {host}:{port}",
                    level=_MSG_INFO,
                    duration=3,
                )
            else:
                self._update_action_state(False)
                self.iface.messageBar().pushMessage(
                    LOG_TAG,
                    "Impossibile avviare il server MCP Bridge (controlla il log messaggi).",
                    level=_MSG_CRITICAL,
                    duration=5,
                )
        else:
            self._stop_server()
            self._update_action_state(False)
            self.iface.messageBar().pushMessage(
                LOG_TAG,
                "Server spento.",
                level=_MSG_INFO,
                duration=3,
            )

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
            eff_host, eff_port = self._get_bind_address()
            self._update_action_state(started, eff_host, eff_port)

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

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _rect_to_dict(rect: QgsRectangle) -> dict[str, float]:
        return {
            "xmin": rect.xMinimum(),
            "ymin": rect.yMinimum(),
            "xmax": rect.xMaximum(),
            "ymax": rect.yMaximum(),
        }

    @staticmethod
    def _find_layer(layer_id_or_name: str) -> QgsMapLayer | None:
        project = QgsProject.instance()
        layer = project.mapLayer(layer_id_or_name)
        if layer is not None:
            return layer
        matches = project.mapLayersByName(layer_id_or_name)
        return matches[0] if matches else None

    @classmethod
    def _serialize_layer(cls, layer: QgsMapLayer) -> dict[str, Any]:
        project = QgsProject.instance()
        tree_node = project.layerTreeRoot().findLayer(layer.id())
        layer_type = layer.type().name if hasattr(layer.type(), "name") else str(layer.type())

        entry: dict[str, Any] = {
            "id": layer.id(),
            "name": layer.name(),
            "type": layer_type,
            "provider": layer.providerType(),
            "source": layer.source(),
            "crs": layer.crs().authid() if layer.crs().isValid() else "",
            "is_valid": layer.isValid(),
            "visible": tree_node.isVisible() if tree_node is not None else True,
            "opacity": layer.opacity(),
            "extent": cls._rect_to_dict(layer.extent()) if not layer.extent().isEmpty() else None,
        }
        if isinstance(layer, QgsVectorLayer):
            entry["feature_count"] = layer.featureCount()
            entry["selected_count"] = layer.selectedFeatureCount()
            entry["geometry_type"] = QgsWkbTypes.displayString(layer.wkbType())
        elif isinstance(layer, QgsRasterLayer):
            entry["width"] = layer.width()
            entry["height"] = layer.height()
            entry["band_count"] = layer.bandCount()
        return entry

    # ------------------------------------------------------------------
    # Command dispatcher
    # ------------------------------------------------------------------

    def _dispatch_command(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request.get("command")
        handlers: dict[str, Any] = {
            "ping": lambda: self._handle_ping(),
            "project_info": lambda: self._handle_project_info(),
            "new_project": lambda: self._handle_new_project(),
            "open_project": lambda: self._handle_open_project(request),
            "save_project": lambda: self._handle_save_project(request),
            "set_project_crs": lambda: self._handle_set_project_crs(request),
            "list_layers": lambda: self._handle_list_layers(request),
            "add_vector_layer": lambda: self._handle_add_vector_layer(request),
            "add_raster_layer": lambda: self._handle_add_raster_layer(request),
            "add_xyz_layer": lambda: self._handle_add_xyz_layer(request),
            "remove_layer": lambda: self._handle_remove_layer(request),
            "set_layer_visibility": lambda: self._handle_set_layer_visibility(request),
            "set_layer_opacity": lambda: self._handle_set_layer_opacity(request),
            "get_layer_schema": lambda: self._handle_get_layer_schema(request),
            "get_features": lambda: self._handle_get_features(request),
            "select_by_expression": lambda: self._handle_select_by_expression(request),
            "clear_selection": lambda: self._handle_clear_selection(request),
            "get_canvas_extent": lambda: self._handle_get_canvas_extent(),
            "set_canvas_extent": lambda: self._handle_set_canvas_extent(request),
            "zoom_to_layer": lambda: self._handle_zoom_to_layer(request),
            "zoom_to_selected": lambda: self._handle_zoom_to_selected(request),
            "refresh_canvas": lambda: self._handle_refresh_canvas(),
            "render_map_image": lambda: self._handle_render_map_image(request),
            "list_processing_algorithms": lambda: self._handle_list_processing_algorithms(request),
            "get_processing_algorithm_help": lambda: self._handle_get_processing_algorithm_help(
                request
            ),
            "run_processing": lambda: self._handle_run_processing(request),
            "set_layer_simple_style": lambda: self._handle_set_layer_simple_style(request),
            "set_layer_labels": lambda: self._handle_set_layer_labels(request),
            "list_layouts": lambda: self._handle_list_layouts(),
            "export_layout_pdf": lambda: self._handle_export_layout_pdf(request),
            "exec": lambda: self._handle_exec(request.get("code", "")),
        }

        handler = handlers.get(str(command))
        if handler is None:
            return {"ok": False, "error": f"Unknown command: {command!r}"}
        return handler()

    # ------------------------------------------------------------------
    # Connection & Project
    # ------------------------------------------------------------------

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
        layers_info = [self._serialize_layer(layer) for layer in project.mapLayers().values()]
        return {
            "ok": True,
            "title": project.title() or "",
            "file_name": project.fileName() or "",
            "crs": project.crs().authid() if project.crs().isValid() else "",
            "layer_count": len(layers_info),
            "layers": layers_info,
        }

    def _handle_new_project(self) -> dict[str, Any]:
        project = QgsProject.instance()
        project.clear()
        self.iface.mapCanvas().refresh()
        return {"ok": True, "message": "New empty project created."}

    def _handle_open_project(self, request: dict[str, Any]) -> dict[str, Any]:
        file_path = str(request.get("file_path", "")).strip()
        if not file_path:
            return {"ok": False, "error": "Parameter 'file_path' is required."}
        if not os.path.exists(file_path):
            return {"ok": False, "error": f"Project file not found: {file_path}"}

        project = QgsProject.instance()
        ok = project.read(file_path)
        if not ok:
            return {"ok": False, "error": f"Failed to open project: {file_path}"}
        self.iface.mapCanvas().refresh()
        return self._handle_project_info()

    def _handle_save_project(self, request: dict[str, Any]) -> dict[str, Any]:
        project = QgsProject.instance()
        file_path = str(request.get("file_path", "")).strip()
        if file_path:
            ok = project.write(file_path)
        else:
            if not project.fileName():
                return {
                    "ok": False,
                    "error": "Current project has no file path. Provide 'file_path' to save.",
                }
            ok = project.write()

        if not ok:
            return {"ok": False, "error": "Failed to save project."}
        return {"ok": True, "file_name": project.fileName()}

    def _handle_set_project_crs(self, request: dict[str, Any]) -> dict[str, Any]:
        crs_authid = str(request.get("crs_authid", "")).strip()
        if not crs_authid:
            return {"ok": False, "error": "Parameter 'crs_authid' is required (e.g. 'EPSG:4326')."}
        crs = QgsCoordinateReferenceSystem(crs_authid)
        if not crs.isValid():
            return {"ok": False, "error": f"Invalid CRS: {crs_authid}"}
        project = QgsProject.instance()
        project.setCrs(crs)
        self.iface.mapCanvas().refresh()
        return {"ok": True, "crs": project.crs().authid()}

    # ------------------------------------------------------------------
    # Layers
    # ------------------------------------------------------------------

    def _handle_list_layers(self, request: dict[str, Any]) -> dict[str, Any]:
        filter_type = str(request.get("layer_type", "")).strip().lower()
        project = QgsProject.instance()
        layers = []
        for layer in project.mapLayers().values():
            serialized = self._serialize_layer(layer)
            if filter_type:
                if filter_type == "vector" and not isinstance(layer, QgsVectorLayer):
                    continue
                if filter_type == "raster" and not isinstance(layer, QgsRasterLayer):
                    continue
            layers.append(serialized)
        return {"ok": True, "count": len(layers), "layers": layers}

    def _handle_add_vector_layer(self, request: dict[str, Any]) -> dict[str, Any]:
        path = str(request.get("path", "")).strip()
        if not path:
            return {"ok": False, "error": "Parameter 'path' is required."}
        name = str(request.get("name", "")).strip() or os.path.splitext(os.path.basename(path))[0]
        provider = str(request.get("provider", "ogr")).strip() or "ogr"

        layer = self.iface.addVectorLayer(path, name, provider)
        if layer is None or not layer.isValid():
            return {"ok": False, "error": f"Failed to load vector layer from '{path}'."}
        return {"ok": True, "layer": self._serialize_layer(layer)}

    def _handle_add_raster_layer(self, request: dict[str, Any]) -> dict[str, Any]:
        path = str(request.get("path", "")).strip()
        if not path:
            return {"ok": False, "error": "Parameter 'path' is required."}
        name = str(request.get("name", "")).strip() or os.path.splitext(os.path.basename(path))[0]
        provider = str(request.get("provider", "gdal")).strip() or "gdal"

        layer = self.iface.addRasterLayer(path, name, provider)
        if layer is None or not layer.isValid():
            return {"ok": False, "error": f"Failed to load raster layer from '{path}'."}
        return {"ok": True, "layer": self._serialize_layer(layer)}

    def _handle_add_xyz_layer(self, request: dict[str, Any]) -> dict[str, Any]:
        url = str(request.get("url", "")).strip()
        if not url:
            return {"ok": False, "error": "Parameter 'url' is required."}
        name = str(request.get("name", "XYZ Layer")).strip() or "XYZ Layer"
        zmin = int(request.get("zmin", 0))
        zmax = int(request.get("zmax", 19))

        uri = f"type=xyz&url={url}&zmin={zmin}&zmax={zmax}"
        layer = QgsRasterLayer(uri, name, "wms")
        if not layer.isValid():
            return {"ok": False, "error": f"Failed to load XYZ layer from '{url}'."}
        QgsProject.instance().addMapLayer(layer)
        return {"ok": True, "layer": self._serialize_layer(layer)}

    def _handle_remove_layer(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        removed_id = layer.id()
        removed_name = layer.name()
        QgsProject.instance().removeMapLayer(removed_id)
        self.iface.mapCanvas().refresh()
        return {"ok": True, "removed_id": removed_id, "removed_name": removed_name}

    def _handle_set_layer_visibility(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        visible = bool(request.get("visible", True))
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
        if node is None:
            return {"ok": False, "error": f"Layer tree node not found for: {layer.name()}"}
        node.setItemVisibilityChecked(visible)
        self.iface.mapCanvas().refresh()
        return {"ok": True, "layer_id": layer.id(), "name": layer.name(), "visible": visible}

    def _handle_set_layer_opacity(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        opacity = float(request.get("opacity", 1.0))
        if not 0.0 <= opacity <= 1.0:
            return {"ok": False, "error": "Parameter 'opacity' must be between 0.0 and 1.0."}
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        layer.setOpacity(opacity)
        layer.triggerRepaint()
        return {"ok": True, "layer_id": layer.id(), "name": layer.name(), "opacity": opacity}

    # ------------------------------------------------------------------
    # Schema, Features & Selection
    # ------------------------------------------------------------------

    def _handle_get_layer_schema(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}

        info = self._serialize_layer(layer)
        if isinstance(layer, QgsVectorLayer):
            fields = [
                {
                    "name": f.name(),
                    "type": f.typeName(),
                    "length": f.length(),
                    "precision": f.precision(),
                }
                for f in layer.fields()
            ]
            info["fields"] = fields
        return {"ok": True, "schema": info}

    def _handle_get_features(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        if not isinstance(layer, QgsVectorLayer):
            return {"ok": False, "error": f"Layer '{layer.name()}' is not a vector layer."}

        limit = max(1, min(int(request.get("limit", 20)), 500))
        offset = max(0, int(request.get("offset", 0)))
        expression = str(request.get("expression", "")).strip()
        include_geometry = bool(request.get("include_geometry", False))

        feat_req = QgsFeatureRequest()
        if expression:
            feat_req.setFilterExpression(expression)
        if not include_geometry:
            feat_req.setFlags(QgsFeatureRequest.Flag.NoGeometry)

        field_names = [f.name() for f in layer.fields()]
        features_out: list[dict[str, Any]] = []
        for idx, feat in enumerate(layer.getFeatures(feat_req)):
            if idx < offset:
                continue
            if len(features_out) >= limit:
                break
            attrs = {name: feat[name] for name in field_names}
            item: dict[str, Any] = {"id": feat.id(), "attributes": attrs}
            if include_geometry and feat.hasGeometry():
                item["geometry_wkt"] = feat.geometry().asWkt(precision=6)
            features_out.append(item)

        return {
            "ok": True,
            "layer": layer.name(),
            "returned": len(features_out),
            "offset": offset,
            "features": features_out,
        }

    def _handle_select_by_expression(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        expression = str(request.get("expression", "")).strip()
        behavior_name = str(request.get("behavior", "set")).strip().lower()

        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        if not isinstance(layer, QgsVectorLayer):
            return {"ok": False, "error": f"Layer '{layer.name()}' is not a vector layer."}
        if not expression:
            return {"ok": False, "error": "Parameter 'expression' is required."}

        sel_enum = getattr(Qgis, "SelectBehavior", QgsVectorLayer)
        behavior_map = {
            "set": sel_enum.SetSelection,
            "add": sel_enum.AddToSelection,
            "remove": sel_enum.RemoveFromSelection,
            "intersect": sel_enum.IntersectSelection,
        }
        behavior = behavior_map.get(behavior_name)
        if behavior is None:
            return {
                "ok": False,
                "error": "Invalid behavior. Use one of: set, add, remove, intersect.",
            }

        layer.selectByExpression(expression, behavior)
        return {
            "ok": True,
            "layer": layer.name(),
            "selected_count": layer.selectedFeatureCount(),
        }

    def _handle_clear_selection(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        if target:
            layer = self._find_layer(target)
            if layer is None:
                return {"ok": False, "error": f"Layer not found: {target}"}
            if not isinstance(layer, QgsVectorLayer):
                return {"ok": False, "error": f"Layer '{layer.name()}' is not a vector layer."}
            layer.removeSelection()
            return {"ok": True, "cleared": [layer.name()]}

        cleared = []
        for layer in QgsProject.instance().mapLayers().values():
            if isinstance(layer, QgsVectorLayer):
                layer.removeSelection()
                cleared.append(layer.name())
        return {"ok": True, "cleared": cleared}

    # ------------------------------------------------------------------
    # Canvas & Map Rendering
    # ------------------------------------------------------------------

    def _handle_get_canvas_extent(self) -> dict[str, Any]:
        canvas = self.iface.mapCanvas()
        project = QgsProject.instance()
        return {
            "ok": True,
            "extent": self._rect_to_dict(canvas.extent()),
            "crs": project.crs().authid() if project.crs().isValid() else "",
            "scale": canvas.scale(),
        }

    def _handle_set_canvas_extent(self, request: dict[str, Any]) -> dict[str, Any]:
        xmin = float(request["xmin"])
        ymin = float(request["ymin"])
        xmax = float(request["xmax"])
        ymax = float(request["ymax"])
        crs_authid = str(request.get("crs_authid", "")).strip()

        rect = QgsRectangle(xmin, ymin, xmax, ymax)
        project = QgsProject.instance()
        if crs_authid:
            src_crs = QgsCoordinateReferenceSystem(crs_authid)
            if not src_crs.isValid():
                return {"ok": False, "error": f"Invalid CRS: {crs_authid}"}
            if project.crs().isValid() and src_crs != project.crs():
                transform = QgsCoordinateTransform(src_crs, project.crs(), project)
                rect = transform.transformBoundingBox(rect)

        canvas = self.iface.mapCanvas()
        canvas.setExtent(rect)
        canvas.refresh()
        return {
            "ok": True,
            "extent": self._rect_to_dict(canvas.extent()),
            "scale": canvas.scale(),
        }

    def _handle_zoom_to_layer(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}

        rect = layer.extent()
        if rect.isEmpty():
            return {"ok": False, "error": f"Layer '{layer.name()}' has an empty extent."}

        project = QgsProject.instance()
        if layer.crs().isValid() and project.crs().isValid() and layer.crs() != project.crs():
            transform = QgsCoordinateTransform(layer.crs(), project.crs(), project)
            rect = transform.transformBoundingBox(rect)

        canvas = self.iface.mapCanvas()
        canvas.setExtent(rect)
        canvas.refresh()
        return {
            "ok": True,
            "layer": layer.name(),
            "extent": self._rect_to_dict(canvas.extent()),
        }

    def _handle_zoom_to_selected(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        if not isinstance(layer, QgsVectorLayer):
            return {"ok": False, "error": f"Layer '{layer.name()}' is not a vector layer."}
        if layer.selectedFeatureCount() == 0:
            return {"ok": False, "error": f"No features selected in '{layer.name()}'."}

        canvas = self.iface.mapCanvas()
        canvas.zoomToSelected(layer)
        canvas.refresh()
        return {
            "ok": True,
            "layer": layer.name(),
            "selected_count": layer.selectedFeatureCount(),
            "extent": self._rect_to_dict(canvas.extent()),
        }

    def _handle_refresh_canvas(self) -> dict[str, Any]:
        self.iface.mapCanvas().refreshAllLayers()
        return {"ok": True, "message": "Map canvas refreshed."}

    def _handle_render_map_image(self, request: dict[str, Any]) -> dict[str, Any]:
        output_path = str(request.get("output_path", "")).strip()
        if not output_path:
            return {"ok": False, "error": "Parameter 'output_path' is required."}

        parent_dir = os.path.dirname(os.path.abspath(output_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        canvas = self.iface.mapCanvas()
        canvas.saveAsImage(output_path)
        return {
            "ok": True,
            "output_path": output_path,
            "exists": os.path.exists(output_path),
        }

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------

    def _handle_list_processing_algorithms(self, request: dict[str, Any]) -> dict[str, Any]:
        search = str(request.get("search", "")).strip().lower()
        provider_filter = str(request.get("provider", "")).strip().lower()
        limit = max(1, min(int(request.get("limit", 50)), 200))

        registry = QgsApplication.processingRegistry()
        algorithms: list[dict[str, str]] = []
        for alg in registry.algorithms():
            pid = alg.provider().id().lower() if alg.provider() else ""
            if provider_filter and pid != provider_filter:
                continue
            alg_id = alg.id()
            display = alg.displayName()
            if search and search not in alg_id.lower() and search not in display.lower():
                continue
            algorithms.append(
                {
                    "id": alg_id,
                    "name": display,
                    "provider": alg.provider().name() if alg.provider() else "",
                    "group": alg.group(),
                }
            )
            if len(algorithms) >= limit:
                break

        return {"ok": True, "count": len(algorithms), "algorithms": algorithms}

    def _handle_get_processing_algorithm_help(self, request: dict[str, Any]) -> dict[str, Any]:
        alg_id = str(request.get("algorithm_id", "")).strip()
        if not alg_id:
            return {"ok": False, "error": "Parameter 'algorithm_id' is required."}

        alg = QgsApplication.processingRegistry().algorithmById(alg_id)
        if alg is None:
            return {"ok": False, "error": f"Processing algorithm not found: {alg_id}"}

        params = [
            {
                "name": p.name(),
                "description": p.description(),
                "type": p.type(),
                "optional": bool(p.flags() & p.Flag.FlagOptional)
                if hasattr(p, "Flag")
                else False,
                "default": p.defaultValue(),
            }
            for p in alg.parameterDefinitions()
        ]
        outputs = [
            {"name": o.name(), "description": o.description(), "type": o.type()}
            for o in alg.outputDefinitions()
        ]
        return {
            "ok": True,
            "id": alg.id(),
            "display_name": alg.displayName(),
            "short_description": alg.shortDescription(),
            "parameters": params,
            "outputs": outputs,
        }

    def _handle_run_processing(self, request: dict[str, Any]) -> dict[str, Any]:
        import processing

        alg_id = str(request.get("algorithm_id", "")).strip()
        parameters = request.get("parameters", {})
        load_output = bool(request.get("load_output", True))

        if not alg_id:
            return {"ok": False, "error": "Parameter 'algorithm_id' is required."}
        if not isinstance(parameters, dict):
            return {"ok": False, "error": "Parameter 'parameters' must be a JSON object."}

        result = processing.run(alg_id, parameters)
        loaded_layers: list[str] = []
        serialized_outputs: dict[str, Any] = {}

        for key, val in result.items():
            if isinstance(val, QgsMapLayer):
                if load_output and QgsProject.instance().mapLayer(val.id()) is None:
                    QgsProject.instance().addMapLayer(val)
                    loaded_layers.append(val.name())
                serialized_outputs[key] = {"layer_id": val.id(), "name": val.name()}
            else:
                serialized_outputs[key] = val
                if load_output and isinstance(val, str) and os.path.exists(val):
                    base = os.path.splitext(os.path.basename(val))[0]
                    vlayer = self.iface.addVectorLayer(val, base, "ogr")
                    if vlayer is not None and vlayer.isValid():
                        loaded_layers.append(vlayer.name())
                    else:
                        rlayer = self.iface.addRasterLayer(val, base, "gdal")
                        if rlayer is not None and rlayer.isValid():
                            loaded_layers.append(rlayer.name())

        return {
            "ok": True,
            "algorithm_id": alg_id,
            "outputs": serialized_outputs,
            "loaded_layers": loaded_layers,
        }

    # ------------------------------------------------------------------
    # Symbology, Labels & Print Layouts
    # ------------------------------------------------------------------

    def _handle_set_layer_simple_style(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        if not isinstance(layer, QgsVectorLayer):
            return {"ok": False, "error": f"Layer '{layer.name()}' is not a vector layer."}

        renderer = layer.renderer()
        if renderer is None or not hasattr(renderer, "symbol"):
            return {"ok": False, "error": "Layer does not use a single-symbol renderer."}

        symbol = renderer.symbol()
        if symbol is None:
            return {"ok": False, "error": "No symbol found on layer renderer."}

        fill_color = str(request.get("fill_color", "")).strip()
        stroke_color = str(request.get("stroke_color", "")).strip()
        stroke_width = request.get("stroke_width")
        size = request.get("size")

        if fill_color:
            symbol.setColor(QColor(fill_color))

        sym_layer = symbol.symbolLayer(0) if symbol.symbolLayerCount() > 0 else None
        if sym_layer is not None:
            if stroke_color and hasattr(sym_layer, "setStrokeColor"):
                sym_layer.setStrokeColor(QColor(stroke_color))
            if stroke_width is not None and hasattr(sym_layer, "setStrokeWidth"):
                sym_layer.setStrokeWidth(float(stroke_width))
            if size is not None and hasattr(sym_layer, "setSize"):
                sym_layer.setSize(float(size))

        layer.triggerRepaint()
        self.iface.layerTreeView().refreshLayerSymbology(layer.id())
        return {"ok": True, "layer": layer.name()}

    def _handle_set_layer_labels(self, request: dict[str, Any]) -> dict[str, Any]:
        target = str(request.get("layer_id_or_name", "")).strip()
        field_name = str(request.get("field_name", "")).strip()
        enabled = bool(request.get("enabled", True))
        font_size = float(request.get("font_size", 10.0))
        color = str(request.get("color", "#000000")).strip() or "#000000"

        layer = self._find_layer(target)
        if layer is None:
            return {"ok": False, "error": f"Layer not found: {target}"}
        if not isinstance(layer, QgsVectorLayer):
            return {"ok": False, "error": f"Layer '{layer.name()}' is not a vector layer."}

        if not enabled:
            layer.setLabelsEnabled(False)
            layer.triggerRepaint()
            return {"ok": True, "layer": layer.name(), "labels_enabled": False}

        if not field_name:
            return {"ok": False, "error": "Parameter 'field_name' is required when enabled=True."}

        pal = QgsPalLayerSettings()
        pal.fieldName = field_name
        fmt = QgsTextFormat()
        fmt.setSize(font_size)
        fmt.setColor(QColor(color))
        pal.setFormat(fmt)

        layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        layer.setLabelsEnabled(True)
        layer.triggerRepaint()
        return {
            "ok": True,
            "layer": layer.name(),
            "labels_enabled": True,
            "field_name": field_name,
        }

    def _handle_list_layouts(self) -> dict[str, Any]:
        manager = QgsProject.instance().layoutManager()
        layouts = [{"name": layout.name()} for layout in manager.layouts()]
        return {"ok": True, "count": len(layouts), "layouts": layouts}

    def _handle_export_layout_pdf(self, request: dict[str, Any]) -> dict[str, Any]:
        layout_name = str(request.get("layout_name", "")).strip()
        output_path = str(request.get("output_path", "")).strip()
        dpi = int(request.get("dpi", 300))

        if not layout_name or not output_path:
            return {"ok": False, "error": "Parameters 'layout_name' and 'output_path' are required."}

        manager = QgsProject.instance().layoutManager()
        layout = manager.layoutByName(layout_name)
        if layout is None:
            return {"ok": False, "error": f"Print layout not found: {layout_name}"}

        parent_dir = os.path.dirname(os.path.abspath(output_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        settings = QgsLayoutExporter.PdfExportSettings()
        settings.dpi = dpi
        exporter = QgsLayoutExporter(layout)
        res = exporter.exportToPdf(output_path, settings)
        if res != QgsLayoutExporter.ExportResult.Success:
            return {"ok": False, "error": f"PDF export failed with code: {res}"}
        return {"ok": True, "layout_name": layout_name, "output_path": output_path}

    # ------------------------------------------------------------------
    # Arbitrary PyQGIS execution
    # ------------------------------------------------------------------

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
