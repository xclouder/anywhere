"""One-shot loopback demo. Create a temporary source, grant a webhook, check and clean up."""

import argparse
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from queue import Queue
from urllib.request import Request, urlopen

from send import send_wav


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    args = parser.parse_args()
    host = "127.0.0.1:" + os.getenv("PORT", "8000")
    headers = {
        "Authorization": "Bearer " + os.environ["ADMIN_TOKEN"],
        "Content-Type": "application/json",
    }
    received = Queue()

    def api(method, path, **data):
        req = Request(
            "http://" + host + "/api/" + path,
            headers=headers,
            method=method,
            data=json.dumps(data).encode() if data else None,
        )
        with urlopen(req, timeout=10) as response:
            return json.load(response)

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            stamp = self.headers.get("X-Anywhere-Timestamp", "0")
            sig = hmac.digest(app["secret"].encode(), stamp.encode() + b"." + body, "sha256")
            if abs(time.time() - int(stamp)) > 300 or not hmac.compare_digest(
                "sha256=" + sig.hex(), self.headers.get("X-Anywhere-Signature", "")
            ):
                self.send_error(401)
                return
            self.send_response(204)
            self.end_headers()
            received.put(json.loads(body))

    if not api("GET", "state")["allow_local"]:
        raise SystemExit("Start the local service with ALLOW_LOCAL_WEBHOOKS=1")
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        source = api("POST", "sources", name="demo")
        app = None
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        try:
            app = api("POST", "apps", name="demo", url=f"http://127.0.0.1:{server.server_port}/")
            api("PUT", "grants", source_id=source["id"], app_id=app["id"], allowed=True)
            worker.start()
            result = send_wav("ws://" + host + "/v1/audio", source["token"], args.file)
            event = received.get(timeout=15)
            if result.pop("queued") != 1 or event != result:
                raise RuntimeError("Unexpected delivery")
            print("Verified signed webhook:", json.dumps(event, ensure_ascii=False))
        finally:
            if worker.is_alive():
                server.shutdown()
                worker.join()
            api("DELETE", "sources/" + source["id"])
            if app:
                api("DELETE", "apps/" + app["id"])


if __name__ == "__main__":
    main()
