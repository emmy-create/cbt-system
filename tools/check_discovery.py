"""Manual helper script to verify CBT server UDP discovery broadcasts on the LAN."""

from __future__ import annotations

import argparse
import json
import socket
import sys
import urllib.request


def listen_for_server(port: int, timeout: float) -> tuple[dict, str] | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", port))
        sock.settimeout(timeout)
        while True:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                return None
            try:
                packet = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if packet.get("app") == "cbt" and packet.get("server_id"):
                return packet, addr[0]
    finally:
        sock.close()


def verify_http_info(url: str) -> dict:
    with urllib.request.urlopen(f"{url}/api/client/info", timeout=3) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Listen for CBT server LAN discovery broadcasts.")
    parser.add_argument("--port", type=int, default=45454, help="UDP broadcast port (default: 45454)")
    parser.add_argument("--timeout", type=float, default=8.0, help="Seconds to wait (default: 8)")
    args = parser.parse_args()

    print(f"Listening for CBT server UDP broadcasts on port {args.port} (timeout {args.timeout}s)...")
    result = listen_for_server(args.port, args.timeout)
    if result is None:
        print("No CBT server broadcast received.")
        return 1

    packet, sender_ip = result
    http_port = int(packet.get("port", 8000))
    url = f"http://{sender_ip}:{http_port}"
    print(f"Found server broadcast from {sender_ip}: {json.dumps(packet)}")

    try:
        info = verify_http_info(url)
        print(f"Verified /api/client/info at {url}: {json.dumps(info)}")
        return 0
    except Exception as exc:
        print(f"Warning: could not reach {url}/api/client/info ({exc})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
