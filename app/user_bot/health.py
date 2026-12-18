"""Tiny dependency-free HTTP health server for Railway's web process check.

Railway sets ``PORT`` for web services and expects an HTTP listener. The bot
itself uses long polling, so this server only answers ``GET /`` and
``GET /health`` with ``200 OK`` JSON and nothing else.
"""

from __future__ import annotations

import asyncio
import json
import logging

logger = logging.getLogger(__name__)

_BODY = json.dumps({"status": "ok", "service": "trust-otp-user-bot"}).encode("utf-8")


def _response(status: str, body: bytes, content_type: str = "application/json") -> bytes:
    return (
        f"HTTP/1.1 {status}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n"
        "Cache-Control: no-store\r\n"
        "\r\n"
    ).encode("ascii") + body


async def _handle_client(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            raw = b""
        request_line = raw.split(b"\r\n", 1)[0].decode("latin-1", errors="ignore")
        parts = request_line.split()
        method = parts[0].upper() if parts else ""
        path = parts[1].split("?", 1)[0] if len(parts) > 1 else "/"

        if method in ("GET", "HEAD") and path in ("/", "/health"):
            payload = _response("200 OK", _BODY)
        else:
            payload = _response(
                "404 Not Found", b'{"status":"not_found"}'
            )
        writer.write(payload)
        await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass


async def start_health_server(
    port: int, host: str = "0.0.0.0"
) -> asyncio.AbstractServer | None:
    """Start the health listener; returns ``None`` if binding fails."""
    try:
        server = await asyncio.start_server(_handle_client, host=host, port=int(port))
    except OSError:
        logger.exception("Could not start health server on %s:%s", host, port)
        return None
    sockets = ", ".join(str(sock.getsockname()) for sock in (server.sockets or []))
    logger.info("Health server listening on %s", sockets)
    return server
