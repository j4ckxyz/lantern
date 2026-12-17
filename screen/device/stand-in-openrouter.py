#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""A stand-in for OpenRouter's speech to text, for trying voice messages end to end without a key
or a real account: it answers every transcription with the same sentence.

It prints how long each recording was and how loud (so you can see that a microphone's sound
arrived), never the sound itself. Standard library only.

    screen/device/stand-in-openrouter.py [PORT]      (default 9120)

then run the service with LANTERN_OPENROUTER_URL=http://127.0.0.1:PORT/api/v1 and any key saved
with `lantern stt-key`.
"""

import base64
import http.server
import io
import json
import math
import sys
import wave
from array import array

TEXT = "This is the stand-in transcript of a voice message."


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        audio = base64.b64decode(body.get("input_audio", {}).get("data", ""))
        with wave.open(io.BytesIO(audio)) as w:
            rate, frames = w.getframerate(), w.readframes(w.getnframes())
        samples = array("h", frames)
        rms = math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0.0
        db = 20 * math.log10(max(rms, 1.0) / 32768)
        print(f"stand-in OpenRouter: {len(samples) / rate:.2f} s of audio at {rate} Hz, loudness {db:.0f} dBFS",
              flush=True)
        out = json.dumps({"text": TEXT, "usage": {"seconds": len(samples) / rate, "cost": 0}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args: object) -> None:
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9120
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"stand-in OpenRouter on http://127.0.0.1:{port}/api/v1", flush=True)
    server.serve_forever()
