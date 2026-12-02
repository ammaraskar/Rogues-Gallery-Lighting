#!/usr/bin/env python3
"""Stream deck lighting console: drives QLC+ from the VSD N4 Pro.

Talks to QLC+ through its web API, as the NSPanel and auto-looks do: it
presses virtual console widgets by caption, and mirrors their state from QLC+'s
push messages. So changes from the web console, the NSPanel or auto-looks show
up on the deck, and the deck needs nothing in QLC+ beyond the console widgets.

    [Rainbow] [Colour jump] [Beat colours] [Strobe (hold)] [Music auto]
    [Sweep]   [Scissor]     [On beat]      [House warm]    [All off]
    | Brightness |    Look    | Colour speed |  Movement  |   touch bar
       knob 1       knob 2        knob 3         knob 4

Knobs (a tap on the bar panel above a knob = pushing that knob):
  1 Brightness    turn: dim the looks and FX (the Master and FX master
                  submasters, and house Dim). Push: blackout / restore.
  2 Look          turn: step through the colours, splits and colour chases,
                  switching to each one live. Push: look on / off.
                  A swipe on the touch bar also steps through them.
  3 Colour speed  turn: speed of Rainbow / Ping-pong / Swap (the "Colour
                  speed" dial) and of Colour jump. Push: back to the default.
  4 Movement      turn: speed of Sweep / Scissor (the "Move speed" dial), or
                  with no movement on, tilt both heads by hand. Push: off →
                  Sweep → Scissor → off.
"""
import asyncio
import colorsys
import json
import logging
import math
import os
import threading
import time
import urllib.request
from collections import deque

import websockets
from PIL import Image, ImageDraw

import streamdock
from streamdock import (N4Pro, BarTap, KeyPress, KeyRelease, KnobPress, KnobTurn,
                        Swipe, render_tile)

log = logging.getLogger("console")

QLC_WS = os.environ.get("QLC_WS", "ws://127.0.0.1:9999/qlcplusWS")
STATE_FILE = os.path.expanduser("~/.local/state/streamdock-console.json")

# Console widget captions (newlines become spaces). See qlcplus/make_workspace.py.
MASTERS = ["Master", "FX master", "Dim"]
COLOUR_DIAL, MOVE_DIAL, JUMP_SPEED = "Colour speed", "Move speed", "Jump speed"
TILTS = ["Left tilt", "Right tilt"]
RAINBOW = "Rainbow"

# Knob 2's looks, in order: (caption, colours for the display: one, two for a split, None = rainbow)
LOOKS = [
    ("Red", [(229, 57, 53)]),
    ("Amber", [(251, 140, 0)]),
    ("Green", [(67, 160, 71)]),
    ("Cyan", [(0, 172, 193)]),
    ("Blue", [(30, 64, 255)]),
    ("Purple", [(142, 36, 170)]),
    ("Pink", [(236, 64, 122)]),
    ("White", [(245, 245, 245)]),
    ("L red R blue", [(229, 57, 53), (30, 64, 255)]),
    ("L purple R cyan", [(142, 36, 170), (0, 172, 193)]),
    (RAINBOW, None),
    ("Ping-pong", [(142, 36, 170), (20, 20, 20)]),
    ("Swap", [(30, 64, 255), (229, 57, 53)]),
]
HOUSE = ["Warm", "Neutral", "Cool", "Warm (dimmable)", "Neutral (dimmable)", "Custom colour"]

# Movement: (pattern, on beat?) -> button caption. The timed ones are scaled by the Move speed dial.
MOVES = {("Sweep", False): "Sweep med", ("Sweep", True): "Sweep beat",
         ("Scissor", False): "Scissor med", ("Scissor", True): "Scissor beat"}
MOVE_BUTTONS = {f"{p} {s}": (p, s == "beat")
                for p in ("Sweep", "Scissor") for s in ("slow", "med", "fast", "beat")}

COLOUR_MS = dict(default=4000, lo=250, hi=16000)
MOVE_MS = dict(default=3000, lo=500, hi=20000)
STEPS_PER_DOUBLING = 6  # knob detents to halve / double a speed
BRIGHT_STEP = 10  # of 255, per detent
TILT_STEP = 6

GREY, DARK = (110, 110, 110), (24, 24, 24)


class Qlc:
    """QLC+ web API client that keeps a mirror of the console's widget state."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.ws = None
        self.ready = False
        self.ids = {}       # caption -> widget id
        self.values = {}    # widget id -> 0-255
        self.override = {}  # slider id -> overriding (a monitored slider holding its channel)
        self.speed = {}     # speed dial id -> ms
        self._pending = deque()  # (api command, future)

    async def run(self):
        while True:
            try:
                async with websockets.connect(QLC_WS, open_timeout=10, ping_interval=None,
                                              max_size=None) as ws:
                    self.ws = ws
                    reader = asyncio.create_task(self._read(ws))
                    try:
                        await self._sync()
                        self.ready = True
                        log.info("connected to QLC+: %d widgets", len(self.ids))
                        self.on_change()
                        await reader
                    finally:
                        reader.cancel()
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
                log.warning("QLC+ connection lost (%s); retrying", e)
            self.ws, self.ready = None, False
            while self._pending:
                self._pending.popleft()[1].cancel()
            self.on_change()
            await asyncio.sleep(3)

    async def _read(self, ws):
        async for msg in ws:
            f = msg.split("|")
            if f[0] == "QLC+API":
                for i, (cmd, fut) in enumerate(self._pending):
                    if cmd == f[1]:
                        del self._pending[i]
                        if not fut.done():
                            fut.set_result(f)
                        break
                continue
            if len(f) < 3 or not f[0].isdigit():
                continue
            wid, kind = int(f[0]), f[1]
            if kind in ("BUTTON", "SLIDER"):
                self.values[wid] = int(f[2])
            elif kind == "SLIDER_OVERRIDE":
                self.override[wid] = f[2] in ("1", "true")
            elif kind == "SPEED_STATE":
                self.speed[wid] = int(f[2])
            else:
                continue
            self.on_change()

    async def api(self, cmd):
        fut = asyncio.get_running_loop().create_future()
        self._pending.append((cmd.split("|")[0], fut))
        await self.ws.send("QLC+API|" + cmd)
        return await asyncio.wait_for(fut, 5)

    async def _sync(self):
        # QLC+ 5 only pushes widget changes (BUTTON, SLIDER, ...) for widgets
        # that a web console page has loaded, and only after the first load
        # since QLC+ started. Fetching the page's JSON sets that up (it's
        # idempotent), so we see the state the web console and NSPanel change.
        url = QLC_WS.replace("ws://", "http://").rsplit("/", 1)[0] + "/vc.json"
        await asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=10).read())
        f = await self.api("getWidgetsList")
        self.ids = {f[i + 1].replace("\n", " "): int(f[i]) for i in range(2, len(f) - 1, 2)}
        self.values, self.override, self.speed = {}, {}, {}
        for wid in self.ids.values():
            r = await self.api(f"getWidgetStatus|{wid}")
            if len(r) > 3 and r[3].isdigit():
                self.values[wid] = int(r[3])
        missing = [c for c in [*MASTERS, COLOUR_DIAL, MOVE_DIAL, JUMP_SPEED, *TILTS, *MOVE_BUTTONS,
                               *(n for n, _ in LOOKS), "Colour jump", "Beat colours", "Strobe (hold)",
                               "Music Reactive (may strobe)", "Warm", "All off"] if c not in self.ids]
        if missing:
            log.warning("not on the QLC+ console (regenerate the workspace?): %s", missing)

    # -- by caption --

    def on(self, caption):
        return self.values.get(self.ids.get(caption), 0) != 0

    def value(self, caption, default=0):
        return self.values.get(self.ids.get(caption), default)

    async def send(self, caption, args):
        if self.ready and caption in self.ids:
            await self.ws.send(f"{self.ids[caption]}|{args}")

    async def set_button(self, caption, on):
        """Every message to a toggle button toggles it, so only send on a change."""
        if self.ready and caption in self.ids and self.on(caption) != on:
            self.values[self.ids[caption]] = 255 if on else 0  # until QLC+ confirms
            await self.send(caption, 255)

    async def set_slider(self, caption, value):
        if caption in self.ids:
            self.values[self.ids[caption]] = value
            self.override[self.ids[caption]] = True  # moving a monitored slider overrides
            await self.send(caption, value)

    async def release(self, caption):
        """Let a monitored slider go, so running functions drive its channels again."""
        if caption in self.ids and self.override.get(self.ids[caption]):
            self.override[self.ids[caption]] = False
            await self.send(caption, "SLIDER_OVERRIDE|0")

    def overriding(self, caption):
        return self.override.get(self.ids.get(caption), False)

    async def set_speed(self, caption, ms):
        if caption in self.ids:
            self.speed[self.ids[caption]] = ms
            await self.send(caption, f"SPEED_TIME|{ms}")


# --- drawing -------------------------------------------------------------------

def hue_strip(size, offset=0.0):
    w, h = size
    img = Image.new("RGB", size)
    draw = ImageDraw.Draw(img)
    for x in range(w):
        r, g, b = colorsys.hsv_to_rgb((x / w + offset) % 1, 0.9, 0.85)
        draw.line([(x, 0), (x, h)], fill=(int(r * 255), int(g * 255), int(b * 255)))
    return img


def swatch(size, colours):
    """Background for a look: one colour, two halves, or a rainbow."""
    if colours is None:
        return hue_strip(size)
    img = Image.new("RGB", size, colours[0])
    if len(colours) > 1:
        ImageDraw.Draw(img).rectangle([size[0] // 2, 0, size[0], size[1]], fill=colours[1])
    return img


def dim(colour, f=0.25):
    return tuple(int(c * f) for c in colour)


def text_on(colours):
    if colours is None:
        return "white"
    r, g, b = colours[0]
    return "black" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "white"


def panel(title, value, colour=(255, 255, 255), meter=None, bg=None, fg="white"):
    """A touch bar panel: small title, big value, optional meter along the bottom."""
    size = streamdock.BAR_SIZE
    img = bg.copy() if bg is not None else Image.new("RGB", size, DARK)
    draw = ImageDraw.Draw(img)
    on_bg = bg is not None
    draw.text((8, 6), title.upper(), font=streamdock._font(15), fill=fg if on_bg else GREY,
              stroke_width=1 if on_bg else 0, stroke_fill="black")
    font = streamdock._font(30)
    for fs in range(30, 13, -2):
        font = streamdock._font(fs)
        if draw.textlength(value, font=font) <= size[0] - 16:
            break
    draw.text((size[0] / 2, 62), value, font=font, fill=fg, anchor="mm",
              stroke_width=2 if on_bg else 0, stroke_fill="black")
    if meter is not None:
        draw.rectangle([8, 96, size[0] - 8, 104], fill=(50, 50, 50))
        draw.rectangle([8, 96, 8 + int((size[0] - 16) * max(0.0, min(1.0, meter))), 104], fill=colour)
    return img


def fmt_ms(ms):
    return f"{ms / 1000:.1f} s" if ms < 10000 else f"{ms / 1000:.0f} s"


# --- console -------------------------------------------------------------------

class Console:
    def __init__(self):
        self.loop = None
        self.deck = N4Pro(brightness=80)
        self.qlc = Qlc(self.changed)
        self.look_idx = 0
        self.beat_move = False
        self.blackout_level = None  # brightness to restore, while blacked out
        self.tilt = 128
        self.sent_jump = None
        self.colour_ms, self.move_ms = COLOUR_MS["default"], MOVE_MS["default"]
        self.load_state()
        self.dirty = asyncio.Event()
        self.queued = {}  # key -> coroutine factory; sent at most every TICK (knobs spin fast)
        self.drawn = {}
        self.deck_ok = False

    # -- persistence of the deck's own settings (QLC+ can't report dial times) --

    def load_state(self):
        try:
            s = json.load(open(STATE_FILE))
            self.colour_ms, self.move_ms = int(s["colour_ms"]), int(s["move_ms"])
            self.look_idx, self.beat_move = int(s["look_idx"]) % len(LOOKS), bool(s["beat_move"])
        except (OSError, ValueError, KeyError):
            pass

    def save_state(self):
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE + ".tmp", "w") as fh:
            json.dump(dict(colour_ms=self.colour_ms, move_ms=self.move_ms,
                           look_idx=self.look_idx, beat_move=self.beat_move), fh)
        os.replace(STATE_FILE + ".tmp", STATE_FILE)

    # -- derived state --

    def changed(self):
        if self.loop:
            self.loop.call_soon_threadsafe(self.dirty.set)

    def active_look(self):
        """Index into LOOKS of the look that's on, or None."""
        for i, (cap, _) in enumerate(LOOKS):
            if self.qlc.on(cap):
                return i
        return None

    def active_house(self):
        return next((h for h in HOUSE if self.qlc.on(h)), None)

    def movement(self):
        """(pattern, on beat?, caption) of the running movement, or None."""
        for cap, (pattern, beat) in MOVE_BUTTONS.items():
            if self.qlc.on(cap):
                return pattern, beat, cap
        return None

    def brightness(self):
        return self.qlc.value("Master", 255)

    def jump_value(self):
        # Colour speed time -> PAR jump speed (0 slow .. 255 fast), on a log scale
        f = math.log(self.colour_ms / COLOUR_MS["lo"]) / math.log(COLOUR_MS["hi"] / COLOUR_MS["lo"])
        return max(1, min(255, round(255 * (1 - f))))

    # -- outgoing, coalesced --

    def queue(self, key, factory):
        self.queued[key] = factory

    async def sender(self):
        while True:
            await asyncio.sleep(0.04)
            jobs, self.queued = self.queued, {}
            for factory in jobs.values():
                try:
                    await factory()
                except (OSError, websockets.WebSocketException) as e:
                    log.warning("send failed: %s", e)

    def set_brightness(self, level):
        level = max(0, min(255, level))
        for m in MASTERS:  # show it now; the send is coalesced
            if m in self.qlc.ids:
                self.qlc.values[self.qlc.ids[m]] = level
        self.queue("bright", lambda: asyncio.gather(*(self.qlc.set_slider(m, level) for m in MASTERS)))
        self.dirty.set()

    async def reconcile(self):
        """Keep the monitored sliders from fighting the running functions."""
        q = self.qlc
        if not q.ready:
            return
        if q.on("Colour jump"):
            if not q.overriding(JUMP_SPEED) or self.sent_jump != self.jump_value():
                self.sent_jump = self.jump_value()
                await q.set_slider(JUMP_SPEED, self.sent_jump)
        else:
            self.sent_jump = None
            await q.release(JUMP_SPEED)  # else it pins the High CRI colour temperature
        if self.movement():
            for t in TILTS:
                await q.release(t)  # else the head ignores the sweep
        for dial, ms in ((COLOUR_DIAL, self.colour_ms), (MOVE_DIAL, self.move_ms)):
            wid = q.ids.get(dial)
            if wid is not None and q.speed.get(wid) is None:
                await q.set_speed(dial, ms)  # first connection: QLC+ can't tell us its time

    # -- input --

    async def handle(self, ev):
        q = self.qlc
        log.debug("%s", ev)
        if isinstance(ev, KeyPress):
            await self.key(ev.key)
        elif isinstance(ev, KeyRelease) and ev.key == 4:
            await q.send("Strobe (hold)", 0)
        elif isinstance(ev, KnobTurn):
            await self.turn(ev.knob, ev.delta)
        elif isinstance(ev, KnobPress):
            await self.push(ev.knob)
        elif isinstance(ev, BarTap):
            await self.push(ev.panel)
        elif isinstance(ev, Swipe):
            await self.turn(2, ev.direction)
        self.dirty.set()

    async def key(self, k):
        q = self.qlc
        if k == 1:
            self.look_idx = next(i for i, (c, _) in enumerate(LOOKS) if c == RAINBOW)
            await q.set_button(RAINBOW, not q.on(RAINBOW))
        elif k == 2:
            await q.set_button("Colour jump", not q.on("Colour jump"))
        elif k == 3:
            await q.set_button("Beat colours", not q.on("Beat colours"))
        elif k == 4:
            await q.send("Strobe (hold)", 255)  # flash: on until the key is released
        elif k == 5:
            await q.set_button("Music Reactive (may strobe)", not q.on("Music Reactive (may strobe)"))
        elif k in (6, 7):
            pattern = "Sweep" if k == 6 else "Scissor"
            await self.set_movement(None if (self.movement() or (None,))[0] == pattern else pattern)
        elif k == 8:
            self.beat_move = not self.beat_move
            m = self.movement()
            if m:
                await self.set_movement(m[0])
            self.save_state()
        elif k == 9:
            await q.set_button("Warm", not q.on("Warm"))
        elif k == 10:
            await q.send("All off", 255)

    async def set_movement(self, pattern):
        current = self.movement()
        if pattern is None:
            if current:
                await self.qlc.set_button(current[2], False)
            return
        # The Spiders frame is a solo frame: starting one stops the other.
        await self.qlc.set_button(MOVES[(pattern, self.beat_move)], True)
        for t in TILTS:
            await self.qlc.release(t)

    async def turn(self, knob, d):
        q = self.qlc
        if knob == 1:
            base = self.blackout_level if self.blackout_level is not None else self.brightness()
            self.blackout_level = None
            self.set_brightness(base + d * BRIGHT_STEP)
        elif knob == 2:
            self.look_idx = (self.look_idx + d) % len(LOOKS)
            cap = LOOKS[self.look_idx][0]
            self.queue("look", lambda: q.set_button(cap, True))
            self.save_state()
        elif knob == 3:
            self.colour_ms = self.scale(self.colour_ms, -d, COLOUR_MS)
            ms = self.colour_ms
            self.queue("colour", lambda: q.set_speed(COLOUR_DIAL, ms))
            self.queue("jump", self.reconcile)
            self.save_state()
        elif knob == 4:
            if self.movement():
                self.move_ms = self.scale(self.move_ms, -d, MOVE_MS)
                ms = self.move_ms
                self.queue("move", lambda: q.set_speed(MOVE_DIAL, ms))
                self.save_state()
            else:  # nothing moving: tilt both heads by hand
                self.tilt = max(0, min(255, self.tilt + d * TILT_STEP))
                t = self.tilt
                self.queue("tilt", lambda: asyncio.gather(*(q.set_slider(s, t) for s in TILTS)))

    @staticmethod
    def scale(ms, faster, limits):
        """Clockwise = faster = shorter time, by a fixed ratio per detent."""
        ms = ms * 2 ** (faster / STEPS_PER_DOUBLING)
        return int(max(limits["lo"], min(limits["hi"], round(ms / 10) * 10)))

    async def push(self, knob):
        q = self.qlc
        if knob == 1:
            if self.blackout_level is None:
                self.blackout_level = self.brightness() or 255
                self.set_brightness(0)
            else:
                level, self.blackout_level = self.blackout_level, None
                self.set_brightness(level)
        elif knob == 2:
            cap = LOOKS[self.look_idx][0]
            await q.set_button(cap, not q.on(cap))
        elif knob == 3:
            self.colour_ms = COLOUR_MS["default"]
            await q.set_speed(COLOUR_DIAL, self.colour_ms)
            await self.reconcile()
            self.save_state()
        elif knob == 4:
            order = [None, "Sweep", "Scissor"]
            m = self.movement()
            await self.set_movement(order[(order.index(m[0] if m else None) + 1) % 3])

    # -- output --

    def tiles(self):
        """What every key and bar panel should show, as hashable specs."""
        q = self.qlc
        if not q.ready:
            off = ("text", "QLC+\noffline", (60, 0, 0), "white", None)
            return ({k: off for k in range(1, 11)},
                    {p: ("panel", "QLC+", "offline", None) for p in range(1, 5)})
        mv = self.movement()

        def key(label, on, colour, rainbow=False):
            return ("key", label, on, colour, rainbow)

        keys = {
            1: key("Rainbow", q.on(RAINBOW), (255, 255, 255), rainbow=True),
            2: key("Colour\njump", q.on("Colour jump"), (255, 213, 79)),
            3: key("Beat\ncolours", q.on("Beat colours"), (0, 137, 123)),
            4: key("Strobe\n(hold)", q.on("Strobe (hold)"), (255, 255, 255)),
            5: key("Music\nauto", q.on("Music Reactive (may strobe)"), (126, 87, 194)),
            6: key("Sweep", bool(mv and mv[0] == "Sweep"), (84, 110, 122)),
            7: key("Scissor", bool(mv and mv[0] == "Scissor"), (69, 90, 100)),
            8: key("On beat", self.beat_move, (0, 121, 107)),
            9: key("House\nwarm", q.on("Warm"), (255, 183, 77)),
            10: key("All off", False, (200, 40, 40)),
        }

        bright = self.brightness()
        if self.blackout_level is not None:
            p1 = ("panel", "Brightness", "BLACKOUT", (229, 57, 53), 0.0)
        else:
            p1 = ("panel", "Brightness", f"{round(bright * 100 / 255)}%", (255, 255, 255), bright / 255)

        active, house = self.active_look(), self.active_house()
        if active is not None:
            self.look_idx = active  # follow changes made elsewhere
            p2 = ("look", LOOKS[active][0], True)
        elif house:
            p2 = ("panel", "House", house, (255, 183, 77), None)
        else:
            p2 = ("look", LOOKS[self.look_idx][0], False)

        jump = " +jump" if q.on("Colour jump") else ""
        p3 = ("panel", "Colour speed", fmt_ms(self.colour_ms) + jump, (255, 213, 79),
              1 - math.log(self.colour_ms / COLOUR_MS["lo"]) / math.log(COLOUR_MS["hi"] / COLOUR_MS["lo"]))
        if mv and mv[1]:
            p4 = ("panel", f"Move: {mv[0]}", "on beat", (0, 200, 170), None)
        elif mv:
            ms = self.move_ms * {"slow": 2, "med": 1, "fast": 0.5}[mv[2].split()[1]]
            p4 = ("panel", f"Move: {mv[0]}", fmt_ms(ms), (0, 200, 170),
                  1 - math.log(self.move_ms / MOVE_MS["lo"]) / math.log(MOVE_MS["hi"] / MOVE_MS["lo"]))
        else:
            tilt = q.value("Left tilt", self.tilt)
            p4 = ("panel", "Move: off", f"tilt {round(tilt * 100 / 255)}%", GREY, tilt / 255)
        return keys, {1: p1, 2: p2, 3: p3, 4: p4}

    def draw_key(self, spec):
        if spec[0] == "text":
            _, text, bg, fg, _ = spec
            return render_tile(streamdock.KEY_SIZE, text, bg, fg)
        _, label, on, colour, rainbow = spec
        size = streamdock.KEY_SIZE
        if on and rainbow:
            return render_tile(size, label, image=hue_strip(size), border="white")
        if on:
            return render_tile(size, label, bg=colour, fg=text_on([colour]), border="white")
        # Off: dark, with the label in the key's colour (lifted if too dark to read)
        r, g, b = colour
        fg = colour if 0.299 * r + 0.587 * g + 0.114 * b > 150 else tuple(min(255, c + 110) for c in colour)
        return render_tile(size, label, bg=DARK, fg=fg)

    def draw_bar(self, spec):
        if spec[0] == "look":
            _, name, on = spec
            colours = dict(LOOKS)[name]
            if on:
                return panel("Look", name, bg=swatch(streamdock.BAR_SIZE, colours), fg=text_on(colours))
            return panel("Look (off)", name, colour=GREY,
                         bg=Image.blend(swatch(streamdock.BAR_SIZE, colours),
                                        Image.new("RGB", streamdock.BAR_SIZE, DARK), 0.75))
        _, title, value, colour, *meter = spec
        return panel(title, value, colour or (255, 255, 255), meter[0] if meter else None)

    def knob_colours(self):
        q = self.qlc
        if not q.ready:
            return [(60, 0, 0)] * 4
        b = self.brightness() / 255
        k1 = (255, 0, 0) if self.blackout_level is not None else tuple(int(40 + 215 * b) for _ in range(3))
        active = self.active_look()
        cols = LOOKS[active if active is not None else self.look_idx][1]
        if cols is None:  # rainbow: slowly cycle
            r, g, b2 = colorsys.hsv_to_rgb((time.monotonic() / 6) % 1, 1, 1)
            k2 = (int(r * 255), int(g * 255), int(b2 * 255))
        else:
            k2 = cols[0] if active is not None else dim(cols[0])
        k3 = (255, 160, 0)
        k4 = (0, 200, 170) if self.movement() else (40, 40, 40)
        return [k1, k2, k3, k4]

    async def painter(self):
        last_knobs = None
        while True:
            try:
                await asyncio.wait_for(self.dirty.wait(), 0.25)  # the timeout animates the rainbow ring
            except asyncio.TimeoutError:
                pass
            self.dirty.clear()
            await self.reconcile_soon()
            if not self.deck_ok:
                continue
            try:
                keys, bars = self.tiles()
                drew = False
                for k, spec in keys.items():
                    if self.drawn.get(("k", k)) != spec:
                        self.deck.set_key(k, image=encode(self.draw_key(spec)), commit=False)
                        self.drawn[("k", k)] = spec
                        drew = True
                for p, spec in bars.items():
                    if self.drawn.get(("b", p)) != spec:
                        self.deck.set_bar(p, image=encode(self.draw_bar(spec), streamdock.BAR_SIZE),
                                          commit=False)
                        self.drawn[("b", p)] = spec
                        drew = True
                if drew:
                    self.deck.commit()
                knobs = self.knob_colours()
                if knobs != last_knobs:
                    self.deck.set_knob_colors(knobs)
                    last_knobs = knobs
            except OSError as e:
                log.debug("deck write failed (%s); it will be redrawn on reconnect", e)

    async def reconcile_soon(self):
        self.queue("reconcile", self.reconcile)

    # -- main --

    def deck_thread(self, events: asyncio.Queue):
        with self.deck:
            self.deck.set_knob_brightness(60)
            for ev in self.deck.events():
                if isinstance(ev, streamdock.Connected):
                    self.deck_ok = True
                    self.changed()
                elif isinstance(ev, streamdock.Disconnected):
                    self.deck_ok = False
                else:
                    self.loop.call_soon_threadsafe(events.put_nowait, ev)

    async def main(self):
        self.loop = asyncio.get_running_loop()
        self.events = events = asyncio.Queue()
        threading.Thread(target=self.deck_thread, args=(events,), daemon=True).start()
        asyncio.create_task(self.qlc.run())
        asyncio.create_task(self.sender())
        asyncio.create_task(self.painter())
        while True:
            ev = await events.get()
            try:
                await self.handle(ev)
            except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
                log.warning("couldn't handle %s: %s", ev, e)


def encode(img, size=streamdock.KEY_SIZE):
    return streamdock.encode(img, size)


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(message)s")
    console = Console()
    try:
        asyncio.run(console.main())
    except KeyboardInterrupt:
        pass
    finally:
        console.deck.close()
