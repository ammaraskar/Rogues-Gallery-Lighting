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

Requires: pip install sacn
"""

import argparse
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

# How the UB5 lays out its output: 5 channels per zone (R, G, B, W, Y),
# zone 1 starting at UB5_START. Confirm with --monitor.
UB5_START = 1
UB5_ZONE_ROLES = ("r", "g", "b", "w", "y")

# Your fixtures. "address" is the fixture's DMX start address.
# "map" sends a UB5 role to a fixture channel offset (1 = the fixture's first channel).
# "fixed" holds channels that need a constant value (master dimmer full, strobe off, etc.).
# EDIT THESE to match your fixtures' 8-channel mode from their manual.
FIXTURES = [
    {
        "name": "Light 1",
        "zone": 1,
        "address": 1,
        "map":   {"r": 2, "g": 3, "b": 4, "w": 5, "y": 6},
        "fixed": {1: 255, 7: 0, 8: 0},   # ch1 dimmer = full, ch7 strobe off, ch8 mode/macro off
    },
    {
        "name": "Light 2",
        "zone": 2,
        "address": 9,
        "map":   {"r": 2, "g": 3, "b": 4, "w": 5, "y": 6},
        "fixed": {1: 255, 7: 0, 8: 0},
    },
]

# ------------------------------------------------------------------ logic ---


def zone_values(dmx, zone):
    """Return {role: value} for a UB5 zone from a 512-slot tuple."""
    base = UB5_START - 1 + (zone - 1) * len(UB5_ZONE_ROLES)
    return {role: dmx[base + i] for i, role in enumerate(UB5_ZONE_ROLES)}


def build_frame(ub5_dmx):
    """Translate a UB5 frame into the house-universe frame."""
    out = [0] * 512
    for fx in FIXTURES:
        start = fx["address"] - 1
        for offset, value in fx.get("fixed", {}).items():
            out[start + offset - 1] = value
        vals = zone_values(ub5_dmx, fx["zone"])
        for role, offset in fx["map"].items():
            out[start + offset - 1] = vals[role]
    return tuple(out)


def validate():
    used = {}
    for fx in FIXTURES:
        for offset in list(fx["map"].values()) + list(fx.get("fixed", {}).keys()):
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


def run_bridge(receiver):
    validate()
    sender = sacn.sACNsender(
        bind_address=BIND_IP,
        bind_port=5569,          # the receiver already holds 5568 on this machine
        source_name=SOURCE_NAME,
        fps=30,
    )
    sender.start()
    sender.activate_output(HOUSE_UNIVERSE)
    sender[HOUSE_UNIVERSE].multicast = True
    sender[HOUSE_UNIVERSE].priority = PRIORITY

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
    parser.add_argument("--monitor", action="store_true", help="print raw UB5 data instead of bridging")
    args = parser.parse_args()

    receiver = sacn.sACNreceiver(bind_address=BIND_IP)
    receiver.start()
    receiver.join_multicast(UB5_UNIVERSE)

    sender = None
    if args.monitor:
        run_monitor(receiver)
    else:
        sender = run_bridge(receiver)

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        time.sleep(0.5)

    receiver.stop()
    if sender:
        sender.stop()


if __name__ == "__main__":
    main()
