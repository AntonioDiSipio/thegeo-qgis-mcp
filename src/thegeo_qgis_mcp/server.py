"""MCP server bridging stdio clients to the QGIS TCP socket plugin."""

from __future__ import annotations

import json
import os
import socket
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("thegeo-qgis-mcp")


def _get_bridge_config() -> tuple[str, int, float]:
    """Read QGIS bridge connection settings from environment variables."""
    host = os.environ.get("QGIS_BRIDGE_HOST", "127.0.0.1").strip() or "127.0.0.1"

    raw_port = os.environ.get("QGIS_BRIDGE_PORT", "9876").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 9876

    raw_timeout = os.environ.get("QGIS_BRIDGE_TIMEOUT", "10.0").strip()
    try:
        timeout = float(raw_timeout)
    except ValueError:
        timeout = 10.0

    return host, port, timeout


def _send_command(
    command: str,
    params: dict[str, Any] | None = None,
    *,
    min_timeout: float | None = None,
) -> dict[str, Any]:
    """Send a newline-delimited JSON command to the QGIS bridge and return its response."""
    host, port, timeout = _get_bridge_config()
    if min_timeout is not None and "QGIS_BRIDGE_TIMEOUT" not in os.environ:
        timeout = max(timeout, min_timeout)

    payload: dict[str, Any] = {"command": command}
    if params:
        payload.update(params)

    message = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")

    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(message)

            chunks: list[bytes] = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                if b"\n" in chunk:
                    break

        raw_response = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw_response:
            return {
                "ok": False,
                "error": "Empty response received from QGIS bridge.",
                "host": host,
                "port": port,
            }

        first_line = raw_response.splitlines()[0]
        parsed = json.loads(first_line)
        if isinstance(parsed, dict):
            return parsed
        return {"ok": True, "result": parsed}

    except ConnectionRefusedError:
        return {
            "ok": False,
            "error": (
                f"Connection refused at {host}:{port}. "
                "Ensure QGIS is running and the 'TheGeo QGIS MCP Bridge' plugin is enabled."
            ),
        }
    except TimeoutError:
        return {
            "ok": False,
            "error": f"Timed out after {timeout}s waiting for QGIS bridge at {host}:{port}.",
        }
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "error": f"Invalid JSON response from QGIS bridge: {exc}",
        }
    except OSError as exc:
        return {
            "ok": False,
            "error": f"Socket error communicating with QGIS bridge at {host}:{port}: {exc}",
        }


# ----------------------------------------------------------------------
# Connection & Project
# ----------------------------------------------------------------------


@mcp.tool()
def qgis_ping() -> dict[str, Any]:
    """Check connectivity with the running QGIS instance and return version/status info."""
    return _send_command("ping")


@mcp.tool()
def qgis_project_info() -> dict[str, Any]:
    """Return metadata and layer list for the currently active QGIS project."""
    return _send_command("project_info")


@mcp.tool()
def qgis_new_project() -> dict[str, Any]:
    """Clear the current QGIS project and start a new empty project."""
    return _send_command("new_project")


@mcp.tool()
def qgis_open_project(file_path: str) -> dict[str, Any]:
    """Open an existing QGIS project (.qgz or .qgs) from disk."""
    return _send_command("open_project", {"file_path": file_path})


@mcp.tool()
def qgis_save_project(file_path: str = "") -> dict[str, Any]:
    """Save the active QGIS project, optionally to a new file_path (.qgz/.qgs)."""
    return _send_command("save_project", {"file_path": file_path})


@mcp.tool()
def qgis_set_project_crs(crs_authid: str) -> dict[str, Any]:
    """Set the active QGIS project CRS (e.g. 'EPSG:4326', 'EPSG:32632')."""
    return _send_command("set_project_crs", {"crs_authid": crs_authid})


# ----------------------------------------------------------------------
# Layers
# ----------------------------------------------------------------------


@mcp.tool()
def qgis_list_layers(layer_type: str = "") -> dict[str, Any]:
    """List layers in the active project, optionally filtered by 'vector' or 'raster'."""
    return _send_command("list_layers", {"layer_type": layer_type})


@mcp.tool()
def qgis_add_vector_layer(path: str, name: str = "", provider: str = "ogr") -> dict[str, Any]:
    """Load a vector layer (Shapefile, GeoPackage, GeoJSON, etc.) into the project."""
    return _send_command(
        "add_vector_layer",
        {"path": path, "name": name, "provider": provider},
    )


@mcp.tool()
def qgis_add_raster_layer(path: str, name: str = "", provider: str = "gdal") -> dict[str, Any]:
    """Load a raster layer (GeoTIFF, COG, etc.) into the project."""
    return _send_command(
        "add_raster_layer",
        {"path": path, "name": name, "provider": provider},
    )


@mcp.tool()
def qgis_add_xyz_layer(
    url: str,
    name: str = "XYZ Layer",
    zmin: int = 0,
    zmax: int = 19,
) -> dict[str, Any]:
    """Add an XYZ tile basemap layer (e.g. OpenStreetMap tile URL) to the project."""
    return _send_command(
        "add_xyz_layer",
        {"url": url, "name": name, "zmin": zmin, "zmax": zmax},
    )


@mcp.tool()
def qgis_remove_layer(layer_id_or_name: str) -> dict[str, Any]:
    """Remove a layer from the active project by layer ID or name."""
    return _send_command("remove_layer", {"layer_id_or_name": layer_id_or_name})


@mcp.tool()
def qgis_set_layer_visibility(layer_id_or_name: str, visible: bool = True) -> dict[str, Any]:
    """Show or hide a layer in the QGIS layer tree and map canvas."""
    return _send_command(
        "set_layer_visibility",
        {"layer_id_or_name": layer_id_or_name, "visible": visible},
    )


@mcp.tool()
def qgis_set_layer_opacity(layer_id_or_name: str, opacity: float) -> dict[str, Any]:
    """Set layer opacity between 0.0 (transparent) and 1.0 (opaque)."""
    return _send_command(
        "set_layer_opacity",
        {"layer_id_or_name": layer_id_or_name, "opacity": opacity},
    )


# ----------------------------------------------------------------------
# Schema, Features & Selection
# ----------------------------------------------------------------------


@mcp.tool()
def qgis_get_layer_schema(layer_id_or_name: str) -> dict[str, Any]:
    """Return layer metadata, CRS, extent, and field definitions for a vector or raster layer."""
    return _send_command("get_layer_schema", {"layer_id_or_name": layer_id_or_name})


@mcp.tool()
def qgis_get_features(
    layer_id_or_name: str,
    limit: int = 20,
    offset: int = 0,
    expression: str = "",
    include_geometry: bool = False,
) -> dict[str, Any]:
    """Query features and attributes from a vector layer with optional QGIS filter expression."""
    return _send_command(
        "get_features",
        {
            "layer_id_or_name": layer_id_or_name,
            "limit": limit,
            "offset": offset,
            "expression": expression,
            "include_geometry": include_geometry,
        },
    )


@mcp.tool()
def qgis_select_by_expression(
    layer_id_or_name: str,
    expression: str,
    behavior: str = "set",
) -> dict[str, Any]:
    """Select features using a QGIS expression (behavior: 'set', 'add', 'remove', 'intersect')."""
    return _send_command(
        "select_by_expression",
        {
            "layer_id_or_name": layer_id_or_name,
            "expression": expression,
            "behavior": behavior,
        },
    )


@mcp.tool()
def qgis_clear_selection(layer_id_or_name: str = "") -> dict[str, Any]:
    """Clear selected features on a specific layer or across all vector layers."""
    return _send_command("clear_selection", {"layer_id_or_name": layer_id_or_name})


# ----------------------------------------------------------------------
# Canvas & Map Rendering
# ----------------------------------------------------------------------


@mcp.tool()
def qgis_get_canvas_extent() -> dict[str, Any]:
    """Return the current map canvas extent, CRS, and scale."""
    return _send_command("get_canvas_extent")


@mcp.tool()
def qgis_set_canvas_extent(
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    crs_authid: str = "",
) -> dict[str, Any]:
    """Set the map canvas extent, reprojecting automatically if crs_authid differs from project."""
    return _send_command(
        "set_canvas_extent",
        {
            "xmin": xmin,
            "ymin": ymin,
            "xmax": xmax,
            "ymax": ymax,
            "crs_authid": crs_authid,
        },
    )


@mcp.tool()
def qgis_zoom_to_layer(layer_id_or_name: str) -> dict[str, Any]:
    """Zoom and center the map canvas to the extent of the specified layer."""
    return _send_command("zoom_to_layer", {"layer_id_or_name": layer_id_or_name})


@mcp.tool()
def qgis_zoom_to_selected(layer_id_or_name: str) -> dict[str, Any]:
    """Zoom and center the map canvas to the selected features of a vector layer."""
    return _send_command("zoom_to_selected", {"layer_id_or_name": layer_id_or_name})


@mcp.tool()
def qgis_refresh_canvas() -> dict[str, Any]:
    """Refresh all layers on the QGIS map canvas."""
    return _send_command("refresh_canvas")


@mcp.tool()
def qgis_render_map_image(output_path: str) -> dict[str, Any]:
    """Save the current QGIS map canvas view to an image file (PNG/JPG)."""
    return _send_command("render_map_image", {"output_path": output_path}, min_timeout=30.0)


# ----------------------------------------------------------------------
# Processing
# ----------------------------------------------------------------------


@mcp.tool()
def qgis_list_processing_algorithms(
    search: str = "",
    provider: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    """Search available QGIS Processing algorithms by keyword or provider (e.g. 'native', 'gdal')."""
    return _send_command(
        "list_processing_algorithms",
        {"search": search, "provider": provider, "limit": limit},
    )


@mcp.tool()
def qgis_get_processing_algorithm_help(algorithm_id: str) -> dict[str, Any]:
    """Return parameters, defaults, and output definitions for a Processing algorithm ID."""
    return _send_command("get_processing_algorithm_help", {"algorithm_id": algorithm_id})


@mcp.tool()
def qgis_run_processing(
    algorithm_id: str,
    parameters: dict[str, Any],
    load_output: bool = True,
) -> dict[str, Any]:
    """Run a QGIS Processing algorithm (e.g. 'native:buffer') and optionally load outputs."""
    return _send_command(
        "run_processing",
        {
            "algorithm_id": algorithm_id,
            "parameters": parameters,
            "load_output": load_output,
        },
        min_timeout=60.0,
    )


# ----------------------------------------------------------------------
# Symbology, Labels & Print Layouts
# ----------------------------------------------------------------------


@mcp.tool()
def qgis_set_layer_simple_style(
    layer_id_or_name: str,
    fill_color: str = "",
    stroke_color: str = "",
    stroke_width: float | None = None,
    size: float | None = None,
) -> dict[str, Any]:
    """Update fill color, stroke color/width, or marker size on a single-symbol vector layer."""
    payload: dict[str, Any] = {
        "layer_id_or_name": layer_id_or_name,
        "fill_color": fill_color,
        "stroke_color": stroke_color,
    }
    if stroke_width is not None:
        payload["stroke_width"] = stroke_width
    if size is not None:
        payload["size"] = size
    return _send_command("set_layer_simple_style", payload)


@mcp.tool()
def qgis_set_layer_labels(
    layer_id_or_name: str,
    field_name: str = "",
    enabled: bool = True,
    font_size: float = 10.0,
    color: str = "#000000",
) -> dict[str, Any]:
    """Enable or disable simple field labels on a vector layer."""
    return _send_command(
        "set_layer_labels",
        {
            "layer_id_or_name": layer_id_or_name,
            "field_name": field_name,
            "enabled": enabled,
            "font_size": font_size,
            "color": color,
        },
    )


@mcp.tool()
def qgis_list_layouts() -> dict[str, Any]:
    """List print layouts configured in the active QGIS project."""
    return _send_command("list_layouts")


@mcp.tool()
def qgis_export_layout_pdf(
    layout_name: str,
    output_path: str,
    dpi: int = 300,
) -> dict[str, Any]:
    """Export a QGIS print layout to a PDF file."""
    return _send_command(
        "export_layout_pdf",
        {"layout_name": layout_name, "output_path": output_path, "dpi": dpi},
        min_timeout=60.0,
    )


# ----------------------------------------------------------------------
# Arbitrary PyQGIS execution
# ----------------------------------------------------------------------


@mcp.tool()
def qgis_run_pyqgis(code: str) -> dict[str, Any]:
    """Execute PyQGIS code on the QGIS main thread and return stdout, stderr, and result."""
    if not isinstance(code, str) or not code.strip():
        return {"ok": False, "error": "Parameter 'code' must be a non-empty Python string."}
    return _send_command("exec", {"code": code}, min_timeout=30.0)


def main() -> None:
    """Run the MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
