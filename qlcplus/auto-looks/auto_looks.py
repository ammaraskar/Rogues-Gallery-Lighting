#!/usr/bin/env python3
"""Music analysis for QLC+: the beat clock, and automatic looks.

Beat clock (always on): aubio's tempo tracker finds the beats in the USB mic and
sends each one to QLC+ as MIDI clock over a virtual MIDI port (snd-virmidi,
"VirMIDI 5-0"). QLC+'s beat generator is set to that MIDI input ("Plugin"), so
every beat-synced chase follows aubio. QLC+'s own audio beat tracker kept losing
lock (6 dropouts totalling ~61 s in a 3 min test, vs none for aubio).

Automatic looks: switch QLC+ looks with the music's intensity.

Listens to the USB mic (via PipeWire, shared with QLC+'s own beat detection),
classifies the music as calm / normal / intense, or detects a pause, and presses
console buttons through QLC+'s web API. It only acts while the "Music Reactive
(may strobe)" button on the console is on.

Intensity detection is ported from scheb/sound-to-light-osc (MIT,
src/analyzer.py SpectralFluxIntensityDetector and NewSongDetector): spectral
flux over the whole spectrum, the median of the last second compared with the
median of the last minute, with hysteresis and a one-second debounce. It's
relative, so it tracks builds, drops and breakdowns rather than absolute volume.

  state   looks (House & looks)        FX                spiders
  calm    Rainbow                      Beat colours off  Sweep slow
  normal  (cleared)                    Beat colours      Sweep beat
  intense (cleared)                    Beat colours +    Scissor beat
                                       strobe burst
  pause   Warm (house)                 Beat colours off  (stopped, hold position)
"""
import asyncio
import logging
import os
import time
from collections import deque

import aubio
import numpy as np
import websockets

QLC_WS = "ws://127.0.0.1:9999/qlcplusWS"
RATE = 44100
HOP = 882  # 20 ms per analysis frame, as in the original
WINDOW = 2048
FPS = RATE / HOP

# Intensity (original constants)
HISTORY_S, RECENT_S, MIN_HISTORY_S = 60, 1, 5
INTENSE_ENTER, INTENSE_EXIT, CALM_ENTER, CALM_EXIT = 1.3, 1.1, 0.7, 0.9
DEBOUNCE_FRAMES = 50  # ~1 s
# Hold each state at least this long so short peaks don't flick the looks (and
# fire a strobe burst) every few seconds. Not applied to pauses.
MIN_HOLD_S = 8
# Pause: frame peak under 5% of the loudest peak of the last 30 s for over 1 s
PAUSE_RATIO, PAUSE_S, PEAK_HISTORY_S = 0.05, 1.0, 30
STROBE_BURST_S = 1.5

# Console buttons, by caption (newlines in captions become spaces)
MUSIC_BUTTON = "Music Reactive (may strobe)"  # the on/off switch for this service
LOOK_BUTTONS = ["Warm", "Neutral", "Cool", "Warm (dimmable)", "Red", "Amber", "Green", "Cyan",
                "Blue", "Purple", "Pink", "White", "L red R blue", "L purple R cyan", "Rainbow",
                "Ping-pong", "Swap"]
SPIDER_BUTTONS = ["Sweep slow", "Sweep med", "Sweep fast", "Sweep beat",
                  "Scissor slow", "Scissor med", "Scissor fast", "Scissor beat"]
PLAN = {  # state -> (look to switch on or None to clear, beat colours on?, spider move or None)
    "calm": ("Rainbow", False, "Sweep slow"),
    "normal": (None, True, "Sweep beat"),
    "intense": (None, True, "Scissor beat"),
    "pause": ("Warm", False, None),
}

log = logging.getLogger("auto-looks")

MIDI_DEV = "/dev/snd/midiC5D0"  # snd-virmidi pinned to card 5 (/etc/modprobe.d)
AUBIO_HOP, AUBIO_WIN = 512, 1024
# QLC+ counts 24 MIDI clocks per beat, and Start resets its count to 1. Start + 23
# clocks therefore lands exactly one beat in QLC+, and re-aligns on every beat.
BEAT_BURST = bytes([0xFA] + [0xF8] * 23)


class BeatClock:
    """aubio tempo tracking -> one MIDI-clock 'beat' per detected beat."""

    def __init__(self):
        self.tempo = aubio.tempo("default", AUBIO_WIN, AUBIO_HOP, RATE)
        self.pending = np.zeros(0, dtype=np.float32)
        self.fd = None
        self.beats = 0
        self.last_report = time.monotonic()

    def _send_beat(self):
        try:
            if self.fd is None:
                self.fd = os.open(MIDI_DEV, os.O_WRONLY | os.O_NONBLOCK)
            os.write(self.fd, BEAT_BURST)
        except OSError as e:
            if self.fd is not None:
                os.close(self.fd)
            self.fd = None
            log.warning("beat clock: can't write %s (%s)", MIDI_DEV, e)

    def process(self, hop):
        self.pending = np.concatenate((self.pending, hop))
        while len(self.pending) >= AUBIO_HOP:
            chunk, self.pending = self.pending[:AUBIO_HOP], self.pending[AUBIO_HOP:]
            if self.tempo(chunk)[0]:
                self._send_beat()
                self.beats += 1
        now = time.monotonic()
        if now - self.last_report >= 10:
            if self.beats:
                log.info("beat clock BPM: %d (confidence %.2f, %d beats in %.0f s)",
                         round(self.tempo.get_bpm()), self.tempo.get_confidence(),
                         self.beats, now - self.last_report)
            self.beats, self.last_report = 0, now


class IntensityDetector:
    def __init__(self):
        self.window = np.hanning(WINDOW)
        self.buf = np.zeros(WINDOW, dtype=np.float32)
        self.prev = None
        self.flux = deque(maxlen=int(HISTORY_S * FPS))
        self.peaks = deque(maxlen=int(PEAK_HISTORY_S * FPS))
        self.state, self.candidate, self.candidate_frames = "normal", "normal", 0
        self.quiet_frames, self.paused = 0, False
        self.held_frames = 0

    def reset(self):
        self.flux.clear()
        self.prev = None
        self.state = self.candidate = "normal"
        self.candidate_frames = self.held_frames = 0

    def process(self, hop):
        """Feed one 20 ms frame of float samples; returns the current state."""
        self.buf = np.concatenate((self.buf[len(hop):], hop))
        peak = float(np.max(np.abs(hop)))
        self.peaks.append(peak)

        # Pause / new song
        loudest = max(self.peaks)
        if loudest > 1e-3 and peak < PAUSE_RATIO * loudest:
            self.quiet_frames += 1
        else:
            if self.paused:
                self.paused = False
                self.reset()  # new song: build a fresh baseline
            self.quiet_frames = 0
        if not self.paused and self.quiet_frames > PAUSE_S * FPS:
            self.paused = True
        if self.paused:
            return "pause"

        # Spectral flux over the whole spectrum
        mag = np.abs(np.fft.rfft(self.buf * self.window))
        if self.prev is not None:
            self.flux.append(float(np.sum(np.maximum(0.0, mag - self.prev))))
        self.prev = mag
        if len(self.flux) < MIN_HISTORY_S * FPS:
            return self.state

        recent_n = int(RECENT_S * FPS)
        avg = float(np.median(self.flux))
        recent = float(np.median(list(self.flux)[-recent_n:]))
        if avg <= 0:
            return self.state
        r = recent / avg

        if self.state == "intense":
            target = "calm" if r < CALM_ENTER else "normal" if r < INTENSE_EXIT else "intense"
        elif self.state == "calm":
            target = "normal" if r > CALM_EXIT else "calm"
        else:
            target = "intense" if r > INTENSE_ENTER else "calm" if r < CALM_ENTER else "normal"

        if target == self.candidate:
            self.candidate_frames += 1
        else:
            self.candidate, self.candidate_frames = target, 1
        self.held_frames += 1
        if (self.candidate != self.state and self.candidate_frames >= DEBOUNCE_FRAMES
                and self.held_frames >= MIN_HOLD_S * FPS):
            log.info("auto intensity %s -> %s (ratio %.2f)", self.state, self.candidate, r)
            self.state, self.held_frames = self.candidate, 0
        return self.state


class Qlc:
    """Minimal QLC+ 5 web API client (toggle buttons take 255 = on, 0 = off)."""

    def __init__(self, ws):
        self.ws = ws
        self.ids = {}
        self.lock = asyncio.Lock()

    async def api(self, cmd):
        async with self.lock:
            await self.ws.send("QLC+API|" + cmd)
            while True:
                r = await asyncio.wait_for(self.ws.recv(), 5)
                if r.startswith("QLC+API|" + cmd.split("|")[0]):
                    return r.split("|")

    async def load_widgets(self):
        p = await self.api("getWidgetsList")
        self.ids = {p[i + 1].replace("\n", " "): p[i] for i in range(2, len(p) - 1, 2)}
        missing = [b for b in LOOK_BUTTONS + SPIDER_BUTTONS + ["Beat colours", "Strobe (hold)", MUSIC_BUTTON]
                   if b not in self.ids]
        if missing:
            log.warning("buttons not found on the console: %s", missing)

    async def is_on(self, name):
        if name not in self.ids:
            return False
        p = await self.api(f"getWidgetStatus|{self.ids[name]}")
        return len(p) > 3 and p[3] not in ("0", "")

    async def send(self, name, value):
        if name in self.ids:
            async with self.lock:
                await self.ws.send(f"{self.ids[name]}|{value}")

    async def set(self, name, on):
        """Toggle buttons treat a message as a press: sending 255 to a button
        that's already on turns it off. Only send when the state must change."""
        if name in self.ids and await self.is_on(name) != on:
            await self.send(name, 255 if on else 0)

    async def only(self, group, name):
        """Turn `name` on (if given) and everything else in `group` off."""
        for b in group:
            if b != name:
                await self.set(b, False)
        if name:
            await self.set(name, True)

    async def apply(self, state, previous):
        look, beat, spider = PLAN[state]
        await self.only(LOOK_BUTTONS, look)
        await self.set("Beat colours", beat)
        await self.only(SPIDER_BUTTONS, spider)
        if state == "intense" and previous != "intense":
            await self.send("Strobe (hold)", 255)  # flash button: press...
            await asyncio.sleep(STROBE_BURST_S)
            await self.send("Strobe (hold)", 0)  # ...and release


async def audio_frames(queue):
    proc = await asyncio.create_subprocess_exec(
        "parecord", "--channels=1", f"--rate={RATE}", "--format=s16le", "--raw", "--latency-msec=40",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        while True:
            data = await proc.stdout.readexactly(HOP * 2)
            await queue.put(np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0)
    finally:
        proc.kill()


async def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    frames = asyncio.Queue(maxsize=100)
    asyncio.create_task(audio_frames(frames))
    det = IntensityDetector()
    clock = BeatClock()
    state = "normal"

    async def analyse():
        nonlocal state
        while True:
            frame = await frames.get()
            clock.process(frame)
            state = det.process(frame)

    asyncio.create_task(analyse())

    while True:  # (re)connect to QLC+
        try:
            async with websockets.connect(QLC_WS, open_timeout=10, ping_interval=None) as ws:
                qlc = Qlc(ws)
                await qlc.load_widgets()
                log.info("auto connected to QLC+")
                enabled, applied, reported = None, None, None
                while True:
                    now_enabled = await qlc.is_on(MUSIC_BUTTON)
                    if now_enabled != enabled:
                        enabled, applied = now_enabled, None
                    # Report every change (also while disabled) for the mic debug page.
                    if (enabled, state) != reported:
                        reported = (enabled, state)
                        log.info("auto enabled=%d state=%s", enabled, state)
                    if enabled and state != applied:
                        await qlc.apply(state, applied)
                        applied = state
                    await asyncio.sleep(0.25)
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
            log.warning("auto QLC+ connection lost (%s); retrying", e)
            await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(main())
