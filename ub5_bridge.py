#!/usr/bin/env python3
"""
Rogue's Gallery house-lights controller (sACN / E1.31).

Anyone can run the room from the LTECH UB5 wall panel. Its scene keys (A-D, bottom row) pick a preset:

    Key A   House lights, bright   PARs warm white, spiders off
    Key B   House lights, medium
    Key C   House lights, dim
    Key D   Stage show             PARs colour-cycle, spiders sweep and chase
    Off     Blackout

How it works: CR041R Port B turns the panel's DMX into sACN universe UB5_UNIVERSE.
The panel doesn't report key presses. It sends the colours of the scene stored on
each key, so this script recognises a key by those colours. Each key must hold a
different scene. Run --learn once to record them. The script then renders the
matching preset on HOUSE_UNIVERSE, which CR041R Port A sends out to the fixtures.
Turning the colour wheel or changing zones is ignored: the current preset stays on.

Usage (on Windows, --bind is required; --dest sends unicast to the node):
    uv run ub5_bridge.py --bind IP [--dest NODE_IP]              run the controller
    uv run ub5_bridge.py --bind IP --learn                       record scene keys A-D
    uv run ub5_bridge.py --bind IP [--dest NODE_IP] --preset N   show preset N (0 = off), no UB5 needed
    uv run ub5_bridge.py --bind IP --monitor                     print what the UB5 sends
"""

import argparse
import colorsys
import json
import math
import platform
import signal
import sys
import threading
import time
from pathlib import Path

import sacn

# ---------------------------------------------------------------- settings ---

UB5_UNIVERSE = 2        # CR041R Port B (DMX IN -> sACN) universe
HOUSE_UNIVERSE = 1      # CR041R Port A (sACN -> DMX OUT) universe
PRIORITY = 100          # sACN priority for our output (default is 100)
SOURCE_NAME = "Rogues House Lights"
BIND_IP = "0.0.0.0"     # set to the Pi's wired IP if it has more than one interface
HOUSE_DEST = None       # None = multicast; or the CR041R's IP for unicast (e.g. "192.168.1.80")
FPS = 30                # output frame rate (the show preset animates)

# Scene-key recognition. The UB5 repeats one 4-zone x 5-channel block across the
# universe, so comparing the first 20 channels is enough.
SIGNATURES_FILE = Path(__file__).with_name("ub5_presets.json")
SIGNATURE_CHANNELS = 20
MATCH_TOLERANCE = 3     # per-channel slack when matching a learned scene
SETTLE_SECONDS = 0.5    # the panel fades between scenes; wait for it to stop changing

# Fixture start addresses (see README for the channel tables).
PARS = [1, 9]           # Betopper LPC120, 8-ch: dimmer R G B W strobe effect effect-param
SPIDERS = [17, 30]      # Betopper LM30A, 13-ch: tilt1 tilt2 dimmer strobe R1 G1 B1 W1 W2 B2 G2 R2 special

PAR_CRI_EFFECT = 30     # ch7 11-50 = High CRI mode
PAR_WARM_CT = 18        # ch8 0-36 = colour temperature 1 (the warm end)
SPIDER_PARK_TILT = 128  # where spiders rest when not in use (~67°)

KEY_NAMES = {1: "A", 2: "B", 3: "C", 4: "D"}   # UB5 scene key for each preset
HOUSE_LEVELS = {1: 255, 2: 140, 3: 50}   # PAR master dimmer for presets 1-3 (keys A-C)
SHOW_BPM = 120          # spider colour chase / blink tempo
SHOW_SWEEP_SECONDS = 4  # one full tilt sweep of the spiders
SHOW_HUE_SECONDS = 12   # one full trip round the colour wheel for the PARs

# ---------------------------------------------------------------- fixtures ---


def blank():
    return [0] * 512


def put(frame, address, offset, value):
    """Set a fixture channel (offset 1 = the fixture's first channel)."""
    frame[address + offset - 2] = max(0, min(255, int(round(value))))


def par_warm(frame, address, level):
    put(frame, address, 1, level)
    put(frame, address, 7, PAR_CRI_EFFECT)
    put(frame, address, 8, PAR_WARM_CT)


def par_rgbw(frame, address, r, g, b, w=0, dimmer=255):
    for offset, value in ((1, dimmer), (2, r), (3, g), (4, b), (5, w)):
        put(frame, address, offset, value)
    # ch6 strobe, ch7 effect (0 = DMX), ch8 effect param stay 0


def spider(frame, address, tilt1=SPIDER_PARK_TILT, tilt2=SPIDER_PARK_TILT, dimmer=0,
           row1=(0, 0, 0, 0), row2=(0, 0, 0, 0)):
    """row1/row2 are (r, g, b, w). Row 2 is wired W B G R on ch 9-12."""
    put(frame, address, 1, tilt1)
    put(frame, address, 2, tilt2)
    put(frame, address, 3, dimmer)
    for offset, value in zip((5, 6, 7, 8), row1):
        put(frame, address, offset, value)
    for offset, value in zip((12, 11, 10, 9), row2):
        put(frame, address, offset, value)
    # ch4 strobe and ch13 special stay 0 (ch13 200+ would reset / enable sound mode)


# ----------------------------------------------------------------- presets ---


def preset_off(t):
    frame = blank()
    for address in SPIDERS:
        spider(frame, address)          # dark, parked
    return frame


def preset_house(level):
    def render(t):
        frame = preset_off(t)
        for address in PARS:
            par_warm(frame, address, level)
        return frame
    return render


def preset_show(t):
    frame = blank()
    beat = t * SHOW_BPM / 60

    # PARs: slow trip round the colour wheel, on opposite sides of it.
    for i, address in enumerate(PARS):
        r, g, b = colorsys.hsv_to_rgb((t / SHOW_HUE_SECONDS + i / len(PARS)) % 1, 1, 1)
        par_rgbw(frame, address, r * 255, g * 255, b * 255)

    # Spiders: the two rows sweep in opposite directions; each beat, a different
    # colour LED flashes on each row (on for the first half of the beat).
    sweep = math.sin(2 * math.pi * t / SHOW_SWEEP_SECONDS)
    flash = 255 if beat % 1 < 0.5 else 0
    for i, address in enumerate(SPIDERS):
        direction = 1 if i % 2 == 0 else -1
        step = int(beat) + i
        row1 = [0, 0, 0, 0]
        row2 = [0, 0, 0, 0]
        row1[step % 4] = flash
        row2[(step + 2) % 4] = flash
        spider(frame, address,
               tilt1=128 + 90 * sweep * direction,
               tilt2=128 - 90 * sweep * direction,
               dimmer=255, row1=row1, row2=row2)
    return frame


PRESETS = {
    0: ("Off", preset_off),
    1: ("House lights, bright", preset_house(HOUSE_LEVELS[1])),
    2: ("House lights, medium", preset_house(HOUSE_LEVELS[2])),
    3: ("House lights, dim", preset_house(HOUSE_LEVELS[3])),
    4: ("Stage show", preset_show),
}

# ------------------------------------------------------------- UB5 reading ---


class Settler:
    """Tracks the UB5's signature block and reports it once it has stopped changing.

    The sacn library only calls back when the data changes, so a panel holding a
    scene goes silent. Settling is therefore checked by polling settled(), not per packet.
    """

    def __init__(self):
        self._state = (None, 0.0)   # (block, time it last changed); swapped atomically

    def update(self, dmx, now):
        block = tuple(dmx[:SIGNATURE_CHANNELS])
        if block != self._state[0]:
            self._state = (block, now)

    def settled(self, now):
        block, since = self._state
        return block if block is not None and now - since >= SETTLE_SECONDS else None


def match(block, signatures):
    """Return the preset number for a settled block, or None if unrecognised."""
    if not any(block):
        return 0
    for preset, sig in signatures.items():
        if all(abs(a - b) <= MATCH_TOLERANCE for a, b in zip(block, sig)):
            return preset
    return None


def load_signatures():
    if not SIGNATURES_FILE.exists():
        print(f"WARNING: {SIGNATURES_FILE.name} not found; run --learn. Only 'off' is recognised.")
        return {}
    return {int(k): v for k, v in json.loads(SIGNATURES_FILE.read_text()).items()}


# ------------------------------------------------------------------- modes ---


def make_sender(bind_ip, dest=None):
    sender = sacn.sACNsender(
        bind_address=bind_ip,
        bind_port=5569,          # the receiver already holds 5568 on this machine
        source_name=SOURCE_NAME,
        fps=FPS,
    )
    sender.start()
    sender.activate_output(HOUSE_UNIVERSE)
    sender[HOUSE_UNIVERSE].multicast = dest is None
    if dest:
        sender[HOUSE_UNIVERSE].destination = dest
    sender[HOUSE_UNIVERSE].priority = PRIORITY
    print(f"Sending universe {HOUSE_UNIVERSE} via {dest or 'multicast'}.")
    return sender


def render_loop(sender, state, stop, on_tick=None):
    """Send the active preset at FPS until stopped. on_tick(now) runs before each frame."""
    while not stop.is_set():
        if on_tick:
            on_tick(time.monotonic())
        preset, since = state["preset"], state["since"]
        frame = tuple(PRESETS[preset][1](time.monotonic() - since))
        if sender[HOUSE_UNIVERSE].dmx_data != frame:
            sender[HOUSE_UNIVERSE].dmx_data = frame
        stop.wait(1 / FPS)


def run_controller(receiver, sender, stop):
    signatures = load_signatures()
    state = {"preset": 0, "since": time.monotonic()}
    settler = Settler()

    @receiver.listen_on("universe", universe=UB5_UNIVERSE)
    def _on_packet(packet):
        settler.update(packet.dmxData, time.monotonic())

    def check_panel(now):
        block = settler.settled(now)
        if block is None:
            return
        preset = match(block, signatures)
        if preset is not None and preset != state["preset"]:
            print(f"-> {preset}: {PRESETS[preset][0]}")
            state["preset"], state["since"] = preset, now

    @receiver.listen_on("availability")
    def _on_availability(universe, changed):
        # If the panel goes quiet we keep the current preset running.
        print(f"UB5 universe {universe}: {changed}")

    print(f"Controller running: UB5 on universe {UB5_UNIVERSE} -> lights on universe {HOUSE_UNIVERSE}. "
          f"Starting with: {PRESETS[0][0]}.")
    render_loop(sender, state, stop, on_tick=check_panel)


def run_learn(receiver, stop):
    learned = {}
    settler = Settler()
    last_reported = None

    @receiver.listen_on("universe", universe=UB5_UNIVERSE)
    def _on_packet(packet):
        settler.update(packet.dmxData, time.monotonic())

    # Whatever the panel shows right now isn't a key press: wait for it to change first.
    time.sleep(SETTLE_SECONDS * 2)
    last_reported = settler.settled(time.monotonic())
    print("Press scene keys A, B, C and D (bottom row) on the UB5, in order, pausing ~2 s after each.")

    while len(learned) < 4 and not stop.wait(0.1):
        block = settler.settled(time.monotonic())
        if block is None or block == last_reported:
            continue
        last_reported = block
        if not any(block):
            print("  (panel is off: ignored)")
            continue
        same = match(block, learned)
        if same:
            print(f"  same as key {KEY_NAMES[same]}: give each key a different scene in the LTECH app")
            continue
        key = len(learned) + 1
        learned[key] = list(block)
        print(f"  key {KEY_NAMES[key]} learned: {list(block)}")

    if len(learned) == 4:
        rows = ",\n".join(f'  "{key}": {json.dumps(block)}' for key, block in learned.items())
        SIGNATURES_FILE.write_text("{\n" + rows + "\n}\n")
        print(f"Saved {SIGNATURES_FILE.name}.")


def run_monitor(receiver, stop):
    last = [None]

    @receiver.listen_on("universe", universe=UB5_UNIVERSE)
    def _on_packet(packet):
        block = tuple(packet.dmxData[:SIGNATURE_CHANNELS])
        if block != last[0]:
            last[0] = block
            zones = [block[i:i + 5] for i in range(0, SIGNATURE_CHANNELS, 5)]
            print(f"[{packet.sourceName.strip()}] zones 1-4 (R G B W Y):", *zones)

    print(f"Monitoring sACN universe {UB5_UNIVERSE} (first 20 ch). Ctrl+C to quit.")
    while not stop.wait(0.5):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--learn", action="store_true", help="record what UB5 scene keys A-D send")
    mode.add_argument("--preset", type=int, choices=sorted(PRESETS), metavar="N",
                      help="show preset N (0 = off) without the UB5")
    mode.add_argument("--monitor", action="store_true", help="print what the UB5 sends")
    parser.add_argument("--bind", default=BIND_IP, metavar="IP",
                        help="local interface IP for sACN (required on Windows)")
    parser.add_argument("--dest", default=HOUSE_DEST, metavar="IP",
                        help="send the house universe unicast to this node IP instead of multicast")
    args = parser.parse_args()

    if platform.system() == "Windows" and args.bind == "0.0.0.0":
        sys.exit("On Windows, pass --bind <this PC's wired IP> (see `ipconfig`), "
                 "or sACN multicast won't be sent/received.")

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    if args.preset is not None:
        sender = make_sender(args.bind, args.dest)
        print(f"Showing preset {args.preset}: {PRESETS[args.preset][0]}. Ctrl+C to quit.")
        render_loop(sender, {"preset": args.preset, "since": time.monotonic()}, stop)
        sender.stop()
        return

    receiver = sacn.sACNreceiver(bind_address=args.bind)
    receiver.start()
    receiver.join_multicast(UB5_UNIVERSE)

    sender = None
    if args.learn:
        run_learn(receiver, stop)
    elif args.monitor:
        run_monitor(receiver, stop)
    else:
        sender = make_sender(args.bind, args.dest)
        run_controller(receiver, sender, stop)

    receiver.stop()
    if sender:
        sender.stop()


if __name__ == "__main__":
    main()
