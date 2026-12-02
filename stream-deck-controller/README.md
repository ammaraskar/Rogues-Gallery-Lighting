# Stream Deck Lighting Console

This folder contains reverse engineering of a [VSD N4 Pro Stream
Controller](https://www.vsdinside.com/products/vsdinside-stream-dock-n4-pro)
to attempt to turn it into a lighting controller.

Ideally this sort of controller can be used by a DJ during
a live performance to get some effects going.

The hardware has 10 LCD keys, a touch bar split into 4 panels, and 4 push-knobs
with RGB rings. The protocol notes are in
[reverse-engineering/](reverse-engineering/README.md).

## Lighting console (`console.py`)

The deck works as a hands-on console for QLC+. It talks to QLC+'s web API
like the NSPanel and auto-looks do, by pressing virtual console widgets by
caption. Changes made from the web console, the NSPanel or auto-looks show
up on the deck as they happen.

```
 ┌───────────┬─────────────┬──────────────┬───────────────┬────────────┐
 │ Rainbow   │ Colour jump │ Beat colours │ Strobe (hold) │ Music auto │
 ├───────────┼─────────────┼──────────────┼───────────────┼────────────┤
 │ Sweep     │ Scissor     │ On beat      │ House warm    │ All off    │
 └───────────┴─────────────┴──────────────┴───────────────┴────────────┘
 │ Brightness │    Look     │ Colour speed │   Movement   │   touch bar
      (1)          (2)           (3)            (4)          knobs
```

A key is lit when what it controls is on. Every key except Strobe toggles.
Strobe stays on for as long as you hold the key.

| Knob | Turn | Push (or tap its bar panel) |
|---|---|---|
| 1 Brightness | Dims looks and FX: the "Master" and "FX master" submasters and house "Dim" | Blackout / restore |
| 2 Look | Steps through the colours, L/R splits, Rainbow, Ping-pong and Swap, switching live. A swipe on the touch bar does the same. | Current look on / off |
| 3 Colour speed | Rainbow / Ping-pong / Swap speed (the "Colour speed" dial), and the PARs' Colour jump speed | Back to default (4 s) |
| 4 Movement | With heads moving: Sweep/Scissor speed (the "Move speed" dial). With nothing moving: tilts both heads by hand. | Off → Sweep → Scissor → off |

"On beat" switches Sweep/Scissor to their beat-synced versions. Clockwise
is always faster or brighter, and 6 detents halve or double a speed. The
knob rings show brightness, the current look's colour, and whether the heads
are moving. The deck remembers its speeds in
`~/.local/state/streamdock-console.json`, because QLC+ can't report a speed
dial's time.

Some limits:

- High CRI house looks (Warm/Neutral/Cool) ignore dimming, so blackout
  doesn't darken them. The same is true on the NSPanel.
- The deck can't report two keys held at once. Holding Strobe and pressing
  another key ends the strobe.

### What it needs from QLC+

These widgets come from [qlcplus/make_workspace.py](../qlcplus/make_workspace.py):

- **Speed** frame: the "Colour speed" and "Move speed" speed dials, and the
  "Jump speed" slider (PAR ch 8, the built-in jump's speed).
- **FX master**: a submaster in the FX frame.

Things about QLC+ 5's web API that the console works around:

- **Every message to a toggle button toggles it**, whatever value it carries.
  So the console only sends one when the state has to change.
- **QLC+ only pushes widget changes (`BUTTON`, `SLIDER`, …) after something
  fetches `/vc.json`**, which normally means someone opening the web console.
  Until then, only `FUNCTION|id|Running/Stopped` is pushed. The console
  fetches `/vc.json` itself when it connects.
- **Moving a monitored Level slider makes it override the channel** against
  every running function, until `<id>|SLIDER_OVERRIDE|0` is sent. The console
  releases "Jump speed" when Colour jump stops, because otherwise it pins the
  High CRI colour temperature. It also releases the tilt sliders when a
  movement starts, because otherwise the heads ignore the sweep. From the
  web console, touching a tilt slider freezes that head until the slider is
  released.
- **`<id>|SPEED_TIME|<ms>`** sets a speed dial. The dial applies the time,
  times each function's multiplier, to that function's fade and duration.

## Setup on the Pi

The deck plugs into the Pi (USB `5548:1023`). Copy this folder over and run
the installer. It installs Pillow and websockets, adds a udev rule so that
the `plugdev` group can open the device without root, and installs and starts
the `streamdock-console` service:

```sh
scp -r stream-deck-controller light-controller:
ssh light-controller 'sh stream-deck-controller/install.sh'
```

Logs: `journalctl -u streamdock-console -f`. To run it by hand, stop the
service first, because only one program can drive the deck at a time:
`python3 ~/streamdock/console.py` (add `LOG_LEVEL=DEBUG` to see every event).

## `streamdock.py`

A single-file driver. It talks to `/dev/hidraw` directly, so it needs no
hidapi. Run it on its own for a self-test: it numbers the keys, labels the bar
panels, colours the knobs, and prints input events:

```sh
python3 ~/streamdock/streamdock.py
```

From Python:

```python
from streamdock import N4Pro, KeyPress, KnobTurn, KnobPress, BarTap, Swipe

with N4Pro(brightness=80) as deck:
    deck.set_key(1, "Strobe", bg="red")
    deck.set_key(2, image="logo.png")
    deck.set_bar(1, "Dimmer\n100%", bg="#222")
    deck.set_knob_colors(["red", "orange", "blue", "white"])
    deck.set_background("background.jpg")   # 800x480, shows between the keys

    for ev in deck.events():
        match ev:
            case KeyPress(key=k):          print("key", k)
            case KnobTurn(knob=n, delta=d): print("knob", n, d)
            case KnobPress(knob=n):        print("knob push", n)
            case BarTap(panel=p):          print("bar tap", p)
            case Swipe(direction=d):       print("swipe", d)
```

Numbering is physical and 1-based. Keys 1–5 are the top row and 6–10 the second
row. Bar panels and knobs are numbered 1–4 from left to right, and each knob
sits under the bar panel with the same number.

Other calls: `set_brightness()`, `set_knob_color()`, `set_knob_brightness()`,
`set_vibration()`, `clear()`, `sleep()`/`wake()`. To batch several draws into
one refresh, pass `commit=False` to each one and then call `deck.commit()`.

The driver sends the required keep-alive from a background thread. If the
device drops off USB, `events()` yields `Disconnected()`, waits for the device
to return, redraws everything, and then yields `Connected()`.

Two limits of the hardware: it can't report two keys held at once, and knob
pushes have no release event.
