"""LAN server discovery broadcaster (UDP broadcast + optional mDNS)."""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Any

from server.app.config import DEFAULT_DISCOVERY_PORT, DEFAULT_MDNS_NAME


logger = logging.getLogger("cbt.discovery")


def build_announcement_packet(
    *,
    server_id: str,
    server_code: str,
    port: int,
    mdns_name: str = DEFAULT_MDNS_NAME,
) -> dict[str, Any]:
    """Build the JSON payload broadcast over UDP for client auto-discovery."""
    return {
        "app": "cbt",
        "server_id": server_id,
        "server_code": server_code,
        "port": int(port),
        "mdns_name": mdns_name,
    }


def _get_local_ipv4() -> str:
    """Best-effort detection of the server's LAN IPv4 address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


class DiscoveryBroadcaster:
    """Periodically broadcasts server presence on the local network."""

    def __init__(
        self,
        *,
        server_id: str,
        server_code: str,
        http_port: int,
        broadcast_port: int = DEFAULT_DISCOVERY_PORT,
        mdns_name: str = DEFAULT_MDNS_NAME,
        interval_seconds: float = 2.0,
    ) -> None:
        self.server_id = server_id
        self.server_code = server_code
        self.http_port = int(http_port)
        self.broadcast_port = int(broadcast_port)
        self.mdns_name = mdns_name
        self.interval_seconds = max(0.5, float(interval_seconds))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._zeroconf: Any = None
        self._service_info: Any = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._start_mdns()
        self._thread = threading.Thread(
            target=self._broadcast_loop,
            name="cbt-discovery-broadcaster",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        self._stop_mdns()

    def _start_mdns(self) -> None:
        """Register an mDNS _cbt._tcp.local. service if zeroconf is installed."""
        try:
            from zeroconf import ServiceInfo, Zeroconf  # type: ignore[import-not-found]
        except ImportError:
            logger.info(
                "mDNS package 'zeroconf' not installed; using UDP broadcast discovery on port %s.",
                self.broadcast_port,
            )
            return

        try:
            ip = _get_local_ipv4()
            server_host = self.mdns_name if self.mdns_name.endswith(".") else f"{self.mdns_name}."
            info = ServiceInfo(
                "_cbt._tcp.local.",
                f"CBT-{self.server_code}._cbt._tcp.local.",
                addresses=[socket.inet_aton(ip)],
                port=self.http_port,
                properties={
                    "app": "cbt",
                    "server_id": self.server_id,
                    "server_code": self.server_code,
                },
                server=server_host,
            )
            zc = Zeroconf()
            zc.register_service(info)
            self._zeroconf = zc
            self._service_info = info
            logger.info("Registered mDNS service %s at %s:%s", server_host, ip, self.http_port)
        except Exception:
            logger.exception("Failed to start mDNS advertisement; UDP broadcast remains active.")

    def _stop_mdns(self) -> None:
        if self._zeroconf is not None:
            try:
                if self._service_info is not None:
                    self._zeroconf.unregister_service(self._service_info)
                self._zeroconf.close()
            except Exception:
                logger.exception("Error stopping mDNS advertisement.")
            finally:
                self._zeroconf = None
                self._service_info = None

    def _broadcast_loop(self) -> None:
        payload = json.dumps(
            build_announcement_packet(
                server_id=self.server_id,
                server_code=self.server_code,
                port=self.http_port,
                mdns_name=self.mdns_name,
            )
        ).encode("utf-8")

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            logger.info(
                "UDP discovery broadcasting on port %s (server_code=%s, http_port=%s)",
                self.broadcast_port,
                self.server_code,
                self.http_port,
            )
            while not self._stop_event.is_set():
                try:
                    sock.sendto(payload, ("255.255.255.255", self.broadcast_port))
                except OSError as exc:
                    logger.debug("UDP broadcast send failed: %s", exc)
                self._stop_event.wait(self.interval_seconds)
        finally:
            sock.close()
