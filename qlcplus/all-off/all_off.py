#!/usr/bin/env python3
"""Make the console's "All off" button reset the console, not just stop functions.

QLC+'s stop-all button only stops functions: sliders, speed dials and the XY
pad keep their values, the Simple Desk keeps overriding channels, and LTP
channels (wheels, positions) hold their last value. QLC+ doesn't tell web
clients when stop-all is pressed (from the web console, stream deck or
NSPanel), so this keeps the "All off sentinel" scene running and watches it:
only stop-all stops it. When it stops, this:

  * puts every slider, speed dial and XY pad back to its value in the
    workspace file (monitored sliders, which take over their channels only when
    moved, are released instead),
  * clears the Simple Desk,
  * runs "All off defaults" for a moment, for LTP channels no widget owns,
  * restarts the sentinel.
"""
import asyncio
import logging
import os
import urllib.request
import xml.etree.ElementTree as ET

import websockets

QLC_WS = "ws://127.0.0.1:9999/qlcplusWS"
WORKSPACE = os.path.expanduser("~/qlcplus/rogues-gallery.qxw")
SENTINEL, DEFAULTS = "All off sentinel", "All off defaults"
UNIVERSES = (1, 2)  # Simple Desk universes to clear (1-based)
SPEED_ONE = 6  # VCSpeedDial::One, the dial's 1x multiplier
POLL_S = 0.25
DEFAULTS_HOLD_S = 0.3  # a few engine ticks

log = logging.getLogger("all-off")
NS = "{http://www.qlcplus.org/Workspace}"


def widget_defaults(path):
    """[(caption, command)] that put each widget back to its saved value."""
    root = ET.parse(path).getroot()
    out = []
    for el in root.iter():
        tag, caption = el.tag.replace(NS, ""), el.get("Caption")
        if caption is None:
            continue
        if tag == "Slider":
            mode, level = el.find(NS + "SliderMode"), el.find(NS + "Level")
            if mode.get("Monitor") == "true":
                out.append((caption, "SLIDER_OVERRIDE|0"))
            else:
                out.append((caption, level.get("Value")))
        elif tag == "SpeedDial":
            out.append((caption, f"SPEED_FACTOR|{SPEED_ONE}"))
            out.append((caption, f"SPEED_TIME|{el.find(NS + 'Time').text}"))
        elif tag == "XYPad":
            x, y = el.find(NS + "Pan").get("Position"), el.find(NS + "Tilt").get("Position")
            out.append((caption, f"XYPAD|{float(x):.2f}|{float(y):.2f}"))
    return out


class Qlc:
    def __init__(self, ws):
        self.ws = ws

    async def api(self, cmd):
        await self.ws.send("QLC+API|" + cmd)
        name = cmd.split("|")[0]
        while True:  # skip widget pushes and other replies
            msg = await asyncio.wait_for(self.ws.recv(), 5)
            if msg.startswith(f"QLC+API|{name}|"):
                return msg.split("|")[2:]

    async def names(self, cmd):
        f = await self.api(cmd)
        return {f[i + 1].replace("\n", " "): int(f[i]) for i in range(0, len(f) - 1, 2)}


async def reset(q, functions):
    widgets = await q.names("getWidgetsList")
    for caption, cmd in widget_defaults(WORKSPACE):
        wid = widgets.get(caption.replace("\n", " "))
        if wid is None:
            log.warning("widget %r not on the console", caption)
            continue
        await q.ws.send(f"{wid}|{cmd}")
    for u in UNIVERSES:  # its reply is a getChannelsValues, which api() skips
        await q.ws.send(f"QLC+API|sdResetUniverse|{u}")
    if DEFAULTS in functions:
        await q.ws.send(f"QLC+API|setFunctionStatus|{functions[DEFAULTS]}|1")
        await asyncio.sleep(DEFAULTS_HOLD_S)
        await q.ws.send(f"QLC+API|setFunctionStatus|{functions[DEFAULTS]}|0")


async def watch():
    async with websockets.connect(QLC_WS, open_timeout=10, max_size=None) as ws:
        # Widget commands need the web console's page loaded once since QLC+ started.
        await asyncio.to_thread(lambda: urllib.request.urlopen(
            QLC_WS.replace("ws://", "http://").rsplit("/", 1)[0] + "/vc.json", timeout=10).read())
        q = Qlc(ws)
        functions = await q.names("getFunctionsList")
        if SENTINEL not in functions:
            log.error("%r is not in the workspace; regenerate it", SENTINEL)
            await asyncio.sleep(60)
            return
        sid = functions[SENTINEL]
        log.info("connected to QLC+, watching %r", SENTINEL)
        # On (re)connect just start it: QLC+ has only just loaded, or this
        # service restarted, and neither is an All off.
        await ws.send(f"QLC+API|setFunctionStatus|{sid}|1")
        while True:
            await asyncio.sleep(POLL_S)
            if (await q.api(f"getFunctionStatus|{sid}"))[0] == "Stopped":
                log.info("All off: resetting the console")
                await reset(q, functions)
                await ws.send(f"QLC+API|setFunctionStatus|{sid}|1")


async def main():
    while True:
        try:
            await watch()
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
            log.warning("QLC+ connection lost (%s); retrying", e)
        await asyncio.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    asyncio.run(main())
