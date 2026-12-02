# Rogue's Gallery Stage Lighting

Documentation and code for Rogue's Gallery stage lighting.

## Architecture

The PKnight CR041R MK II sits on the local network as an sACN (E1.31) node with a
fixed IP of **192.168.1.80/24** (gateway 192.168.1.1). Lighting controllers send
sACN to it over Ethernet, and it outputs each universe as DMX512 on its XLR ports.
All house fixtures are daisy-chained on Port A.

The controller is a Raspberry Pi 5 running QLC+ at a fixed IP of
**192.168.1.81/24**. It's operated from a phone or laptop on the same network
(see [QLC+ on the Raspberry Pi](#qlc-on-the-raspberry-pi)).

```mermaid
flowchart TB
    subgraph net["🌐 Local network · 192.168.1.0/24"]
        direction LR
        phone(["📱 Phone / laptop<br/>web console"])
        pi(["🧠 <b>Raspberry Pi 5</b> · QLC+<br/>light-controller<br/>192.168.1.81"])
        console(["🎛️ Show console<br/>optional"])
        sw{{"🔀 Network switch"}}
        phone -.->|"web :9999"| pi
        pi -->|"sACN unicast · universe 1"| sw
        console -.->|"sACN · universe 1"| sw
    end

    node[["<b>PKnight CR041R MK II</b><br/>sACN ⇄ DMX node<br/>192.168.1.80<br/>───────────<br/>A: OUT · universe 1<br/>B–D: unused"]]

    subgraph u1["💡 Universe 1 · DMX daisy chain"]
        direction TB
        subgraph pars["Betopper LPC120 par · 8-ch"]
            direction LR
            par1["PAR 1<br/>addr 1 · ch 1–8"]
            par2["PAR 2<br/>addr 9 · ch 9–16"]
            par1 -- DMX --> par2
        end
        subgraph spiders["Betopper LM30A spider · 13-ch"]
            direction LR
            sp1["Spider 1<br/>addr 17 · ch 17–29"]
            sp2["Spider 2<br/>addr 30 · ch 30–42"]
            sp1 -- DMX --> sp2
        end
        beam["MINGJIE 120W beam · 12-ch<br/>addr 43 · ch 43–54"]
        pars -- DMX --> spiders
        spiders -- DMX --> beam
    end

    net <==>|"Ethernet · PoE"| node
    node == "Port A · DMX512" ==> u1

    classDef phoneC fill:#475569,stroke:#cbd5e1,stroke-width:2px,stroke-dasharray:5 3,color:#ffffff
    classDef piC fill:#1e3a8a,stroke:#93c5fd,stroke-width:2px,color:#ffffff
    classDef consoleC fill:#1e3a8a,stroke:#93c5fd,stroke-width:2px,stroke-dasharray:5 3,color:#ffffff
    classDef swC fill:#334155,stroke:#94a3b8,stroke-width:2px,color:#ffffff
    classDef nodeC fill:#f59e0b,stroke:#92400e,stroke-width:3px,color:#1c1917
    classDef parC fill:#fde68a,stroke:#b45309,stroke-width:2px,color:#1c1917
    classDef spiderC fill:#ddd6fe,stroke:#6d28d9,stroke-width:2px,color:#1c1917
    classDef beamC fill:#a5f3fc,stroke:#0e7490,stroke-width:2px,color:#1c1917
    class phone phoneC
    class pi piC
    class console consoleC
    class sw swC
    class node nodeC
    class par1,par2 parC
    class sp1,sp2 spiderC
    class beam beamC

    style net fill:#3b82f61a,stroke:#3b82f6,stroke-width:2px,stroke-dasharray:6 4
    style u1 fill:#f59e0b14,stroke:#f59e0b,stroke-width:2px,stroke-dasharray:6 4
    style pars fill:#fde68a33,stroke:#b45309
    style spiders fill:#ddd6fe33,stroke:#6d28d9

    %% links, in definition order:
    %% 0 phone->pi  1 pi->sw  2 console->sw  3 par1->par2  4 sp1->sp2
    %% 5 pars->spiders  6 spiders->beam  7 net<->node  8 node->u1
    linkStyle 0 stroke:#94a3b8,stroke-width:2px
    linkStyle 1,2 stroke:#3b82f6,stroke-width:2px
    linkStyle 3,4,5,6 stroke:#d97706,stroke-width:2px
    linkStyle 7 stroke:#3b82f6,stroke-width:3px
    linkStyle 8 stroke:#d97706,stroke-width:3px
```

The Pi sends sACN universe 1 to the node, and Port A sends it to the fixtures. A
show console can also send universe 1; Port A merges the two (LTP).

### Universes

| sACN universe | Node port | Direction | Carries                                         |
|---------------|-----------|-----------|-------------------------------------------------|
| 1             | A         | Out       | House fixtures (below), from the controller / console |

### DMX patch (universe 1)

| Fixture  | Model                  | Mode  | Address | Channels |
|----------|------------------------|-------|---------|----------|
| PAR 1    | Betopper LPC120        | 8-ch  | 1       | 1–8      |
| PAR 2    | Betopper LPC120        | 8-ch  | 9       | 9–16     |
| Spider 1 | Betopper LM30A spider  | 13-ch | 17      | 17–29    |
| Spider 2 | Betopper LM30A spider  | 13-ch | 30      | 30–42    |
| Beam     | MINGJIE 120W beam      | 12-ch | 43      | 43–54    |

## QLC+ on the Raspberry Pi

The lighting controller Pi (`light-controller`, Raspberry Pi 5, Debian 13) runs
[QLC+](https://www.qlcplus.org/) 5.3.1 headless as the `qlcplus` systemd service.
There are no arm64 packages upstream, so they're built on the Pi with
[qlcplus/build-qlcplus.sh](qlcplus/build-qlcplus.sh) and installed with
[qlcplus/install.sh](qlcplus/install.sh).

There's no display or editor on the Pi: operate it from the web console at
`http://192.168.1.81:9999`. Beats come from a USB mic on the Pi (Audio-Technica
AT2020USB+, via PipeWire): [aubio](https://aubio.org/) tracks them in
[qlcplus/auto-looks](qlcplus/auto-looks/auto_looks.py) and sends each one to QLC+
as MIDI clock on a virtual MIDI port (`snd-virmidi`, "VirMIDI 5-0"), which drives
all the beat-synced chases. QLC+'s own audio beat detection kept losing the beat.
To check the mic level and the beats QLC+ detects, open "Mic debug" in the web
console's top bar (`http://192.168.1.81:9997`).

The "Music Reactive (may strobe)" button (FX) hands the looks to
[qlcplus/auto-looks](qlcplus/auto-looks/auto_looks.py), which switches them with
the music's intensity (detection ported from
[scheb/sound-to-light-osc](https://github.com/scheb/sound-to-light-osc), MIT):
calm → Rainbow + Sweep slow, normal → Beat colours + Sweep beat, intense → Beat
colours + Scissor beat + a strobe burst, pause → Warm.

"All off" (FX; also on the stream deck and NSPanel) stops everything and resets
the console: [qlcplus/all-off](qlcplus/all-off/all_off.py) (the
`qlcplus-alloff` service) puts every slider, speed dial and the XY pad back to
its value in the workspace, clears the Simple Desk, and returns the spider
tilt and the beam's colour/gobo wheels to their defaults. QLC+ doesn't announce
a stop-all, so the service watches a dummy "All off sentinel" scene that only
stop-all stops.

The workspace is `~/qlcplus/rogues-gallery.qxw` on the Pi. It sends universe 1
as **unicast** sACN to the node (192.168.1.80). To change it, edit a copy in
QLC+ 5 on a PC (or regenerate it with
[qlcplus/make_workspace.py](qlcplus/make_workspace.py)), copy it to that path,
and `sudo systemctl restart qlcplus`.

## Devices

* 1× [PKnight CR041R MK II](#pknight-cr041r-mk-ii): 4-port sACN/Art-Net ⇄ DMX node
* 2× [Betopper LPC120 120W RGBW Par](#betopper-lpc120-120w-rgbw-par)
* 2× [Betopper LM30A 8x3W RGBW Mini Spider Moving Head](#betopper-lm30a-8x3w-rgbw-mini-spider-moving-head)
* 1× [MINGJIE 120W Moving Head Beam Light](#mingjie-120w-moving-head-beam-light)
* 1× [Sonoff NSPanel (US)](#sonoff-nspanel-us): wall controller
* 1× [VSD N4 Pro stream deck](#vsd-n4-pro-stream-deck): hands-on console for a DJ

### PKnight CR041R MK II

<img src="images/pknight-cr041r-mk2.png" alt="PKnight CR041R MK II with DMX ports A–D" width="400">

4-port Art-Net/sACN ⇄ DMX512 node. Connects DMX to the local network through
the sACN protocol.

| Setting     | Value                          |
|-------------|--------------------------------|
| IP          | 192.168.1.80                   |
| Subnet mask | 255.255.255.0                  |
| Gateway     | 192.168.1.1                    |

| Port | Direction | Protocol | Universe | Merge | Rate | Use            |
|------|-----------|----------|----------|-------|------|----------------|
| A    | Out       | sACN     | 1        | LTP   | 40   | House fixtures |
| B    | –         | –        | –        | –     | –    | Unused         |
| C    | –         | –        | –        | –     | –    | Unused         |
| D    | –         | –        | –        | –     | –    | Unused         |


### Betopper LPC120 120W RGBW Par

<img src="images/betopper-lpc120-par.png" alt="Betopper LPC120 par" width="400">

**8-channel mode** (in use):

| Ch | Function        | Value   | Effect                                         |
|----|-----------------|---------|------------------------------------------------|
| 1  | Master dimmer   | 0–255   | 0–100%                                         |
| 2  | Red             | 0–255   | 0–100%                                         |
| 3  | Green           | 0–255   | 0–100%                                         |
| 4  | Blue            | 0–255   | 0–100%                                         |
| 5  | White           | 0–255   | 0–100%                                         |
| 6  | Strobe          | 0–255   | Strobe speed, slow → fast (0 = no strobe)      |
| 7  | Effect          | 0–10    | DMX dimmer (direct RGBW control)               |
|    |                 | 11–50   | High CRI output, 7 color temperatures          |
|    |                 | 51–100  | Output of 16 colors                            |
|    |                 | 101–150 | Jump change of 16 colors                       |
|    |                 | 151–200 | Multicolor gradient                            |
|    |                 | 201–250 | Multicolor pulse                               |
|    |                 | 251–255 | Sound control, 9 colors                        |
| 8  | Effect parameter | –      | Depends on ch 7:                               |
|    |                 |         | High CRI: 0–36 color temp 1, 37–73 color temp 2, … (~37 per step) |
|    |                 |         | 16 colors: 0–15 color 1, 16–31 color 2, …      |
|    |                 |         | Jump / pulse: 0–255 speed, slow → fast         |
|    |                 |         | Sound: 0–30 SU01, 31–62 SU02, … (SU01–SU08 single colors, SU09 16 colors) |

Warm white: ch 1 = 255, ch 7 = 30 (High CRI), ch 8 = 18 (color temp 1).
The master dimmer (ch 1) has **no effect in High CRI mode**, so that mode can't be
dimmed. For dimmable whites, mix them on ch 2–5 in DMX mode (ch 7 = 0).

**4-channel mode:** 1 red, 2 green, 3 blue, 4 white (0–255 each).

### Betopper LM30A 8x3W RGBW Mini Spider Moving Head

<img src="images/betopper-lm30a-spider.png" alt="Betopper LM30A mini spider" width="400">

Two tilting rows of 4 LEDs. Each LED is a single color (R, G, B, W), so the
color channels dim individual beams rather than mixing one color.

**13-channel mode** (in use):

| Ch | Function          | Value   | Effect                                  |
|----|-------------------|---------|-----------------------------------------|
| 1  | Tilt, row 1       | 0–255   | 0°–135°                                 |
| 2  | Tilt, row 2       | 0–255   | 0°–135°                                 |
| 3  | Master dimmer     | 0–255   | 0–100%                                  |
| 4  | Strobe            | 0–9     | No strobe                               |
|    |                   | 10–255  | Strobe speed, slow → fast               |
| 5  | Red, row 1        | 0–255   | 0–100%                                  |
| 6  | Green, row 1      | 0–255   | 0–100%                                  |
| 7  | Blue, row 1       | 0–255   | 0–100%                                  |
| 8  | White, row 1      | 0–255   | 0–100%                                  |
| 9  | White, row 2      | 0–255   | 0–100%                                  |
| 10 | Blue, row 2       | 0–255   | 0–100%                                  |
| 11 | Green, row 2      | 0–255   | 0–100%                                  |
| 12 | Red, row 2        | 0–255   | 0–100%                                  |
| 13 | Special           | 0–129   | Not documented (0 = normal operation)   |
|    |                   | 130–199 | No function                             |
|    |                   | 200–249 | Reset (hold 3 s)                        |
|    |                   | 250–255 | Sound control, random                   |

Note: Row 2's colors run in reverse order (W, B, G, R).

### MINGJIE 120W Moving Head Beam Light

<img src="images/mingjie-120w-beam.png" alt="MINGJIE 120W beam moving head" width="400">

Pan/tilt beam with an 8-colour wheel, an 8-slot gobo wheel and a rotating
3-facet prism. Set to **d043** on its display (DMX address 43). In QLC+ it's
the "MINGJIE 120W Beam Moving Head" fixture
([qlcplus/fixtures](qlcplus/fixtures/MINGJIE-120W-Beam.qxf)), named "Beam (centre)".

**12-channel mode** (in use):

| Ch | Function          | Value   | Effect                                     |
|----|-------------------|---------|--------------------------------------------|
| 1  | Pan               | 0–255   | Coarse (540° range, assumed)               |
| 2  | Pan fine          | 0–255   | Fine                                       |
| 3  | Tilt              | 0–255   | Coarse (270° range, assumed)               |
| 4  | Tilt fine         | 0–255   | Fine                                       |
| 5  | Motor speed       | 0–255   | Pan/tilt speed, fast → slow (0 = fastest)  |
| 6  | Dimmer            | 0–255   | 0–100%                                     |
| 7  | Strobe            | 0       | No strobe                                  |
|    |                   | 1–255   | Strobe, slow → fast                        |
| 8  | Color             | 0–15    | White                                      |
|    |                   | 16–31   | Red                                        |
|    |                   | 32–47   | Green                                      |
|    |                   | 48–63   | Blue                                       |
|    |                   | 64–79   | Purple                                     |
|    |                   | 80–95   | Yellow                                     |
|    |                   | 96–111  | Orange                                     |
|    |                   | 112–127 | Cyan                                       |
|    |                   | 128–255 | Auto color cycle, slow → fast              |
| 9  | Gobo              | 0–15    | Open (plain beam)                          |
|    |                   | 16–31   | Circle                                     |
|    |                   | 32–47   | Squiggle                                   |
|    |                   | 48–63   | Cross                                      |
|    |                   | 64–79   | Flower                                     |
|    |                   | 80–95   | Star                                       |
|    |                   | 96–111  | Galaxy                                     |
|    |                   | 112–127 | Flower 2                                   |
|    |                   | 128–255 | Auto gobo cycle, slow → fast               |
| 10 | Prism             | 0–99    | Prism off                                  |
|    |                   | 100–127 | Prism on (static)                          |
|    |                   | 128–255 | Prism rotation, slow → fast                |
| 11 | Auto mode         | 0–50    | DMX control (other channels active)        |
|    |                   | 51–100  | Slow auto-run                              |
|    |                   | 101–255 | Sound active                               |
| 12 | System reset      | 250–255 | Reset (hold 5 s)                           |

In QLC+:

* **Colour looks** (and Rainbow / Beat colours) put the beam on its nearest
  wheel colour: Amber → Orange, Pink → Purple. The left/right splits and
  ping-pong leave it out, and House looks leave it dark. The wheels snap to a
  slot instead of fading through the colours in between.
* **Movement:** the Sweep chases pan it side to side and the Scissor chases
  swing it corner to corner, alongside the spiders' tilt. These positions are
  placeholders until it's hung (`BEAM_PAN_*` / `BEAM_TILT_*` in
  [make_workspace.py](qlcplus/make_workspace.py)).
* **Strobe (hold)** strobes it too.
* **Spotlight page** (second page in the web console's top bar): an XY pad to
  aim it, "Beam on" with its own dimmer, and colour, gobo and prism buttons.
  A running Sweep/Scissor overrides the pad; when it stops, the beam goes back
  to where the pad was left.

### Sonoff NSPanel (US)

<img src="images/sonoff-nspanel.png" alt="Sonoff NSPanel wall panel" width="250">

Wall panel for turning the house lights on without the web console. Runs
custom ESPHome firmware ([sonoff-nspanel](sonoff-nspanel/README.md)) that talks
to QLC+ on the Pi over its web API.

| Setting     | Value                              |
|-------------|------------------------------------|
| IP          | DHCP (`nspanel.local`)             |
| Web page    | `http://nspanel.local` (firmware upload) |
| Fallback AP | "Stage Lights Panel"               |

* Either hardware button: lights off → Warm; on → All off.
* Screen: Warm / Neutral (High CRI, dimmable via the slider), Music (auto-looks),
  colour strip and brightness slider.

### VSD N4 Pro stream deck

10 LCD keys, a 4-panel touch bar and 4 push-knobs with RGB rings, plugged into
the Pi's USB. Its `streamdock-console` service drives QLC+ over the web API:
looks, colour and movement speeds, brightness, strobe and music mode. The layout
and setup are in [stream-deck-controller](stream-deck-controller/README.md), and
the USB protocol notes are in
[stream-deck-controller/reverse-engineering](stream-deck-controller/reverse-engineering/README.md).
