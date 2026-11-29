#!/usr/bin/env python3
"""Mic & beat-detection debug page for the QLC+ Pi.

Serves index.html on :9997 and a Server-Sent Events stream at /events with:
  {"type": "level", "peak": dBFS, "rms": dBFS, "clip": n}   ~10x a second
  {"type": "bpm", "bpm": n, "t": unix_time}                  when QLC+ logs one
The mic is only recorded while at least one page is open. QLC+'s actual beats
are read by the page itself from QLC+'s websocket (see the beat probe in
make_workspace.py). Standard library only.
"""
import json
import math
import re
import subprocess
import threading
import time
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 9997
RATE = 44100
CHUNK = RATE // 10  # 100 ms
CLIP = 32700
HERE = Path(__file__).resolve().parent
# Tempo: from the aubio beat clock (qlcplus-auto), or QLC+'s own estimate.
BPM_RE = re.compile(r"(?:beat clock|beat source) BPM: (\d+)")
AUTO_RE = re.compile(r"auto enabled=(\d) state=(\w+)")


class Hub:
    """Fan-out of events to connected pages; runs the mic only while needed."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clients = []  # list of (queue list, condition)
        self.mic = None
        self.last_bpm = None
        self.last_auto = None

    def add(self):
        cond = threading.Condition()
        q = []
        with self.lock:
            self.clients.append((q, cond))
            if self.mic is None:
                self.mic = threading.Thread(target=self._mic_loop, daemon=True)
                self.mic.start()
        q.extend(e for e in (self.last_bpm, self.last_auto) if e)
        return q, cond

    def remove(self, client):
        with self.lock:
            if client in self.clients:
                self.clients.remove(client)

    def publish(self, event):
        data = json.dumps(event)
        with self.lock:
            clients = list(self.clients)
        for q, cond in clients:
            with cond:
                q.append(data)
                del q[:-50]  # a stalled page shouldn't grow memory
                cond.notify()

    def _mic_loop(self):
        proc = subprocess.Popen(
            ["parecord", "--channels=1", f"--rate={RATE}", "--format=s16le", "--raw",
             "--latency-msec=50"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            while True:
                with self.lock:
                    if not self.clients:
                        break
                buf = proc.stdout.read(CHUNK * 2)
                if not buf:
                    self.publish({"type": "error", "msg": "mic stream ended"})
                    time.sleep(1)
                    break
                a = array("h", buf)
                peak = max(max(a), -min(a)) / 32768
                rms = math.sqrt(sum(x * x for x in a) / len(a)) / 32768
                clip = sum(1 for x in a if x >= CLIP or x <= -CLIP)
                db = lambda v: round(20 * math.log10(max(v, 1e-6)), 1)
                self.publish({"type": "level", "peak": db(peak), "rms": db(rms), "clip": clip})
        finally:
            proc.kill()
            with self.lock:
                self.mic = None

    def follow_journal(self):
        """QLC+ only logs its tempo estimate, and auto-looks logs its state;
        tail both services' logs for them."""
        while True:
            proc = subprocess.Popen(
                ["journalctl", "-f", "-n", "50", "-u", "qlcplus", "-u", "qlcplus-auto", "-o", "cat"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )
            for line in proc.stdout:
                m = BPM_RE.search(line)
                if m:
                    ev = {"type": "bpm", "bpm": int(m.group(1)), "t": time.time()}
                    self.last_bpm = json.dumps(ev)
                    self.publish(ev)
                m = AUTO_RE.search(line)
                if m:
                    ev = {"type": "auto", "enabled": m.group(1) == "1", "state": m.group(2)}
                    self.last_auto = json.dumps(ev)
                    self.publish(ev)
            time.sleep(2)


hub = Hub()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            body = (HERE / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            client = hub.add()
            q, cond = client
            try:
                while True:
                    with cond:
                        cond.wait_for(lambda: q, timeout=5)
                        items, q[:] = list(q), []
                    out = "".join(f"data: {d}\n\n" for d in items) or ": keepalive\n\n"
                    self.wfile.write(out.encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                hub.remove(client)
        else:
            self.send_error(404)


if __name__ == "__main__":
    threading.Thread(target=hub.follow_journal, daemon=True).start()
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
