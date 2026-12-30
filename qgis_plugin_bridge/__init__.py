"""QGIS plugin entry point for TheGeo QGIS MCP Bridge."""

from __future__ import annotations

from typing import Any


def classFactory(iface: Any) -> Any:
    """Instantiate the QGIS MCP Bridge plugin."""
    from .bridge_plugin import McpBridgePlugin

    return McpBridgePlugin(iface)
