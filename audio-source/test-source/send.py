"""Stream a WAV file or raw PCM on stdin using only websockets and the standard library."""

import argparse
import json
import os
import sys
import wave

from websockets.sync.client import connect


def stream(endpoint, token, read):
    with connect(
        endpoint, additional_headers={"Authorization": "Bearer " + token}, compression=None
    ) as ws:
        ready = json.loads(ws.recv(timeout=10))
        if ready["type"] != "ready":
            raise RuntimeError(ready)
        total = 0
        while chunk := read():
            total += len(chunk)
            if total > ready["max_ms"] * 32:
                raise ValueError("Audio exceeds the server duration limit")
            ws.send(chunk)
        ws.send("end")
        result = json.loads(ws.recv(timeout=300))
        if result["type"] != "transcript":
            raise RuntimeError(result)
        return result


def send_wav(endpoint, token, path):
    with wave.open(path, "rb") as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected 16 kHz mono PCM16 WAV")
        return stream(endpoint, token, lambda: f.readframes(1600))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="16 kHz mono PCM16 WAV or - for raw s16le stdin")
    parser.add_argument("--url", default="ws://127.0.0.1:8000/v1/audio")
    args = parser.parse_args()
    token = os.environ["SOURCE_TOKEN"]
    if args.file == "-":
        result = stream(args.url, token, lambda: sys.stdin.buffer.read(3200))
    else:
        result = send_wav(args.url, token, args.file)
    print(json.dumps(result, ensure_ascii=False, indent=2))
