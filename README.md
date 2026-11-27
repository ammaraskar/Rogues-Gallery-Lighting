# Rogue's Gallery Stage Lighting

Documentation and code for Rogue's Gallery stage lighting.

## Architecture

The PKnight CR041R MK II sits on the local network as an sACN (E1.31) node with a
fixed IP of **192.168.1.80/24** (gateway 192.168.1.1). Lighting controllers send
sACN to it over Ethernet, and it outputs each universe as DMX512 on its XLR ports.
All house fixtures are daisy-chained on Port A.

```mermaid
flowchart TB
    subgraph net["🌐 Local network · 192.168.1.0/24"]
        direction LR
        ctrl(["🧠 House-lights controller<br/>ub5_bridge.py · Pi / PC"])
        console(["🎛️ Show console<br/>optional"])
        sw{{"🔀 Network switch"}}
        ctrl <-->|"sACN: universe 2 in<br/>universe 1 out"| sw
        console -.->|"sACN · universe 1"| sw
    end

    ub5[/"🎚️ LTech UB5 wall panel<br/>scene keys A–D"/]

    node[["<b>PKnight CR041R MK II</b><br/>sACN ⇄ DMX node<br/>192.168.1.80<br/>───────────<br/>A: OUT · universe 1<br/>B: IN · universe 2<br/>C/D: unused"]]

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
        pars -- DMX --> spiders
    end

    net <==>|"Ethernet · PoE"| node
    ub5 -- "DMX512 → Port B" --> node
    node == "Port A · DMX512" ==> u1

    classDef ctrlC fill:#1e3a8a,stroke:#93c5fd,stroke-width:2px,color:#ffffff
    classDef consoleC fill:#1e3a8a,stroke:#93c5fd,stroke-width:2px,stroke-dasharray:5 3,color:#ffffff
    classDef swC fill:#334155,stroke:#94a3b8,stroke-width:2px,color:#ffffff
    classDef ub5C fill:#111827,stroke:#a855f7,stroke-width:3px,color:#ffffff
    classDef nodeC fill:#f59e0b,stroke:#92400e,stroke-width:3px,color:#1c1917
    classDef parC fill:#fde68a,stroke:#b45309,stroke-width:2px,color:#1c1917
    classDef spiderC fill:#ddd6fe,stroke:#6d28d9,stroke-width:2px,color:#1c1917
    class ctrl ctrlC
    class console consoleC
    class sw swC
    class ub5 ub5C
    class node nodeC
    class par1,par2 parC
    class sp1,sp2 spiderC

    style net fill:#3b82f61a,stroke:#3b82f6,stroke-width:2px,stroke-dasharray:6 4
    style u1 fill:#f59e0b14,stroke:#f59e0b,stroke-width:2px,stroke-dasharray:6 4
    style pars fill:#fde68a33,stroke:#b45309
    style spiders fill:#ddd6fe33,stroke:#6d28d9

    %% links, in definition order:
    %% 0 ctrl<->sw  1 console->sw  2 par1->par2  3 sp1->sp2  4 pars->spiders
    %% 5 net<->node  6 ub5->node  7 node->u1
    linkStyle 0,1 stroke:#3b82f6,stroke-width:2px
    linkStyle 2,3,4 stroke:#d97706,stroke-width:2px
    linkStyle 5 stroke:#3b82f6,stroke-width:3px
    linkStyle 6 stroke:#a855f7,stroke-width:3px
    linkStyle 7 stroke:#d97706,stroke-width:3px
```

Pressing a scene key on the UB5 sends DMX into Port B, which the node publishes
on sACN universe 2. The house-lights controller ([ub5_bridge.py](ub5_bridge.py))
recognizes the key and renders the matching preset on universe 1, which Port A
sends to the fixtures. A show console can also send universe 1; Port A merges
the two (LTP).

### Universes

| sACN universe | Node port | Direction | Carries                                         |
|---------------|-----------|-----------|-------------------------------------------------|
| 1             | A         | Out       | House fixtures (below), from the controller / console |
| 2             | B         | In        | UB5 wall panel output, read by the controller   |

### DMX patch (universe 1)

| Fixture  | Model                  | Mode  | Address | Channels |
|----------|------------------------|-------|---------|----------|
| PAR 1    | Betopper LPC120        | 8-ch  | 1       | 1–8      |
| PAR 2    | Betopper LPC120        | 8-ch  | 9       | 9–16     |
| Spider 1 | Betopper LM30A spider  | 13-ch | 17      | 17–29    |
| Spider 2 | Betopper LM30A spider  | 13-ch | 30      | 30–42    |

## Devices

* 1× [PKnight CR041R MK II](#pknight-cr041r-mk-ii): 4-port sACN/Art-Net ⇄ DMX node
* 1× [LTech UB5 RGBWY Wall Panel](#ltech-ub5-rgbwy-wall-panel): wall panel; scene keys A–D pick presets
* 2× [Betopper LPC120 120W RGBW Par](#betopper-lpc120-120w-rgbw-par)
* 2× [Betopper LM30A 8x3W RGBW Mini Spider Moving Head](#betopper-lm30a-8x3w-rgbw-mini-spider-moving-head)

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
| B    | In        | sACN     | 2        | –     | –    | UB5 wall panel |
| C    | –         | –        | –        | –     | –    | Unused         |
| D    | –         | –        | –        | –     | –    | Unused         |


### LTech UB5 RGBWY Wall Panel

<img src="images/ltech-ub5.png" alt="LTech UB5 wall panel" width="300">

Touch wall panel with a DMX512 output, wired into CR041R Port B. It runs on
12–24 V DC from screw terminals.

| Control (top to bottom)  | Function                                     |
|--------------------------|----------------------------------------------|
| 1 2 3 4 (ZONE)           | Select which zone(s) the wheel and slider change |
| Icon keys                | Built-in effect modes, RGB and white modes   |
| Color wheel + ⏻         | Pick a color; center button turns the panel on/off |
| Slider                   | Color temperature / brightness              |
| A B C D (SCENE)          | Recall a stored scene                        |

**DMX output:** 5 channels per zone (R, G, B, W, Y). Zones 1–4 make a
20-channel block (zone 1 = ch 1–5 … zone 4 = ch 16–20), and the panel repeats
that block across the whole universe. Changes fade smoothly over about 1–2 s.
"Off" sends all zeros.

**Scene keys → presets** (via [ub5_bridge.py](ub5_bridge.py)):

| Key | Preset                 | Lights                                          |
|-----|------------------------|-------------------------------------------------|
| A   | House lights, warm     | PARs High CRI white, color temp step 1; spiders off |
| B   | House lights, neutral  | PARs High CRI white, step 4; spiders off        |
| C   | House lights, cool     | PARs High CRI white, step 7; spiders off        |
| D   | Stage show             | PARs built-in color jump; spiders sweep and strobe |
| ⏻ off | Off                  | Blackout                                        |

In house mode (A–C), the PARs follow the color wheel and slider live:

* **Slider:** brightness. The panel's slider moves the balance between its W and
  Y channels (their total stays the same). The all-Y end, where the scenes are
  stored, is full brightness.
* **Wheel:** color. A change to R/G/B away from the scene's stored values shows
  that color, dimmed by the slider.

At full brightness the PARs use real High CRI. High CRI can't be dimmed, so when
dimmed they switch to an RGBW mix that imitates the same color temperature
(`PAR_CT_RGBW` in the script). Tune a mix with
`uv run ub5_bridge.py --bind <IP> --dest <node IP> --compare STEP [--mix R,G,B,W]`,
which puts High CRI on PAR 1 and the mix on PAR 2. Turning the panel on into
anything other than a scene comes up in house warm (A) at the slider's brightness. PAR 1 follows zone 1 and PAR 2 follows zone 2.
Pressing the scene key again returns to its preset white. High CRI mode can't be
dimmed, so house whites are always at full brightness.

The panel sends the colors of the stored scene, not the key itself. The
controller recognizes each key by those colors, learned once with
`uv run ub5_bridge.py --bind <IP> --learn` and saved in
[ub5_presets.json](ub5_presets.json). Each key must hold a different scene.
Re-run `--learn` if the scenes are changed in the LTECH app. The panel fades
linearly between scenes, so the controller works out which scene it's heading
for early in the fade and switches within about 0.25 s.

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

Row 2's colors run in reverse order (W, B, G, R). Keep ch 13 at 0, so a stray value
can't reset the fixture or switch it to sound mode.
