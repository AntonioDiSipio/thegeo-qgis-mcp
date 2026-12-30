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


def _send_command(command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send a newline-delimited JSON command to the QGIS bridge and return its response."""
    host, port, timeout = _get_bridge_config()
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


@mcp.tool()
def qgis_ping() -> dict[str, Any]:
    """Check connectivity with the running QGIS instance and return version/status info."""
    return _send_command("ping")


@mcp.tool()
def qgis_project_info() -> dict[str, Any]:
    """Return metadata and layer list for the currently active QGIS project."""
    return _send_command("project_info")


@mcp.tool()
def qgis_run_pyqgis(code: str) -> dict[str, Any]:
    """Execute PyQGIS code on the QGIS main thread and return stdout, stderr, and result."""
    if not isinstance(code, str) or not code.strip():
        return {"ok": False, "error": "Parameter 'code' must be a non-empty Python string."}
    return _send_command("exec", {"code": code})


def main() -> None:
    """Run the MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
