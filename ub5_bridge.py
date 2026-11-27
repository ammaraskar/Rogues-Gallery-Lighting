#!/usr/bin/env python3
"""
Rogue's Gallery house-lights controller (sACN / E1.31).

Anyone can run the room from the LTECH UB5 wall panel. Its scene keys (A-D, bottom row) pick a preset:

    Key A   House lights, warm      PARs High CRI white, spiders off
    Key B   House lights, neutral
    Key C   House lights, cool
    Key D   Stage show              PARs colour-jump, spiders sweep and strobe
    Off     Blackout

How it works: CR041R Port B turns the panel's DMX into sACN universe UB5_UNIVERSE.
The panel doesn't report key presses. It sends the colours of the scene stored on
each key, so this script recognises a key by those colours. Each key must hold a
different scene. Run --learn once to record them. The script then renders the
matching preset on HOUSE_UNIVERSE, which CR041R Port A sends out to the fixtures.
In house mode (A-C), the colour wheel and the colour-temperature slider recolour the
PARs (PAR 1 follows zone 1, PAR 2 zone 2) once the panel settles. Pressing the scene
key again goes back to its preset white. The stage show and blackout ignore the
wheel and slider.

Usage (on Windows, --bind is required; --dest sends unicast to the node):
    uv run ub5_bridge.py --bind IP [--dest NODE_IP]              run the controller
    uv run ub5_bridge.py --bind IP --learn                       record scene keys A-D
    uv run ub5_bridge.py --bind IP [--dest NODE_IP] --preset N   show preset N (0 = off), no UB5 needed
    uv run ub5_bridge.py --bind IP --monitor                     print what the UB5 sends
"""

import argparse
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
SETTLE_SECONDS = 0.5    # wheel / slider changes count once the panel stops changing

# The panel fades linearly to a new scene over ~1-2 s. To react quickly we work out
# which scene it is heading for from the first part of the fade (zone 1 only).
PREDICT_CHANNELS = 5        # zone 1
FADE_START_SECONDS = 0.2    # the panel updates continuously while fading; a pause this
                            # long marks where the next fade starts from
PREDICT_MIN_PROGRESS = 0.15 # act once the fade is this far along
PREDICT_MAX_SPREAD = 0.1    # all channels must agree on the progress this closely
PREDICT_MIN_DIFF = 16       # channels that change less than this between scenes don't vote

# Fixture start addresses (see README for the channel tables).
PARS = [1, 9]           # Betopper LPC120, 8-ch: dimmer R G B W strobe effect effect-param
SPIDERS = [17, 30]      # Betopper LM30A, 13-ch: tilt1 tilt2 dimmer strobe R1 G1 B1 W1 W2 B2 G2 R2 special

# House whites use the PARs' High CRI mode: ch7 = PAR_CRI_EFFECT, ch8 picks one of 7
# colour temperatures (~37 values apart; step 1 = warmest). It always runs at full
# brightness: the master dimmer has no effect in this mode.
PAR_CRI_EFFECT = 30     # ch7 11-50 = High CRI mode
PAR_CT_STEPS = 7
PAR_CT_STEP_WIDTH = 37
SPIDER_PARK_TILT = 128  # where spiders rest when not in use (~67°)

# High CRI can't be dimmed, so when the slider turns a house white down we switch to
# an RGBW mix that imitates that colour-temperature step, scaled down.
# Index 0 = step 1 (warmest) ... 6 = step 7. Tune by eye with --compare.
PAR_CT_RGBW = [
    (255, 95, 0, 110),
    (213, 79, 3, 134),
    (170, 63, 5, 158),
    (128, 48, 8, 183),
    (85, 32, 10, 207),
    (43, 16, 13, 231),
    (0, 0, 15, 255),
]

# In house mode (keys A-C) each PAR follows one UB5 zone. Per zone the panel sends
# R G B (set by the colour wheel) and two whites, W and Y. The bottom slider moves
# the balance between W and Y (their total stays the same); we use it as brightness.
PAR_ZONES = {1: 1, 9: 2}       # PAR address -> UB5 zone
SLIDER_Y_IS_BRIGHT = True      # all-Y end of the slider = full (the scenes are stored there)
HOUSE_MIN_LEVEL = 0.03         # slider at the dim end: this fraction of full, not off

KEY_NAMES = {1: "A", 2: "B", 3: "C", 4: "D"}   # UB5 scene key for each preset
HOUSE_CT = {1: 1, 2: 4, 3: 7}   # High CRI colour-temperature step for presets 1-3 (keys A-C)
SHOW_BPM = 120          # spiders step to the next colour LED once per beat
SHOW_FLASH_HZ = 6       # spider flashes per second (on for half of each flash)
SHOW_SWEEP_SECONDS = 4  # one full tilt sweep of the spiders
SHOW_PAR_EFFECT = 125   # PAR ch7 101-150 = built-in "jump change of 16 colours"
SHOW_PAR_SPEED = 128    # PAR ch8 0-255 = jump speed, slow -> fast

# ---------------------------------------------------------------- fixtures ---


def blank():
    return [0] * 512


def put(frame, address, offset, value):
    """Set a fixture channel (offset 1 = the fixture's first channel)."""
    frame[address + offset - 2] = max(0, min(255, int(round(value))))


def par_rgbw(frame, address, r, g, b, w=0, level=255):
    """Direct RGBW control. Brightness scales the colour values themselves; the master
    dimmer (ch1) stays at full so we don't depend on which modes honour it."""
    k = level / 255
    # ch6 strobe off, ch7 effect 0 = direct DMX control, ch8 unused
    for offset, value in ((1, 255), (2, r * k), (3, g * k), (4, b * k), (5, w * k),
                          (6, 0), (7, 0), (8, 0)):
        put(frame, address, offset, value)


def par_cri(frame, address, step):
    """High CRI white at colour-temperature step 1 (warmest) .. PAR_CT_STEPS, full brightness."""
    step = max(1, min(PAR_CT_STEPS, step))
    ct = (step - 1) * PAR_CT_STEP_WIDTH + PAR_CT_STEP_WIDTH // 2
    for offset, value in ((1, 255), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0),
                          (7, PAR_CRI_EFFECT), (8, ct)):
        put(frame, address, offset, value)


def slider_level(w, y):
    """House brightness (HOUSE_MIN_LEVEL..1) from a zone's W/Y balance."""
    if w + y == 0:
        return 1.0
    position = (y if SLIDER_Y_IS_BRIGHT else w) / (w + y)
    return HOUSE_MIN_LEVEL + (1 - HOUSE_MIN_LEVEL) * position


def par_house(frame, address, ct_step, zone=None, base=None):
    """A PAR in house mode.

    zone: the UB5 zone now (r, g, b, w, y), or None for the plain preset white.
    base: the zone when the preset started; if the wheel has moved R/G/B away from
          it, show the wheel's colour. None = ignore the wheel (just after power-on).
    """
    if zone is None:
        par_cri(frame, address, ct_step)
        return
    r, g, b, w, y = zone
    level = slider_level(w, y)
    wheel = base is not None and any(abs(a - c) > MATCH_TOLERANCE for a, c in zip(zone[:3], base[:3]))
    if wheel:
        par_rgbw(frame, address, r, g, b, 0, level=255 * level)
    elif level >= 0.999:
        par_cri(frame, address, ct_step)            # full brightness: the real thing
    else:
        par_rgbw(frame, address, *PAR_CT_RGBW[ct_step - 1], level=255 * level)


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


# Each preset renders a frame from t (seconds since it started) and the controller
# state: state["panel"] = the UB5's 20-channel block to follow in house mode (None =
# plain preset), state["base"] = the panel block when the preset started.


def preset_off(t, state=None):
    frame = blank()
    for address in SPIDERS:
        spider(frame, address)          # dark, parked
    return frame


def preset_house(ct_step):
    def render(t, state=None):
        frame = preset_off(t)
        panel = state.get("panel") if state else None
        base = state.get("base") if state else None
        for address in PARS:
            z = (PAR_ZONES[address] - 1) * 5
            par_house(frame, address, ct_step,
                      zone=None if panel is None else panel[z:z + 5],
                      base=None if base is None else base[z:z + 5])
        return frame
    return render


def preset_show(t, state=None):
    frame = blank()
    beat = t * SHOW_BPM / 60

    # PARs: their built-in colour-jump effect.
    for address in PARS:
        for offset, value in ((1, 255), (7, SHOW_PAR_EFFECT), (8, SHOW_PAR_SPEED)):
            put(frame, address, offset, value)

    # Spiders: the two rows sweep in opposite directions; each beat a different
    # colour LED is used on each row, and it flashes SHOW_FLASH_HZ times a second.
    sweep = math.sin(2 * math.pi * t / SHOW_SWEEP_SECONDS)
    flash = 255 if (t * SHOW_FLASH_HZ) % 1 < 0.5 else 0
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
    1: ("House lights, warm", preset_house(HOUSE_CT[1])),
    2: ("House lights, neutral", preset_house(HOUSE_CT[2])),
    3: ("House lights, cool", preset_house(HOUSE_CT[3])),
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

    def current(self):
        return self._state[0]

    def settled(self, now, seconds=SETTLE_SECONDS):
        block, since = self._state
        return block if block is not None and now - since >= seconds else None


def match(block, signatures):
    """Return the preset number a block shows (0 = panel off), or None if unrecognised."""
    if not any(block):
        return 0
    for preset, sig in signatures.items():
        if all(abs(a - b) <= MATCH_TOLERANCE for a, b in zip(block, sig)):
            return preset
    return None


def fade_candidates(start, now_block, signatures):
    """Scenes (0 = off) the panel could be fading to from start: {preset: (progress, votes)}.

    The panel fades every channel linearly from where it was (start) to the scene,
    so part-way through, each channel has covered the same fraction of its distance.
    """
    targets = {0: [0] * PREDICT_CHANNELS, **{p: s[:PREDICT_CHANNELS] for p, s in signatures.items()}}
    start, now_block = start[:PREDICT_CHANNELS], now_block[:PREDICT_CHANNELS]
    found = {}
    for preset, target in targets.items():
        progress, ok = [], True
        for s, n, t in zip(start, now_block, target):
            if abs(t - s) >= PREDICT_MIN_DIFF:
                progress.append((n - s) / (t - s))
            elif abs(n - s) > abs(t - s) + MATCH_TOLERANCE:
                ok = False      # a channel that shouldn't move much has moved
        if ok and progress and min(progress) >= -0.02 and max(progress) <= 1.05 \
                and max(progress) - min(progress) <= PREDICT_MAX_SPREAD:
            found[preset] = (min(progress), len(progress))
    return found


def predict(start, now_block, signatures):
    """Which scene is the panel fading to? None if it can't tell (yet)."""
    hits = [p for p, (progress, votes) in fade_candidates(start, now_block, signatures).items()
            if progress >= PREDICT_MIN_PROGRESS and votes >= 2]
    return hits[0] if len(hits) == 1 else None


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
        frame = tuple(PRESETS[preset][1](time.monotonic() - since, state))
        if sender[HOUSE_UNIVERSE].dmx_data != frame:
            sender[HOUSE_UNIVERSE].dmx_data = frame
        stop.wait(1 / FPS)


class Controller:
    """Turns what the UB5 sends into the active preset (state, read by render_loop)."""

    def __init__(self, signatures, now):
        self.signatures = signatures
        # panel = the UB5 block the house PARs follow (wheel / slider), or None for the
        # plain preset; base = the panel block when the preset started (None = ignore the wheel).
        self.state = {"preset": 0, "since": now, "panel": None, "base": None}
        self.settler = Settler()
        self.anchor = None          # where the panel's next fade starts from
        # After the panel is switched on we come up in warm white. Its restored colour
        # isn't a wheel choice: once it settles it becomes the base (powering_on).
        self.powering_on = False
        self.printed = None

    def on_packet(self, dmx, now):
        self.settler.update(dmx, now)

    def switch(self, preset, now, why, base=None):
        print(f"-> {why}: {PRESETS[preset][0]}")
        self.state.update(preset=preset, since=now, panel=None, base=base)
        self.powering_on = False

    def tick(self, now):
        state = self.state
        settled = self.settler.settled(now)
        paused = self.settler.settled(now, FADE_START_SECONDS)
        if paused is not None:
            self.anchor = paused
        current = self.settler.current()
        if current is None:
            return
        start = self.anchor

        # Scene key (or off): react as soon as we know where the panel's fade is going.
        preset = match(current, self.signatures)
        if preset is None and start is not None and current != start:
            preset = predict(start, current, self.signatures)
        if preset is not None:
            # Pressing the current key again resets any wheel / slider changes.
            if preset != state["preset"] or state["panel"] is not None:
                why = f"key {KEY_NAMES[preset]}" if preset in KEY_NAMES else "panel off"
                base = tuple(self.signatures[preset]) if preset in self.signatures else None
                self.switch(preset, now, why, base)
            return

        # Not a scene. Hold off while this could still be the start of a fade to one.
        if start is not None and current != start and fade_candidates(start, current, self.signatures):
            return

        if state["preset"] == 0:
            # Panel switched on into a colour that isn't a scene: come back on in warm white
            # (at the slider's brightness), ignoring the colour it restored.
            self.switch(1, now, "panel on")
            self.powering_on = True
        if state["preset"] not in HOUSE_CT:
            return                          # the show ignores the wheel and slider
        if self.powering_on and settled is not None:
            state["base"], self.powering_on = settled, False

        # House mode: the PARs follow the slider (brightness) and wheel (colour) live.
        state["panel"] = current
        if settled is not None and settled != self.printed:
            self.printed = settled
            zones = [settled[i:i + 5] for i in range(0, SIGNATURE_CHANNELS, 5)]
            print(f"   panel colour (R G B W Y per zone): {zones}")


def run_controller(receiver, sender, stop):
    controller = Controller(load_signatures(), time.monotonic())

    @receiver.listen_on("universe", universe=UB5_UNIVERSE)
    def _on_packet(packet):
        controller.on_packet(packet.dmxData, time.monotonic())

    @receiver.listen_on("availability")
    def _on_availability(universe, changed):
        # If the panel goes quiet we keep the current preset running.
        print(f"UB5 universe {universe}: {changed}")

    print(f"Controller running: UB5 on universe {UB5_UNIVERSE} -> lights on universe {HOUSE_UNIVERSE}. "
          f"Starting with: {PRESETS[0][0]}.")
    render_loop(sender, controller.state, stop, on_tick=controller.tick)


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
    mode.add_argument("--compare", type=int, choices=range(1, PAR_CT_STEPS + 1), metavar="STEP",
                      help="PAR 1 = High CRI step STEP, PAR 2 = its RGBW stand-in (tune PAR_CT_RGBW)")
    parser.add_argument("--mix", metavar="R,G,B,W",
                        help="with --compare: try this RGBW mix on PAR 2 instead of PAR_CT_RGBW")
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

    if args.compare is not None:
        mix = tuple(int(v) for v in args.mix.split(",")) if args.mix else PAR_CT_RGBW[args.compare - 1]
        frame = preset_off(0)
        par_cri(frame, PARS[0], args.compare)
        par_rgbw(frame, PARS[1], *mix)
        sender = make_sender(args.bind, args.dest)
        sender[HOUSE_UNIVERSE].dmx_data = tuple(frame)
        print(f"PAR 1: High CRI step {args.compare}   PAR 2: RGBW {mix}. Ctrl+C to quit.")
        while not stop.wait(0.5):
            pass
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
