#!/usr/bin/env python3
"""Friendly driver for the VSD / Mirabox StreamDock N4 Pro (USB 5548:1023).

Talks straight to Linux /dev/hidraw, so the only dependency is Pillow (for
images). Protocol notes are in reverse-engineering/README.md.

    from streamdock import N4Pro, KeyPress, KnobTurn

    with N4Pro() as deck:
        deck.set_key(1, text="RED", bg="red")
        deck.set_knob_colors(["red", "green", "blue", "white"])
        for ev in deck.events():
            print(ev)

Numbering is physical and 1-based:

    keys     1  2  3  4  5      (top row)
             6  7  8  9 10      (second row)
    touch bar panels 1 2 3 4    (left to right)
    knobs            1 2 3 4    (left to right, each under its bar panel)

The device drops the USB connection if it isn't sent a keep-alive every <15 s,
so N4Pro runs a background thread for that. If the device does disconnect
(cable pulled, keep-alive missed, Pi browned out) events() waits for it to come
back, replays everything that was drawn, and carries on.
"""
from __future__ import annotations

import errno
import glob
import io
import logging
import os
import select
import threading
import time
from dataclasses import dataclass
from typing import Iterator, Sequence

try:
    from PIL import Image, ImageColor, ImageDraw, ImageFont
except ImportError:  # images are optional: lights and input work without Pillow
    Image = None

log = logging.getLogger("streamdock")

VID, PID = 0x5548, 0x1023
OUT_SIZE = 1024
IN_SIZE = 512
KEEPALIVE_S = 10  # device stops the connection after a 15 s period with none

KEY_SIZE = (112, 112)
BAR_SIZE = (176, 112)
SCREEN_SIZE = (800, 480)
MAX_SLOT_IMAGE = 58_000  # 58 187 B showed, 60 969 B didn't

# Physical key 1-10 -> image slot. Input codes are already 1-10 in this order.
KEY_SLOT = {k: 10 + k for k in range(1, 6)} | {k: k for k in range(6, 11)}
BAR_SLOT = {1: 1, 2: 2, 3: 3, 4: 4}

# Upright top-left corner of each surface on the 800x480 panel behind them.
KEY_POS = {k: ([6, 176, 346, 514, 682][(k - 1) % 5], 8 if k <= 5 else 178)
           for k in range(1, 11)}
BAR_POS = {p: ([0, 203, 406, 609][p - 1], 358) for p in range(1, 5)}

KNOB_TURN = {0xA0: (1, -1), 0xA1: (1, +1), 0x50: (2, -1), 0x51: (2, +1),
             0x90: (3, -1), 0x91: (3, +1), 0x70: (4, -1), 0x71: (4, +1)}
KNOB_PUSH = {0x37: 1, 0x35: 2, 0x33: 3, 0x36: 4}
BAR_TAP = {0x40: 1, 0x41: 2, 0x42: 3, 0x43: 4}
SWIPE = {0x38: +1, 0x39: -1}  # +1 = left-to-right


# --- Events -----------------------------------------------------------------

@dataclass(frozen=True)
class KeyPress:
    key: int

@dataclass(frozen=True)
class KeyRelease:
    key: int

@dataclass(frozen=True)
class KnobTurn:
    knob: int
    delta: int  # -1 anticlockwise, +1 clockwise (one detent)

@dataclass(frozen=True)
class KnobPress:
    knob: int  # the device sends no release for knobs

@dataclass(frozen=True)
class TouchStart:
    x: int

@dataclass(frozen=True)
class TouchMove:
    x: int
    y: int

@dataclass(frozen=True)
class BarTap:
    panel: int
    x: int

@dataclass(frozen=True)
class Swipe:
    direction: int  # +1 left-to-right, -1 right-to-left

@dataclass(frozen=True)
class TouchEnd:
    """Finger lifted but the device didn't classify it as a tap or swipe."""

@dataclass(frozen=True)
class Connected:
    """Emitted by events() after a (re)connection once state is restored."""

@dataclass(frozen=True)
class Disconnected:
    pass

@dataclass(frozen=True)
class Unknown:
    raw: bytes


def decode(report: bytes):
    """Decode one 512-byte input report. Returns an event, or None for acks."""
    if len(report) < 11 or report[0:3] != b"ACK":
        return Unknown(bytes(report[:16]))
    if len(report) >= 14 and report[4:7] == b"ARX":
        return TouchMove(int.from_bytes(report[10:12], "big"),
                         int.from_bytes(report[12:14], "big"))
    if report[5:7] != b"OK":
        return Unknown(bytes(report[:16]))
    code, state = report[9], report[10]
    x = int.from_bytes(report[11:13], "big")
    if code == 0xFF:
        return None
    if 1 <= code <= 10:
        return KeyPress(code) if state else KeyRelease(code)
    if code in KNOB_TURN:
        return KnobTurn(*KNOB_TURN[code])
    if code in KNOB_PUSH:
        return KnobPress(KNOB_PUSH[code])
    if code == 0x00 and state == 1:
        return TouchStart(x)
    if code in BAR_TAP:
        return BarTap(BAR_TAP[code], x)
    if code in SWIPE:
        return Swipe(SWIPE[code])
    if code == 0xB2:
        return TouchEnd()
    return Unknown(bytes(report[:16]))


# --- Commands ---------------------------------------------------------------

def _cmd(op: bytes, args: bytes = b"") -> bytes:
    return (b"\x00CRT\x00\x00" + op + args).ljust(OUT_SIZE + 1, b"\x00")


def _rgb(color) -> tuple[int, int, int]:
    if isinstance(color, str):
        if Image is None:
            raise RuntimeError("named colours need Pillow")
        return ImageColor.getrgb(color)[:3]
    r, g, b = color
    return int(r), int(g), int(b)


def find_device() -> str | None:
    """Path of the vendor hidraw node (USB interface 0), or None."""
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            uevent = open(os.path.join(path, "device/uevent")).read()
        except OSError:
            continue
        if f"{VID:08X}:{PID:08X}" in uevent.upper() and "/input0" in uevent:
            return "/dev/" + os.path.basename(path)
    return None


# --- Images -----------------------------------------------------------------

def _font(size: int):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/System/Library/Fonts/Supplemental/Arial Bold.ttf"):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def render_tile(size, text="", bg="black", fg="white", image=None, border=None):
    """Draw a tile: a fill colour, an optional picture, centred auto-fit text,
    and an optional coloured border (handy for showing a toggle is on)."""
    if Image is None:
        raise RuntimeError("drawing needs Pillow: apt install python3-pil")
    w, h = size
    tile = Image.new("RGB", size, bg)
    if image is not None:
        pic = image if isinstance(image, Image.Image) else Image.open(image)
        pic = pic.convert("RGBA")
        pic.thumbnail(size)
        tile.paste(pic, ((w - pic.width) // 2, (h - pic.height) // 2), pic)
    draw = ImageDraw.Draw(tile)
    if text:
        pad = 8
        for fsize in range(40, 9, -2):
            font = _font(fsize)
            box = draw.multiline_textbbox((0, 0), text, font=font, align="center")
            if box[2] - box[0] <= w - 2 * pad and box[3] - box[1] <= h - 2 * pad:
                break
        tw, th = box[2] - box[0], box[3] - box[1]
        draw.multiline_text(((w - tw) / 2 - box[0], (h - th) / 2 - box[1]), text,
                            font=font, fill=fg, align="center",
                            stroke_width=2 if image is not None else 0,
                            stroke_fill="black")
    if border:
        draw.rectangle([0, 0, w - 1, h - 1], outline=border, width=6)
    return tile


def encode(img, size=None, limit=MAX_SLOT_IMAGE) -> bytes:
    """Resize, rotate 180 degrees (the panel is mounted upside down) and JPEG it."""
    if not isinstance(img, Image.Image):
        img = Image.open(img)
    img = img.convert("RGB")
    if size and img.size != size:
        img = img.resize(size)
    img = img.rotate(180)
    for quality in (90, 80, 70, 60, 45, 30):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, subsampling=0)
        if limit is None or buf.tell() <= limit:
            return buf.getvalue()
    return buf.getvalue()


# --- Device -----------------------------------------------------------------

class N4Pro:
    def __init__(self, path: str | None = None, brightness: int = 100,
                 vibration: bool | None = None):
        self._path = path
        self._fd = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._ka_thread = None
        # Everything drawn, so it can be replayed after a reconnect.
        self._brightness = brightness
        self._knob_colors = [(0, 0, 0)] * 4
        self._knob_brightness = 100
        self._vibration = vibration
        self._slots: dict[int, bytes] = {}
        self._background: bytes | None = None

    # -- connection --

    def open(self, wait: bool = False):
        while True:
            path = self._path or find_device()
            if path:
                try:
                    self._fd = os.open(path, os.O_RDWR)
                    break
                except OSError as e:
                    if not wait:
                        raise
                    log.debug("open %s: %s", path, e)
            elif not wait:
                raise FileNotFoundError("StreamDock N4 Pro not found")
            if self._stop.wait(1):
                raise ConnectionAbortedError
        log.info("opened %s (firmware %s)", path, self.firmware())
        self._start()
        if self._ka_thread is None:
            self._ka_thread = threading.Thread(target=self._keepalive, daemon=True)
            self._ka_thread.start()
        return self

    def close(self, blank: bool = True):
        """Stop. With blank=True the screens and knob lights go dark (DC + HAN);
        otherwise the device shows its logo once it notices no host (~35 s)."""
        self._stop.set()
        with self._lock:
            if self._fd is not None:
                try:
                    if blank:
                        self._write(_cmd(b"CLE", b"\x00\x00DC"))
                        self._write(_cmd(b"HAN"))
                except OSError:
                    pass
                os.close(self._fd)
                self._fd = None

    def __enter__(self):
        return self.open(wait=True)

    def __exit__(self, *exc):
        self.close()

    def firmware(self) -> str:
        buf = bytearray(256)
        buf[0] = 0x01
        ioc = (3 << 30) | (len(buf) << 16) | (ord("H") << 8) | 0x07  # HIDIOCGFEATURE
        import fcntl
        n = fcntl.ioctl(self._fd, ioc, buf)
        return bytes(buf[:n]).split(b"\x00")[0].decode(errors="replace")

    def _write(self, data: bytes):
        with self._lock:
            if self._fd is None:
                raise OSError(errno.ENODEV, "device not open")
            os.write(self._fd, data)

    def _send(self, op: bytes, args: bytes = b""):
        self._write(_cmd(op, args))

    def _start(self):
        """Start sequence, then replay all state. Never send STP before DIS."""
        with self._lock:
            self._send(b"DIS")
            self._send(b"LIG", bytes([0, 0, self._brightness]))
            self._send(b"CLE", b"\x00\x00\x00\xff")
            self._send(b"STP")
            if self._vibration is not None:
                self._send_config()
            self._send(b"SETLB", b"".join(bytes(c) for c in self._knob_colors))
            self._send(b"LBLIG", bytes([self._knob_brightness]))
            if self._background:
                self._send_background(self._background)
            for slot, data in self._slots.items():
                self._send_image(slot, data)
            self._send(b"STP")

    def _keepalive(self):
        while not self._stop.wait(KEEPALIVE_S):
            try:
                self._send(b"CONNECT")
            except OSError:
                pass  # events() notices and reconnects

    # -- display --

    def set_brightness(self, percent: int):
        """Screen brightness. Only 15-100 make a difference; 0 does not turn it off."""
        self._brightness = max(0, min(100, int(percent)))
        self._send(b"LIG", bytes([0, 0, self._brightness]))

    def _send_image(self, slot: int, data: bytes):
        with self._lock:
            self._send(b"BAT", len(data).to_bytes(4, "big") + bytes([slot]))
            for i in range(0, len(data), OUT_SIZE):
                self._write(b"\x00" + data[i:i + OUT_SIZE].ljust(OUT_SIZE, b"\x00"))

    def _set_slot(self, slot: int, size, image, text, bg, fg, border, commit):
        if image is None and not text and bg is None:
            self._slots.pop(slot, None)
            self._send(b"CLE", bytes([0, 0, 0, slot]))
        else:
            if isinstance(image, (bytes, bytearray)):  # pre-encoded JPEG/PNG
                data = bytes(image)
            elif image is not None and not text and bg is None and border is None:
                data = encode(image, size)
            else:
                data = encode(render_tile(size, text, bg or "black", fg, image, border))
            self._slots[slot] = data
            self._send_image(slot, data)
        if commit:
            self.commit()

    def set_key(self, key: int, text: str = "", bg=None, fg="white", image=None,
                border=None, commit: bool = True):
        """Draw key 1-10. Give any of: text, a background colour, an image
        (PIL Image, path, or encoded bytes), a border colour. No arguments clears it."""
        self._set_slot(KEY_SLOT[key], KEY_SIZE, image, text, bg, fg, border, commit)

    def set_bar(self, panel: int, text: str = "", bg=None, fg="white", image=None,
                border=None, commit: bool = True):
        """Draw touch-bar panel 1-4 (176x112, above knob N)."""
        self._set_slot(BAR_SLOT[panel], BAR_SIZE, image, text, bg, fg, border, commit)

    def clear(self):
        """Clear all keys and bar panels (the background stays)."""
        self._slots.clear()
        self._send(b"CLE", b"\x00\x00\x00\xff")
        self.commit()

    def _send_background(self, data: bytes, x=0, y=0, w=800, h=480):
        with self._lock:
            self._send(b"BGPIC", len(data).to_bytes(4, "big") +
                       b"".join(v.to_bytes(2, "big") for v in (x, y, w, h)) + b"\x00\x00")
            for i in range(0, len(data), OUT_SIZE):
                self._write(b"\x00" + data[i:i + OUT_SIZE].ljust(OUT_SIZE, b"\x00"))

    def set_background(self, image, commit: bool = True):
        """Full 800x480 image behind the keys and touch bar (shows around and,
        for transparent PNG tiles, through them). None removes it."""
        if image is None:
            self._background = None
            self._send(b"BGCLE", b"\x03")
        else:
            if Image is not None and not isinstance(image, (bytes, bytearray)) \
                    and isinstance(image, str) and not os.path.exists(image):
                image = Image.new("RGB", SCREEN_SIZE, image)  # a colour name
            self._background = encode(image, SCREEN_SIZE, limit=None) \
                if not isinstance(image, (bytes, bytearray)) else bytes(image)
            self._send_background(self._background)
        if commit:
            self.commit()

    def commit(self):
        self._send(b"STP")

    # -- knob lights / config --

    def set_knob_colors(self, colors: Sequence):
        """Ring colour of each knob, left to right. All black = rainbow effect."""
        cols = [_rgb(c) for c in colors][:4]
        self._knob_colors = cols + [(0, 0, 0)] * (4 - len(cols))
        self._send(b"SETLB", b"".join(bytes(c) for c in self._knob_colors))

    def set_knob_color(self, knob: int, color):
        cols = list(self._knob_colors)
        cols[knob - 1] = _rgb(color)
        self.set_knob_colors(cols)

    def set_knob_brightness(self, percent: int):
        self._knob_brightness = max(0, min(100, int(percent)))
        self._send(b"LBLIG", bytes([self._knob_brightness]))

    def _send_config(self):
        vib = 0x11 if self._vibration else 0xFF
        # Bytes as sent by the vendor app (via mirajazz); only byte 3 is understood.
        self._send(b"QUCMD", bytes([0x1F, 0x11, 0x00, vib, 0x00, 0x11]))

    def set_vibration(self, enabled: bool):
        """Haptic buzz on key press. The device remembers this across power cycles."""
        self._vibration = bool(enabled)
        self._send_config()

    def sleep(self):
        """Screens and knob lights off; images are kept. Wake with wake()."""
        self._send(b"HAN")

    def wake(self):
        self._send(b"DIS")  # restores knob lights
        self._send(b"LIG", bytes([0, 0, self._brightness]))

    # -- input --

    def read(self, timeout: float | None = None):
        """One decoded event (or None on timeout/ack). Raises OSError on disconnect."""
        r, _, _ = select.select([self._fd], [], [], timeout)
        if not r:
            return None
        data = os.read(self._fd, IN_SIZE)
        if not data:
            raise OSError(errno.ENODEV, "device gone")
        return decode(data)

    def events(self, reconnect: bool = True) -> Iterator:
        """Yield events forever. Handles reconnection when reconnect=True."""
        yield Connected()
        while not self._stop.is_set():
            try:
                ev = self.read(0.5)
            except OSError as e:
                if not reconnect or self._stop.is_set():
                    raise
                log.warning("device lost (%s); waiting for it to come back", e)
                with self._lock:
                    try:
                        os.close(self._fd)
                    except OSError:
                        pass
                    self._fd = None
                yield Disconnected()
                time.sleep(1)
                try:
                    self.open(wait=True)
                except ConnectionAbortedError:
                    return
                yield Connected()
                continue
            if ev is not None:
                yield ev


if __name__ == "__main__":
    # Quick test: number every key, colour the knobs, print input.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    with N4Pro() as deck:
        for k in range(1, 11):
            deck.set_key(k, str(k), bg=f"hsv({k * 36},80%,50%)", commit=False)
        for p in range(1, 5):
            deck.set_bar(p, f"Knob {p}", bg="#222", commit=False)
        deck.commit()
        deck.set_knob_colors(["red", "lime", "blue", "white"])
        try:
            for ev in deck.events():
                print(ev, flush=True)
        except KeyboardInterrupt:
            pass
