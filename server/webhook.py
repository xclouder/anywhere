import asyncio
import hmac
import http.client
import ipaddress
import logging
import socket
import ssl
import time
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)


def parse_url(url, allow_local):
    u = urlsplit(url)
    if (
        not url.isascii()
        or any(ord(c) <= 32 or ord(c) == 127 for c in url)
        or "\\" in url
        or u.fragment
        or u.username is not None
        or not u.hostname
        or u.scheme not in (("https", "http") if allow_local else ("https",))
        or u.port == 0
    ):
        raise ValueError("Invalid webhook URL")
    return u


def post(row, allow_local):
    u = parse_url(row["url"], allow_local)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = cls(u.hostname, u.port, timeout=5)
    # Connect to the address we checked while keeping the original hostname for Host and TLS.
    addresses = socket.getaddrinfo(u.hostname, conn.port, type=socket.SOCK_STREAM)
    ip = ipaddress.ip_address(addresses[0][4][0])
    if not allow_local and (not ip.is_global or ip.is_multicast):
        raise ValueError("Non-public webhook")
    stamp = str(int(time.time()))
    body = row["body"]
    sig = hmac.digest(row["secret"].encode(), stamp.encode() + b"." + body, "sha256").hex()
    try:
        conn.sock = socket.create_connection((str(ip), conn.port), timeout=5)
        if u.scheme == "https":
            conn.sock = ssl.create_default_context().wrap_socket(
                conn.sock, server_hostname=u.hostname
            )
        path = u.path or "/"
        conn.request(
            "POST",
            path + ("?" + u.query if u.query else ""),
            body,
            {
                "Content-Type": "application/json",
                "X-Anywhere-Timestamp": stamp,
                "X-Anywhere-Signature": "sha256=" + sig,
                "Idempotency-Key": row["event_id"],
            },
        )
        with conn.getresponse() as response:
            return 200 <= response.status < 300
    finally:
        conn.close()


async def deliver(store, allow_local):
    cleanup = 0
    while True:
        if time.monotonic() >= cleanup:
            store.expire()
            cleanup = time.monotonic() + 60
        row = store.next_delivery()
        if row is None:
            await asyncio.sleep(0.25)
            continue
        try:
            success = await asyncio.to_thread(post, row, allow_local)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            logger.warning("Delivery %s: %s", row["event_id"], type(exc).__name__)
            success = False
        store.finish(row, success)
