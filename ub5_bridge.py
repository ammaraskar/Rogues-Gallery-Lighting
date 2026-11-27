#!/usr/bin/env python3
"""
UB5 -> fixture bridge (sACN / E1.31).

Listens to the raw LTech UB5 output (CR041R Port B, set to sACN IN on UB5_UNIVERSE),
remaps each UB5 zone's R/G/B/W/Y values onto your fixtures' real channel layout,
and sends the result on HOUSE_UNIVERSE, where CR041R Port A (sACN OUT) merges it
with your console.

Usage:
    python3 ub5_bridge.py            # run the bridge
    python3 ub5_bridge.py --monitor  # print what the UB5 sends, to verify zones/addresses
    python3 ub5_bridge.py --test     # step every fixture through R/G/B/W/Y (no UB5 needed)

    On Windows, add --bind <this PC's wired IP>; multicast won't work without it.

Requires: pip install sacn
"""

import argparse
import platform
import signal
import sys
import threading
import time

import sacn

# ---------------------------------------------------------------- settings ---

UB5_UNIVERSE = 2        # CR041R Port B (DMX IN -> sACN) universe
HOUSE_UNIVERSE = 1      # CR041R Port A (sACN -> DMX OUT) universe
PRIORITY = 100          # sACN priority for the bridge's output (default is 100)
SOURCE_NAME = "UB5 Bridge"
BIND_IP = "0.0.0.0"     # set to the Pi's wired IP if it has more than one interface
HOUSE_DEST = None       # None = multicast; or the CR041R's IP to send unicast (e.g. "192.168.1.80")

# How the UB5 lays out its output: 5 channels per zone (R, G, B, W, Y),
# zone 1 starting at UB5_START. Confirm with --monitor.
UB5_START = 1
UB5_ZONE_ROLES = ("r", "g", "b", "w", "y")

# Fixture profiles. "map" sends a UB5 role to one or more fixture channel offsets
# (1 = the fixture's first channel). "fixed" holds channels that need a constant value.
# The UB5's Y (yellow/warm) role is dropped: these fixtures are RGBW only.

# Betopper LPC120 120W RGBW par, 8-channel mode.
#   1 dimmer, 2 R, 3 G, 4 B, 5 W, 6 strobe, 7 effect (0-10 = DMX), 8 effect parameter
PAR_8CH = {
    "map":   {"r": 2, "g": 3, "b": 4, "w": 5},
    "fixed": {1: 255, 6: 0, 7: 0, 8: 0},
}

# Betopper 8x3W RGBW spider moving head, 13-channel mode.
#   1 tilt row 1, 2 tilt row 2, 3 dimmer, 4 strobe (0-9 off), 5-8 R G B W (row 1),
#   9-12 W B G R (row 2, reversed), 13 reset/sound (200-249 reset, 250+ sound) -> keep 0
SPIDER_13CH = {
    "map":   {"r": (5, 12), "g": (6, 11), "b": (7, 10), "w": (8, 9)},
    "fixed": {1: 128, 2: 128, 3: 255, 4: 0, 13: 0},   # both rows tilted to ~mid (128 ≈ 67°)
}

FIXTURES = [
    {"name": "PAR 1",    "zone": 1, "address": 1,  **PAR_8CH},
    {"name": "PAR 2",    "zone": 2, "address": 9,  **PAR_8CH},
    {"name": "Spider 1", "zone": 3, "address": 17, **SPIDER_13CH},
    {"name": "Spider 2", "zone": 4, "address": 30, **SPIDER_13CH},
]

# ------------------------------------------------------------------ logic ---


def zone_values(dmx, zone):
    """Return {role: value} for a UB5 zone from a 512-slot tuple."""
    base = UB5_START - 1 + (zone - 1) * len(UB5_ZONE_ROLES)
    return {role: dmx[base + i] for i, role in enumerate(UB5_ZONE_ROLES)}


def offsets(target):
    """A map target may be a single channel offset or a tuple of them."""
    return target if isinstance(target, (tuple, list)) else (target,)


def build_frame(ub5_dmx):
    """Translate a UB5 frame into the house-universe frame."""
    out = [0] * 512
    for fx in FIXTURES:
        start = fx["address"] - 1
        for offset, value in fx.get("fixed", {}).items():
            out[start + offset - 1] = value
        vals = zone_values(ub5_dmx, fx["zone"])
        for role, target in fx["map"].items():
            for offset in offsets(target):
                out[start + offset - 1] = vals[role]
    return tuple(out)


def validate():
    used = {}
    for fx in FIXTURES:
        mapped = [o for t in fx["map"].values() for o in offsets(t)]
        for offset in mapped + list(fx.get("fixed", {}).keys()):
            ch = fx["address"] + offset - 1
            if not 1 <= ch <= 512:
                sys.exit(f"{fx['name']}: channel {ch} is outside 1-512")
            if ch in used and used[ch] != fx["name"]:
                sys.exit(f"Channel {ch} is used by both {used[ch]} and {fx['name']}")
            used[ch] = fx["name"]
        for role in fx["map"]:
            if role not in UB5_ZONE_ROLES:
                sys.exit(f"{fx['name']}: unknown role '{role}'")


def run_monitor(receiver):
    last = [None]

    @receiver.listen_on("universe", universe=UB5_UNIVERSE)
    def _on_packet(packet):
        dmx = packet.dmxData
        if dmx == last[0]:
            return
        last[0] = dmx
        nonzero = {i + 1: v for i, v in enumerate(dmx) if v}
        print(f"[{packet.sourceName}] {len(nonzero)} non-zero:", nonzero or "-")

    print(f"Monitoring sACN universe {UB5_UNIVERSE}. Touch the UB5. Ctrl+C to quit.")


def make_sender(bind_ip, dest=None):
    sender = sacn.sACNsender(
        bind_address=bind_ip,
        bind_port=5569,          # the receiver already holds 5568 on this machine
        source_name=SOURCE_NAME,
        fps=30,
    )
    sender.start()
    sender.activate_output(HOUSE_UNIVERSE)
    sender[HOUSE_UNIVERSE].multicast = dest is None
    if dest:
        sender[HOUSE_UNIVERSE].destination = dest
    sender[HOUSE_UNIVERSE].priority = PRIORITY
    print(f"Sending universe {HOUSE_UNIVERSE} via {dest or 'multicast'}.")
    return sender


TEST_STEPS = [
    ("off", ()),
    ("red", ("r",)),
    ("green", ("g",)),
    ("blue", ("b",)),
    ("white", ("w",)),
    ("everything full", UB5_ZONE_ROLES),
]


def run_test(bind_ip, dest, stop, hold=3.0):
    """Fake a UB5 frame per step and send it through the normal mapping."""
    validate()
    sender = make_sender(bind_ip, dest)
    zones = sorted({fx["zone"] for fx in FIXTURES})
    print(f"Test pattern on sACN universe {HOUSE_UNIVERSE}, {hold:.0f}s per step. Ctrl+C to quit.")
    while not stop.is_set():
        for label, roles in TEST_STEPS:
            fake = [0] * 512
            for zone in zones:
                base = UB5_START - 1 + (zone - 1) * len(UB5_ZONE_ROLES)
                for role in roles:
                    fake[base + UB5_ZONE_ROLES.index(role)] = 255
            frame = build_frame(fake)
            sender[HOUSE_UNIVERSE].dmx_data = frame
            nonzero = {i + 1: v for i, v in enumerate(frame) if v}
            print(f"  {label:<16} -> {nonzero}")
            if stop.wait(hold):
                break
    return sender


def run_bridge(receiver, bind_ip, dest):
    validate()
    sender = make_sender(bind_ip, dest)

    # Start dark-but-ready: fixed channels set, colours at 0.
    sender[HOUSE_UNIVERSE].dmx_data = build_frame((0,) * 512)
    lock = threading.Lock()

    @receiver.listen_on("universe", universe=UB5_UNIVERSE)
    def _on_packet(packet):
        frame = build_frame(packet.dmxData)
        with lock:
            if sender[HOUSE_UNIVERSE].dmx_data != frame:
                sender[HOUSE_UNIVERSE].dmx_data = frame

    @receiver.listen_on("availability")
    def _on_availability(universe, changed):
        # On timeout we keep sending the last look (hold), so the lights don't drop out.
        print(f"UB5 universe {universe}: {changed}")

    print(f"Bridging sACN {UB5_UNIVERSE} -> {HOUSE_UNIVERSE} at priority {PRIORITY}.")
    return sender


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--monitor", action="store_true", help="print raw UB5 data instead of bridging")
    mode.add_argument("--test", action="store_true", help="send a colour test pattern to the house universe")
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

    if args.test:
        run_test(args.bind, args.dest, stop).stop()
        return

    receiver = sacn.sACNreceiver(bind_address=args.bind)
    receiver.start()
    receiver.join_multicast(UB5_UNIVERSE)

    sender = None
    if args.monitor:
        run_monitor(receiver)
    else:
        sender = run_bridge(receiver, args.bind, args.dest)

    while not stop.is_set():
        time.sleep(0.5)

    receiver.stop()
    if sender:
        sender.stop()


if __name__ == "__main__":
    main()
