"""Generate the Rogue's Gallery QLC+ starter workspace (fixtures + scenes + virtual console)."""
import random
import sys
from xml.sax.saxutils import escape, quoteattr

PI_IP = "192.168.1.81"
NODE_IP = "192.168.1.80"

# Fixture IDs. Left pipe = PAR 1 + Spider 1, right pipe = PAR 2 + Spider 2.
PAR_L, PAR_R, SP_L, SP_R = 0, 1, 2, 3
# Beat probe: dummy 1-channel fixture on universe 2 (no output) that a beat-tempo
# chase toggles on every beat, so qlcplus/mic-debug can see QLC+'s real beats.
PROBE, PROBE_UNIVERSE = 4, 1
# Auto looks flag: another dummy channel there, set by the "Music Reactive" button.
# qlcplus/auto-looks only switches looks while that button is on.
AUTOFLAG = 5
# All off sentinel: a third dummy channel there, held by a scene that qlcplus/all-off
# keeps running. Only All off (stop all functions) stops it, so when it stops,
# all-off resets the console (see "All off" below).
SENTINEL = 7
# MINGJIE 120W beam moving head, centre stage. Joins the colour looks (nearest
# wheel colour) and the movement chases, and has its own "Spotlight" console page.
BEAM = 6
# Beats come from qlcplus/auto-looks (aubio) as MIDI clock on the snd-virmidi
# port, card pinned to 5 in /etc/modprobe.d. QLC+ matches by UID (ALSA client 36
# << 8 | port 0), then by port name. BeatGenerator "Plugin" = follow that clock.
MIDI_CLOCK_PORT, MIDI_CLOCK_UID = "VirMIDI 5-0", 36 << 8
PARS, SPIDERS = (PAR_L, PAR_R), (SP_L, SP_R)
LEFT, RIGHT = (PAR_L, SP_L), (PAR_R, SP_R)


def par_rgbw(r, g, b, w):
    # ch0 dimmer, ch1-4 RGBW, ch6 effect = 0 (DMX mode, leaves High CRI)
    return {0: 255, 1: r, 2: g, 3: b, 4: w, 6: 0}


def par_cri(step):
    # High CRI: ch6 = 30, ch7 picks 1 of 7 colour temps (~37 wide); dimmer is ignored
    return {0: 255, 6: 30, 7: [18, 55, 92, 129, 166, 203, 240][step - 1]}


def spider_rgbw(r, g, b, w):
    # ch2 dimmer; row 1 = ch4-7 (R,G,B,W), row 2 = ch8-11 (W,B,G,R)
    return {2: 255, 4: r, 5: g, 6: b, 7: w, 8: w, 9: b, 10: g, 11: r}


# Beam colour wheel (ch7) and gobo wheel (ch8): 8 fixed slots, 16 values wide,
# then 128-255 auto cycle, slow to fast. Values aim at the middle of a slot.
BEAM_WHEEL = {  # wheel colour: button colour
    "White": 0xF5F5F5, "Red": 0xE53935, "Green": 0x43A047, "Blue": 0x1E40FF,
    "Purple": 0x8E24AA, "Yellow": 0xFDD835, "Orange": 0xFB8C00, "Cyan": 0x00ACC1,
}
BEAM_GOBOS = ["Open", "Circle", "Squiggle", "Cross", "Flower", "Star", "Galaxy", "Flower 2"]
beam_slot = lambda names, name: list(names).index(name) * 16 + 8
BEAM_CYCLE = 160  # auto cycle, slowish


def beam_colour(wheel):
    # ch5 dimmer, ch7 colour wheel (no fade: see EXCLUDE_FADE)
    return {5: 255, 7: beam_slot(BEAM_WHEEL, wheel)}


COLOURS = {  # name: (PAR/spider RGBW, button colour, nearest beam wheel colour)
    "Red": ((255, 0, 0, 0), 0xE53935, "Red"),
    "Amber": ((255, 90, 0, 0), 0xFB8C00, "Orange"),
    "Green": ((0, 255, 0, 0), 0x43A047, "Green"),
    "Cyan": ((0, 200, 255, 0), 0x00ACC1, "Cyan"),
    "Blue": ((0, 0, 255, 0), 0x1E40FF, "Blue"),
    "Purple": ((150, 0, 255, 0), 0x8E24AA, "Purple"),
    "Pink": ((255, 20, 100, 0), 0xEC407A, "Purple"),
    "White": ((0, 0, 0, 255), 0xF5F5F5, "White"),
}
BEAM_FOR = {rgbw: wheel for rgbw, _, wheel in COLOURS.values()}


def colour(rgbw, fixtures=PARS + SPIDERS + (BEAM,)):
    fn = lambda f: par_rgbw(*rgbw) if f in PARS else beam_colour(BEAM_FOR[rgbw]) if f == BEAM else spider_rgbw(*rgbw)
    return {f: fn(f) for f in fixtures}

functions = []  # XML strings
_next_fid = 0


def fid():
    global _next_fid
    _next_fid += 1
    return _next_fid - 1


def scene(name, values, path, fade=0):
    i = fid()
    body = "".join(
        f'   <FixtureVal ID="{f}">{",".join(f"{c},{v}" for c, v in sorted(chs.items()))}</FixtureVal>\n'
        for f, chs in sorted(values.items())
    )
    functions.append(
        f'  <Function ID="{i}" Type="Scene" Name={quoteattr(name)} Path={quoteattr(path)}>\n'
        f'   <Speed FadeIn="{fade}" FadeOut="{fade}" Duration="0"/>\n{body}  </Function>\n'
    )
    return i


def chaser(name, steps, path, fade, duration, beats=False):
    """fade/duration are ms, or with beats=True thousandths of a beat (1000 = 1 beat),
    following the beat generator (audio beat detection from the Pi's USB mic)."""
    i = fid()
    body = "".join(
        f'   <Step Number="{n}" FadeIn="0" Hold="0" FadeOut="0">{s}</Step>\n' for n, s in enumerate(steps)
    )
    tempo = "   <Tempo>Beats</Tempo>\n" if beats else ""
    functions.append(
        f'  <Function ID="{i}" Type="Chaser" Name={quoteattr(name)} Path={quoteattr(path)}>\n'
        + tempo
        + f'   <Speed FadeIn="{fade}" FadeOut="{fade}" Duration="{duration}"/>\n'
        f"   <Direction>Forward</Direction>\n   <RunOrder>Loop</RunOrder>\n"
        f'   <SpeedModes FadeIn="Common" FadeOut="Common" Duration="Common"/>\n{body}  </Function>\n'
    )
    return i


def collection(name, members, path):
    """Runs all member functions together while it's on."""
    i = fid()
    body = "".join(f'   <Step Number="{n}">{m}</Step>\n' for n, m in enumerate(members))
    functions.append(
        f'  <Function ID="{i}" Type="Collection" Name={quoteattr(name)} Path={quoteattr(path)}>\n{body}  </Function>\n'
    )
    return i


def merge(*dicts):
    out = {}
    for d in dicts:
        for f, chs in d.items():
            out.setdefault(f, {}).update(chs)
    return out


LOOK_FADE = 500

# --- House looks (PARs only, spiders off) ---
house = [
    ("Warm", scene("House warm", {f: par_cri(1) for f in PARS}, "House", LOOK_FADE), 0xFFB74D),
    ("Neutral", scene("House neutral", {f: par_cri(4) for f in PARS}, "House", LOOK_FADE), 0xFFE0B2),
    ("Cool", scene("House cool", {f: par_cri(7) for f in PARS}, "House", LOOK_FADE), 0xE3F2FD),
    # RGBW stand-ins so the House "Dim" slider can dim them (High CRI can't be dimmed). Untuned.
    # The NSPanel's Warm/Neutral and brightness slider use these and "Dim" (by caption).
    ("Warm\n(dimmable)", scene("House warm (dimmable)", {f: par_rgbw(255, 110, 15, 200) for f in PARS}, "House", LOOK_FADE), 0xFFCC80),
    ("Neutral\n(dimmable)", scene("House neutral (dimmable)", {f: par_rgbw(150, 110, 45, 255) for f in PARS}, "House", LOOK_FADE), 0xFFF3E0),
]

# --- Colours, all fixtures (the beam on its nearest wheel colour) ---
colour_ids = {n: scene(n, colour(rgbw), "Colours", LOOK_FADE) for n, (rgbw, _, _) in COLOURS.items()}

# --- Left/right splits ---
C = {n: rgbw for n, (rgbw, _, _) in COLOURS.items()}
# Splits and ping-pong are left/right only, so they leave the centre beam out.
split = lambda l, r: merge(colour(C[l], LEFT), colour(C[r], RIGHT))
red_blue = scene("L red / R blue", split("Red", "Blue"), "Split", LOOK_FADE)
purple_cyan = scene("L purple / R cyan", split("Purple", "Cyan"), "Split", LOOK_FADE)

# --- Speed dials ---
# Two Speed Dial widgets (frame "Speed") set the time of the timed chases, as
# multiples of the dial's time, so turning a dial keeps each chase's character.
# The stream deck (stream-deck-controller/console.py) turns them from its knobs.
# Each entry: function -> (fade multiplier, duration multiplier). The chases'
# own times below are the dial default times the multipliers, so nothing
# changes until a dial is turned.
MULT = {0: 1, 1 / 16: 2,1 / 8: 3, 1 / 4: 4, 1 / 2: 5, 1: 6, 2: 7, 4: 8}  # VCSpeedDial::SpeedMultiplier
COLOUR_SPEED_MS, MOVE_SPEED_MS = 4000, 3000
colour_dial, move_dial = {}, {}


def timed(dial, base, fade_x, dur_x):
    """(fade ms, duration ms) for a dial-controlled chase, and remember its multipliers."""
    def attach(f):
        dial[f] = (fade_x, dur_x)
        return f
    return int(base * fade_x), int(base * dur_x), attach


# --- Chases ---
# Chase steps must be their own scenes, never ones a console button also triggers:
# when a step starts, that button lights up and its solo frame stops everything
# else, including the chase itself.
step = lambda name, values: scene(name, values, "Chase steps")
rainbow_steps = {n: step(f"Rainbow {n}", colour(C[n])) for n in ["Red", "Amber", "Green", "Cyan", "Blue", "Purple", "Pink"]}
fade, dur, attach = timed(colour_dial, COLOUR_SPEED_MS, 1 / 2, 1)
rainbow = attach(chaser("Rainbow", list(rainbow_steps.values()), "Chases", fade, dur))
# A new colour on every detected beat (1/8-beat fade), ordered for contrast.
beat_colours = chaser(
    "Beat colours",
    [rainbow_steps[n] for n in ["Red", "Blue", "Green", "Purple", "Amber", "Cyan", "Pink"]],
    "Chases", 125, 1000, beats=True,
)
fade, dur, attach = timed(colour_dial, COLOUR_SPEED_MS, 1 / 16, 1 / 8)
pingpong = attach(chaser("Ping-pong", [step("Left purple", colour(C["Purple"], LEFT)), step("Right purple", colour(C["Purple"], RIGHT))], "Chases", fade, dur))
fade, dur, attach = timed(colour_dial, COLOUR_SPEED_MS, 1 / 2, 1)
swap = attach(chaser("Swap", [step("Swap L red / R blue", split("Red", "Blue")), step("Swap L blue / R red", split("Blue", "Red"))], "Chases", fade, dur))

# --- Custom colour (any RGB, set from the NSPanel wall controller) ---
# An RGB matrix (plain colour) over every head sets R/G/B; its colour is set
# through the "Custom colour picker" Animation widget. In RGB mode a matrix
# doesn't touch the master dimmers, so the "Custom colour" button runs a scene
# that opens them. The button sits in the solo frame (replaces other looks); the
# picker sits outside it, because starting it would stop the button. The panel
# (sonoff-nspanel/components/lights_ui) keeps the two in step.
ALL_GROUP = 2
custom_dimmers = scene(
    "Custom colour", {**{f: {0: 255, 6: 0} for f in PARS}, **{f: {2: 255} for f in SPIDERS}}, "Colours", LOOK_FADE
)


def rgb_matrix(name, group, path, fade):
    i = fid()
    functions.append(
        f'  <Function ID="{i}" Type="RGBMatrix" Name={quoteattr(name)} Path={quoteattr(path)}>\n'
        f'   <Speed FadeIn="{fade}" FadeOut="{fade}" Duration="500"/>\n'
        f"   <Direction>Forward</Direction>\n   <RunOrder>Loop</RunOrder>\n"
        f'   <Algorithm Type="Plain"/>\n   <Color Index="0">4294967295</Color>\n'
        f"   <ControlMode>RGB</ControlMode>\n   <FixtureGroup>{group}</FixtureGroup>\n  </Function>\n"
    )
    return i


custom_matrix = rgb_matrix("Custom colour", ALL_GROUP, "Colours", LOOK_FADE)

# --- Movement: spider tilt (ch0 = row 1, ch1 = row 2) + beam pan/tilt ---
LO, HI = 40, 215
tilt = lambda r1, r2: {f: {0: r1, 1: r2} for f in SPIDERS}
# Beam: ch0 pan (540 deg, ~2.1 deg per step), ch2 tilt (270 deg). Sweep pans it
# side to side; scissor swings it corner to corner. UNTUNED: set these once the
# beam is hung. These are DMX values, not Spotlight XY pad positions (the pad
# spans less than the full range, see BEAM_PAD_*).
BEAM_PAN_L, BEAM_PAN_R = 114, 142  # 128 +/- ~30 deg
BEAM_TILT_LO, BEAM_TILT_HI = 80, 110
beam_at = lambda pan, t: {BEAM: {0: pan, 2: t}}
BEAM_MID = (BEAM_TILT_LO + BEAM_TILT_HI) // 2
sweep_steps = [
    scene("Tilt low", merge(tilt(LO, LO), beam_at(BEAM_PAN_L, BEAM_MID)), "Movement"),
    scene("Tilt high", merge(tilt(HI, HI), beam_at(BEAM_PAN_R, BEAM_MID)), "Movement"),
]
scissor_steps = [
    scene("Scissor A", merge(tilt(LO, HI), beam_at(BEAM_PAN_L, BEAM_TILT_LO)), "Movement"),
    scene("Scissor B", merge(tilt(HI, LO), beam_at(BEAM_PAN_R, BEAM_TILT_HI)), "Movement"),
]
# One chaser per speed, so speed can be picked with buttons. The "Move speed"
# dial scales all of them together (slow = 2x the dial time, med = 1x, fast =
# 1/2x). Fade = the whole step, so the heads never stop moving.
SPEEDS = {"slow": 2, "med": 1, "fast": 1 / 2}
sweeps, scissors = {}, {}
for s, x in SPEEDS.items():
    fade, dur, attach = timed(move_dial, MOVE_SPEED_MS, x, x)
    sweeps[s] = attach(chaser(f"Sweep {s}", sweep_steps, "Movement", fade, dur))
    fade, dur, attach = timed(move_dial, MOVE_SPEED_MS, x, x)
    scissors[s] = attach(chaser(f"Scissor {s}", scissor_steps, "Movement", fade, dur))
# Beat-synced: glide the whole step (fade = duration = 1 beat), so the heads
# reverse on every detected beat. Fast tempos may outrun the tilt motors, which
# just shortens the swing.
sweep_beat = chaser("Sweep beat", sweep_steps, "Movement", 1000, 1000, beats=True)
scissor_beat = chaser("Scissor beat", scissor_steps, "Movement", 1000, 1000, beats=True)

strobe = scene("Strobe", {**{f: {5: 200} for f in PARS}, **{f: {3: 200} for f in SPIDERS}, BEAM: {6: 200}}, "FX")
# Not on the console: the mic debug page starts it (and restarts it after All off).
beat_probe = chaser(
    "Beat probe",
    [scene("Beat probe off", {PROBE: {0: 0}}, "Debug"), scene("Beat probe on", {PROBE: {0: 255}}, "Debug")],
    "Debug", 0, 1000, beats=True,
)
auto_flag = scene("Music reactive", {AUTOFLAG: {0: 255}}, "Auto")
# PAR built-in "jump change, 16 colours" (ch6 101-150), speed on ch7. No fade:
# fading ch6 would pass through the High CRI / fixed-colour ranges. ch6 is forced
# HTP, so this overrides any look or house setting while it's on.
JUMP_SPEED = 100  # 0 slow .. 255 fast, untuned
par_jump = scene("Colour jump PARs", {f: {0: 255, 6: 125, 7: JUMP_SPEED} for f in PARS}, "FX")
# The spiders have no built-in colour jump, so chase random colours on them: each
# row of each spider gets its own colour per step, hard cuts. The steps are
# random but play in a fixed loop, so every row changes colour on every step
# (QLC+'s Random order could repeat one). Seeded so regenerating doesn't reshuffle.
# Speed follows the "Colour speed" dial (1/8 of it, 500 ms by default), like the
# PARs' jump speed does from the stream deck.
SPIDER_JUMP_STEPS = 24
spider_row = lambda row, r, g, b, w: {4: r, 5: g, 6: b, 7: w} if row == 1 else {8: w, 9: b, 10: g, 11: r}
_rng = random.Random(1)
_jump_palette = [C[n] for n in ["Red", "Amber", "Green", "Cyan", "Blue", "Purple", "Pink", "White"]]
_picks = []
while len(_picks) < SPIDER_JUMP_STEPS:
    pick = _rng.sample(_jump_palette, 4)  # 4 rows, 4 different colours
    nxt = [_picks[0]] if len(_picks) == SPIDER_JUMP_STEPS - 1 else []  # loop wraps to step 1
    if all(all(a != b for a, b in zip(pick, other)) for other in _picks[-1:] + nxt):
        _picks.append(pick)
_jump_steps = [
    step(f"Spider jump {n + 1}", {f: {2: 255, **spider_row(1, *p[2 * k]), **spider_row(2, *p[2 * k + 1])} for k, f in enumerate(SPIDERS)})
    for n, p in enumerate(_picks)
]
fade, dur, attach = timed(colour_dial, COLOUR_SPEED_MS, 0, 1 / 8)
spider_jump = attach(chaser("Colour jump spiders", _jump_steps, "FX", fade, dur))
colour_jump = collection("Colour jump", [par_jump, spider_jump], "FX")

# ---------------- Virtual console ----------------
_next_wid = 0


def wid():
    global _next_wid
    _next_wid += 1
    return _next_wid


def appearance(bg=None, fg=None, indent="    "):
    # Stored as 0xAARRGGBB. (Screenshots over Qt's VNC server show red/blue swapped;
    # the web console renders these correctly.)
    col = lambda c: "Default" if c is None else str(0xFF000000 | c)
    return (
        f"{indent}<Appearance>\n"
        f"{indent} <FrameStyle>None</FrameStyle>\n"
        f"{indent} <ForegroundColor>{col(fg)}</ForegroundColor>\n"
        f"{indent} <BackgroundColor>{col(bg)}</BackgroundColor>\n"
        f"{indent} <BackgroundImage>None</BackgroundImage>\n"
        f"{indent} <Font>Default</Font>\n"
        f"{indent}</Appearance>\n"
    )


def text_colour(bg):
    r, g, b = (bg >> 16) & 255, (bg >> 8) & 255, bg & 255
    return 0x000000 if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else 0xFFFFFF


def button(caption, x, y, function=None, action="Toggle", bg=None, w=110, h=70):
    fg = text_colour(bg) if bg is not None else None
    func = f'     <Function ID="{function}"/>\n' if function is not None else ""
    return (
        f'    <Button Caption={quoteattr(caption)} ID="{wid()}" Icon="">\n'
        f'     <WindowState Visible="True" X="{x}" Y="{y}" Width="{w}" Height="{h}"/>\n'
        + appearance(bg, fg, "     ")
        + func
        + f"     <Action>{action}</Action>\n"
        f'     <Intensity Adjust="False">100</Intensity>\n'
        f"    </Button>\n"
    )


def slider(caption, x, y, mode, value, channels=(), w=90, h=220, monitor=False):
    chs = "".join(f'      <Channel Fixture="{f}">{c}</Channel>\n' for f, c in channels)
    return (
        f'    <Slider Caption={quoteattr(caption)} ID="{wid()}" WidgetStyle="Slider" InvertedAppearance="false" CatchValues="true">\n'
        f'     <WindowState Visible="True" X="{x}" Y="{y}" Width="{w}" Height="{h}"/>\n'
        + appearance(indent="     ")
        + f'     <SliderMode ValueDisplayStyle="Percentage" ClickAndGoType="None" Monitor="{str(monitor).lower()}">{mode}</SliderMode>\n'
        f'     <Level LowLimit="0" HighLimit="255" Value="{value}">\n{chs}     </Level>\n'
        f"    </Slider>\n"
    )


def frame(tag, caption, x, y, w, h, children):
    solo = "   <Mixing>False</Mixing>\n" if tag == "SoloFrame" else ""
    return (
        f'   <{tag} Caption={quoteattr(caption)} ID="{wid()}">\n'
        f'    <WindowState Visible="True" X="{x}" Y="{y}" Width="{w}" Height="{h}"/>\n'
        + appearance()
        + "    <AllowChildren>True</AllowChildren>\n    <AllowResize>True</AllowResize>\n"
        "    <ShowHeader>True</ShowHeader>\n    <ShowEnableButton>False</ShowEnableButton>\n"
        "    <Collapsed>False</Collapsed>\n    <Disabled>False</Disabled>\n"
        + solo
        + "".join(children)
        + f"   </{tag}>\n"
    )


BW, BH, GAP, TOP = 110, 70, 5, 40
col = lambda i: 10 + i * (BW + GAP)
row = lambda j: TOP + j * (BH + GAP)

SHORT_SLIDER = 210  # caption + value label eat ~100 px of a slider's height

house_w = [button(cap, col(i % 2), row(i // 2), f, bg=bg) for i, (cap, f, bg) in enumerate(house)]
# Only affects Warm (dimmable): the PARs ignore their dimmer in High CRI mode.
house_w.append(slider("Dim", col(2) + 5, TOP, "Submaster", 255, h=SHORT_SLIDER))
house_w_w = col(2) + 5 + 90 + 10
house_h = max(TOP + SHORT_SLIDER, row((len(house) + 1) // 2 - 1) + BH) + 10

looks = []
for i, (n, (_, bg, _)) in enumerate(COLOURS.items()):
    looks.append(button(n, col(i), row(0), colour_ids[n], bg=bg))
for i, (cap, f, bg) in enumerate([
    ("L red\nR blue", red_blue, 0xB0306E),
    ("L purple\nR cyan", purple_cyan, 0x5C6BC0),
    ("Rainbow", rainbow, 0x7CB342),
    ("Ping-pong", pingpong, 0x8E24AA),
    ("Swap", swap, 0xB0306E),
    ("Custom\ncolour", custom_dimmers, 0x5E35B1),  # caption used by the NSPanel
]):
    looks.append(button(cap, col(i), row(1), f, bg=bg))
looks.append(slider("Master", col(8) + 5, TOP, "Submaster", 255, h=SHORT_SLIDER))
looks_w, looks_h = col(8) + 5 + 90 + 10, TOP + SHORT_SLIDER + 10

spiders = []
for i, s in enumerate(SPEEDS):
    spiders.append(button(f"Sweep\n{s}", col(i), row(0), sweeps[s], bg=0x546E7A))
    spiders.append(button(f"Scissor\n{s}", col(i), row(1), scissors[s], bg=0x455A64))
spiders += [
    button("Sweep\nbeat", col(3), row(0), sweep_beat, bg=0x00897B),
    button("Scissor\nbeat", col(3), row(1), scissor_beat, bg=0x00796B),
    slider("Left tilt", col(4) + 5, TOP, "Level", 128, [(SP_L, 0), (SP_L, 1)], monitor=True),
    slider("Right tilt", col(4) + 105, TOP, "Level", 128, [(SP_R, 0), (SP_R, 1)], monitor=True),
]
spiders_w, spiders_h = col(4) + 105 + 90 + 10, TOP + 220 + 15
fx = [
    button("Strobe\n(hold)", col(0), row(0), strobe, action="Flash", bg=0xFFFFFF),
    button("Colour\njump", col(1), row(0), colour_jump, bg=0xFFD54F),
    # Not in the Looks solo frame (by request), so it layers on a running look:
    # colours mix (HTP), and High CRI house keeps the PARs white.
    button("Beat\ncolours", col(2), row(0), beat_colours, bg=0x00897B),
    # Hands looks to qlcplus/auto-looks (calm/normal/intense/pause). All off stops it too.
    # Caption must match MUSIC_BUTTON in auto-looks/auto_looks.py (newlines -> spaces).
    button("Music Reactive\n(may strobe)", col(3), row(0), auto_flag, bg=0x7E57C2),
    button("All off", col(4), row(0), action="StopAll", bg=0x212121),
    # Dims the FX above like "Master" dims the looks. The stream deck's
    # brightness knob moves both together.
    slider("FX master", col(5) + 5, TOP, "Submaster", 255, h=SHORT_SLIDER),
]
fx_w, fx_h = col(5) + 5 + 90 + 10, TOP + SHORT_SLIDER + 15


def speed_dial(caption, x, y, functions, time_ms, w=200, h=SHORT_SLIDER):
    # Visibility 99 = +/- buttons, dial, seconds, milliseconds.
    funcs = "".join(
        f'     <Function FadeIn="{MULT[fx]}" FadeOut="{MULT[fx]}" Duration="{MULT[dx]}">{f}</Function>\n'
        for f, (fx, dx) in functions.items()
    )
    return (
        f'    <SpeedDial Caption={quoteattr(caption)} ID="{wid()}">\n'
        f'     <WindowState Visible="True" X="{x}" Y="{y}" Width="{w}" Height="{h}"/>\n'
        + appearance(indent="     ")
        + f"     <Visibility>99</Visibility>\n     <Time>{time_ms}</Time>\n"
        f'     <AbsoluteValue Minimum="100" Maximum="60000"/>\n'
        + funcs
        + "    </SpeedDial>\n"
    )


# Not in the FX frame: its submaster would scale this level too.
speed = [
    speed_dial("Colour speed", 10, TOP, colour_dial, COLOUR_SPEED_MS),
    speed_dial("Move speed", 220, TOP, move_dial, MOVE_SPEED_MS),
    # The PARs' built-in colour jump speed (ch7). A monitored slider takes over
    # (overrides) the channel when moved, which would also break the High CRI
    # colour temperature on ch7, so the stream deck releases it when Colour jump
    # stops. Don't leave it moved from the web console.
    slider("Jump speed", 430, TOP, "Level", JUMP_SPEED, [(PAR_L, 7), (PAR_R, 7)], h=SHORT_SLIDER, monitor=True),
]
speed_w, speed_h = 430 + 90 + 10, TOP + SHORT_SLIDER + 15

# House and Looks share one solo frame so a look replaces the house setting (and
# vice versa). They can't layer: house puts the PARs in High CRI mode via the
# forced-HTP effect channel, which a look's DMX-mode value (0) can never beat.
# A solo frame also covers buttons in plain sub-frames, so the sections stay apart.
# Row 1: [House | Looks] in one solo frame.  Row 2: FX | Spiders.
looks_x = 10 + house_w_w + 10
lights_w, lights_h = looks_x + looks_w + 10, TOP + max(house_h, looks_h) + 10
row2_y = 10 + lights_h + 10
lights = [
    frame("Frame", "House", 10, TOP, house_w_w, house_h, house_w),
    frame("Frame", "Looks", looks_x, TOP, looks_w, looks_h, looks),
]

def animation(caption, x, y, function, w=220, h=180):
    # Visibility 11 = fader | label | colour 1. The NSPanel finds it by caption.
    return (
        f'    <Matrix Caption={quoteattr(caption)} ID="{wid()}">\n'
        f'     <WindowState Visible="True" X="{x}" Y="{y}" Width="{w}" Height="{h}"/>\n'
        + appearance(indent="     ")
        + f'     <Function ID="{function}" InstantApply="true"/>\n     <Visibility>11</Visibility>\n'
        f"    </Matrix>\n"
    )


vc = (
    frame("SoloFrame", "House & looks (one at a time)", 10, 10, lights_w, lights_h, lights)
    + frame("Frame", "FX", 10, row2_y, fx_w, fx_h, fx)
    # Outside the solo frame (see custom_matrix).
    + frame("Frame", "Colour picker", 10, row2_y + fx_h + 10, 240, 230,
            [animation("Custom colour picker", 10, TOP, custom_matrix)])
    # Music mode's brightness on the NSPanel (caption "GM"): auto-looks' looks come
    # from several frames, so no submaster covers them. The panel resets it to
    # 100% whenever music mode is off.
    + frame("Frame", "Grand master", 260, row2_y + fx_h + 10, 110, 230,
            [slider("GM", 10, TOP, "GrandMaster", 255, h=180)])
    + frame("SoloFrame", "Movement", 10 + fx_w + 10, row2_y, spiders_w, spiders_h, spiders)
    + frame("Frame", "Speed", 10 + fx_w + 10, row2_y + spiders_h + 10, speed_w, speed_h, speed)
)

# ---------------- Spotlight page (the beam on its own) ----------------
# A second console page. Captions must not repeat ones on the main page: the
# stream deck, NSPanel and auto-looks find widgets by caption.
# The XY pad aims the beam (pan/tilt, 16-bit). It only writes when moved, and a
# running movement chase overrides it; when the chase stops, the beam goes back
# to where the pad was left.
# The pad spans only part of the beam's reach, so a drag moves it less. Each is
# (pad left/top edge, pad right/bottom edge) as 16-bit pan/tilt; QLC+ maps the
# pad linearly between them (reversed if the first is larger).
# Tilt: the beam hangs from the ceiling, so only one side from straight down
# (tilt 128, mid of 270 deg) out to horizontal is useful; full pan reaches every
# direction from that side. Top of the pad = horizontal, bottom = straight down.
# Pan stays full until someone in the room measures where the stage is: aim at
# its corners and narrow BEAM_PAD_PAN (and BEAM_PAD_TILT) to just past them.
TILT_DOWN, TILT_PER_DEG = 128 << 8, 65535 / 270
BEAM_PAD_PAN = (0, 65535)
BEAM_PAD_TILT = (round(TILT_DOWN - 90 * TILT_PER_DEG), TILT_DOWN)


def xy_pad(caption, x, y, fixture, presets, pan=(0, 65535), tilt=(0, 65535), w=400, h=400):
    def axis(name, edges):
        lo, hi = sorted(edges)
        return (f'      <Axis ID="{name}" LowLimit="{lo / 65535:.6f}" HighLimit="{hi / 65535:.6f}"'
                f' Reverse="{"True" if edges[0] > edges[1] else "False"}"/>\n')

    pre = "".join(
        f'     <Preset ID="{16 + n}">\n      <Type>Position</Type>\n      <Name>{escape(name)}</Name>\n'
        f"      <X>{px}</X>\n      <Y>{py}</Y>\n     </Preset>\n"
        for n, (name, px, py) in enumerate(presets)
    )
    return (
        f'    <XYPad Caption={quoteattr(caption)} ID="{wid()}" InvertedAppearance="0">\n'
        f'     <WindowState Visible="True" X="{x}" Y="{y}" Width="{w}" Height="{h}"/>\n'
        + appearance(indent="     ")
        + f'     <Fixture ID="{fixture}" Head="0">\n{axis("X", pan)}{axis("Y", tilt)}     </Fixture>\n'
        '     <Pan Position="128"/>\n     <Tilt Position="128"/>\n'
        + pre
        + "    </XYPad>\n"
    )


beam_on = scene("Beam on", {BEAM: {5: 255}}, "Spotlight", LOOK_FADE)
beam_colours = [(f"Beam {n.lower()}", scene(f"Beam {n.lower()}", {BEAM: {7: beam_slot(BEAM_WHEEL, n)}}, "Spotlight"), bg)
                for n, bg in BEAM_WHEEL.items()]
beam_colours.append(("Beam colour\ncycle", scene("Beam colour cycle", {BEAM: {7: BEAM_CYCLE}}, "Spotlight"), 0x7CB342))
gobos = [(f"Gobo\n{n.lower()}", scene(f"Gobo {n.lower()}", {BEAM: {8: beam_slot(BEAM_GOBOS, n)}}, "Spotlight"), 0x546E7A)
         for n in BEAM_GOBOS]
gobos.append(("Gobo\ncycle", scene("Gobo cycle", {BEAM: {8: BEAM_CYCLE}}, "Spotlight"), 0x7CB342))
# Prism is forced HTP, so turning these off takes it back out.
prisms = [("Prism\non", scene("Prism", {BEAM: {9: 110}}, "Spotlight"), 0x5C6BC0),
          ("Prism\nspin", scene("Prism spin", {BEAM: {9: 180}}, "Spotlight"), 0x3949AB)]

grid = lambda items, cols: [button(cap, col(i % cols), row(i // cols), f, bg=bg) for i, (cap, f, bg) in enumerate(items)]
grid_w = lambda cols: col(cols) - GAP + 5
grid_h = lambda n, cols: row((n + cols - 1) // cols) - GAP + 10

pad_w, pad_h = 400, 400
spot_pos_w, spot_pos_h = 10 + pad_w + 10, TOP + pad_h + 10
spot_x = 10 + spot_pos_w + 10
spot_beam = [button("Beam on", col(0), row(0), beam_on, bg=0xFFF59D),
             slider("Beam dim", col(1) + 5, TOP, "Submaster", 255, h=SHORT_SLIDER)]
spot_beam_w, spot_beam_h = col(1) + 5 + 90 + 10, TOP + SHORT_SLIDER + 15
colour_y = 10 + spot_beam_h + 10
gobo_x = spot_x + grid_w(3) + 10
spot_page = (
    frame("Frame", "Position", 10, 10, spot_pos_w, spot_pos_h,
          [xy_pad("Beam position", 10, TOP, BEAM, [("Centre", 128, 128)], BEAM_PAD_PAN, BEAM_PAD_TILT, pad_w, pad_h)])
    # The dim submaster only dims "Beam on", so it sits in a frame of its own.
    + frame("Frame", "Beam", spot_x, 10, spot_beam_w, spot_beam_h, spot_beam)
    + frame("SoloFrame", "Beam colour", spot_x, colour_y, grid_w(3), grid_h(len(beam_colours), 3), grid(beam_colours, 3))
    + frame("SoloFrame", "Gobo", gobo_x, 10, grid_w(3), grid_h(len(gobos), 3), grid(gobos, 3))
    + frame("SoloFrame", "Prism", gobo_x, 10 + grid_h(len(gobos), 3) + 10, grid_w(2), grid_h(2, 2), grid(prisms, 2))
)

# All off: the button stops every function, then qlcplus/all-off puts every console
# slider, speed dial and the XY pad back to its value in this workspace, clears
# the Simple Desk, and runs "All off defaults" for a moment: QLC+ holds LTP
# channels at their last value, so this sets the ones no widget owns.
sentinel = scene("All off sentinel", {SENTINEL: {0: 255}}, "Reset")
all_off_defaults = scene(
    "All off defaults",
    {**{f: {0: 128, 1: 128} for f in SPIDERS},  # tilt, as the tilt sliders start
     BEAM: {7: 0, 8: 0}},  # colour wheel white, gobo open
    "Reset",
)

fixtures = [  # (manufacturer, model, mode, id, name, universe, address, channels)
    ("Betopper", "LPC120", "8 Channel", PAR_L, "PAR 1 (left)", 0, 0, 8),
    ("Betopper", "LPC120", "8 Channel", PAR_R, "PAR 2 (right)", 0, 8, 8),
    ("Betopper", "LM30A Mini Spider", "13 Channel", SP_L, "Spider 1 (left)", 0, 16, 13),
    ("Betopper", "LM30A Mini Spider", "13 Channel", SP_R, "Spider 2 (right)", 0, 29, 13),
    ("MINGJIE", "120W Beam Moving Head", "12 Channel", BEAM, "Beam (centre)", 0, 42, 12),
    ("Rogues Gallery", "Beat Probe", "1 Channel", PROBE, "Beat probe", PROBE_UNIVERSE, 0, 1),
    ("Rogues Gallery", "Beat Probe", "1 Channel", AUTOFLAG, "Auto looks flag", PROBE_UNIVERSE, 1, 1),
    ("Rogues Gallery", "Beat Probe", "1 Channel", SENTINEL, "All off sentinel", PROBE_UNIVERSE, 2, 1),
]
# QLC+ holds LTP channels at their last value when nothing drives them. Force HTP
# on channels that must fall back to 0 when a look/flash stops:
#   PAR ch5 strobe, ch6 effect (else High CRI stays lit: it ignores the dimmer)
#   spider ch3 strobe, ch12 special (else stuck in sound mode)
#   beam ch6 strobe, ch9 prism, ch10 auto mode (else stuck in auto/sound mode), ch11 reset
FORCED_HTP = {PAR_L: "5,6", PAR_R: "5,6", SP_L: "3,12", SP_R: "3,12", BEAM: "6,9,10,11"}
# Wheels jump straight to a slot: fading them would show every colour/gobo between.
EXCLUDE_FADE = {BEAM: "7,8"}
fixture_xml = "".join(
    f"  <Fixture>\n   <Manufacturer>{m}</Manufacturer>\n   <Model>{escape(mo)}</Model>\n   <Mode>{md}</Mode>\n"
    f"   <ID>{i}</ID>\n   <Name>{escape(n)}</Name>\n   <Universe>{u}</Universe>\n   <Address>{a}</Address>\n"
    f"   <Channels>{c}</Channels>\n"
    + (f"   <ExcludeFade>{EXCLUDE_FADE[i]}</ExcludeFade>\n" if i in EXCLUDE_FADE else "")
    + (f"   <ForcedHTP>{FORCED_HTP[i]}</ForcedHTP>\n" if i in FORCED_HTP else "")
    + "  </Fixture>\n"
    for m, mo, md, i, n, u, a, c in fixtures
)


def group(gid, name, par, spider):
    return (
        f'  <FixtureGroup ID="{gid}">\n   <Name>{name}</Name>\n   <Size X="3" Y="1"/>\n'
        f'   <Head X="0" Y="0" Fixture="{par}">0</Head>\n'
        f'   <Head X="1" Y="0" Fixture="{spider}">0</Head>\n'
        f'   <Head X="2" Y="0" Fixture="{spider}">1</Head>\n  </FixtureGroup>\n'
    )


# Every head, left to right, for the custom colour matrix.
all_group = (
    f'  <FixtureGroup ID="{ALL_GROUP}">\n   <Name>All</Name>\n   <Size X="6" Y="1"/>\n'
    + "".join(f'   <Head X="{x}" Y="0" Fixture="{f}">{h}</Head>\n'
              for x, (f, h) in enumerate([(PAR_L, 0), (SP_L, 0), (SP_L, 1), (SP_R, 0), (SP_R, 1), (PAR_R, 0)]))
    + "  </FixtureGroup>\n"
)


# 2D view in the DMX Monitor (toolbar waveform icon), seen from above. Units are mm,
# origin top-left. Rough placement: one pipe on each side, PAR then spider along it.
# The background (stage-2d.png, made by make_stage_2d.py) draws the two pipes.
GRID_W, GRID_H = 6, 4  # metres
MONITOR_BG = "/home/ammar/qlcplus/stage-2d.png"
MONITOR_POS = {PAR_L: (1500, 1100), SP_L: (1500, 2700), PAR_R: (4500, 1100), SP_R: (4500, 2700), BEAM: (3000, 1900)}  # centres
# XPos/YPos place an item's top-left corner; item size comes from the fixture
# definition's Width x Height (mm), so offset by half of it to centre on the pipe.
ITEM_SIZE = {PAR_L: (260, 260), PAR_R: (260, 260), SP_L: (350, 200), SP_R: (350, 200), BEAM: (250, 300)}
monitor_xml = (
    '  <Monitor DisplayMode="1" ShowLabels="1">\n'
    "   <ChannelStyle>0</ChannelStyle>\n   <ValueStyle>0</ValueStyle>\n"
    f'   <Grid Width="{GRID_W}" Height="{GRID_H}" Depth="{GRID_H}" Units="0"/>\n'
    f"   <Background>{MONITOR_BG}</Background>\n"
    + "".join(
        f'   <FxItem ID="{f}" XPos="{x - ITEM_SIZE[f][0] // 2}" YPos="{y - ITEM_SIZE[f][1] // 2}"/>\n'
        for f, (x, y) in sorted(MONITOR_POS.items())
    )
    + "  </Monitor>\n"
)

out = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE Workspace>
<Workspace xmlns="http://www.qlcplus.org/Workspace" CurrentWindow="VirtualConsole">
 <Creator>
  <Name>Q Light Controller Plus</Name>
  <Version>4.14.1</Version>
  <Author>Rogue's Gallery</Author>
 </Creator>
 <Engine>
  <InputOutputMap>
   <BeatGenerator BeatType="Plugin" BPM="0"/>
   <Universe Name="House" ID="0">
    <Output Plugin="E1.31" UID="{PI_IP}" Line="1">
     <PluginParameters multicast="0" ucastIP="{NODE_IP}" universe="1" transmitMode="Full" priority="100"/>
    </Output>
   </Universe>
   <Universe Name="Beat clock + probe (no output)" ID="{PROBE_UNIVERSE}">
    <Input Plugin="MIDI" UID="{MIDI_CLOCK_UID}" Name="{MIDI_CLOCK_PORT}" Line="0"/>
   </Universe>
  </InputOutputMap>
{fixture_xml}{group(0, "Left pipe", PAR_L, SP_L)}{group(1, "Right pipe", PAR_R, SP_R)}{all_group}{"".join(functions)}{monitor_xml} </Engine>
 <VirtualConsole>
  <Frame Caption="Main">
{appearance(indent="   ")}{vc}  </Frame>
  <Frame Caption="Spotlight">
{appearance(indent="   ")}{spot_page}  </Frame>
  <Properties>
   <Size Width="1600" Height="900"/>
   <GrandMaster ChannelMode="Intensity" ValueMode="Reduce" SliderMode="Normal"/>
  </Properties>
 </VirtualConsole>
</Workspace>
"""
with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as fh:
    fh.write(out)
