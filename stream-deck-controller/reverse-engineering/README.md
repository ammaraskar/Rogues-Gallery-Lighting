# VSD N4 Pro: reverse engineering notes

Status: **protocol understood, driver working.** Our unit has the same firmware
as the one [OpenCraft](https://github.com/shantanugoel/OpenCraft) measured, so
their notes apply directly. This file summarises what we need and records what
we checked on our own unit. For the measurements behind each fact, see OpenCraft's
[`docs/kb/streamdock-protocol.md`](https://github.com/shantanugoel/OpenCraft/blob/main/docs/kb/streamdock-protocol.md)
and [`docs/kb/n4-pro-hardware.md`](https://github.com/shantanugoel/OpenCraft/blob/main/docs/kb/n4-pro-hardware.md).

Sources:

- **OpenCraft** (Rust, macOS): device-specific, measured with a camera. The
  best reference by far. Its decoder fixtures (`crates/core/tests/fixtures/input/`)
  are real recordings from this model.
- **MiraboxSpace/StreamDock-Device-SDK**: the vendor SDK. The transport layer is
  a closed `libtransport.so`. The Python/C++ wrappers name the commands and the
  N4 Pro config bits. It lists N4 Pro as PIDs `0x1008`/`0x1021`. It does **not**
  list our VSD-branded `0x1023`.
- `mirajazz` / `opendeck-akp05` (Rust): `QUCMD` byte values captured from the vendor app.

## What we checked on our unit (2026-12-01, Pi 5 `light-controller`)

| Check | Result |
|---|---|
| `lsusb` | `5548:1023 HOTSPOTEKUSB HOTSPOTEKUSB HID DEMO`, serial `4251E878461D`, USB 2.0, MaxPower 450 mA |
| Interfaces | `input0` → `/dev/hidraw1`: vendor, EP 0x82 IN 512 B, EP 0x03 OUT 1024 B. `input1` → `/dev/hidraw2`: boot keyboard, 64 B |
| Firmware (feature report) | `V4.VSD N4 Pro.02.010`, the same as OpenCraft's unit. Feature report IDs 0, 1 and 2 all return it. |
| Raw hidraw works | Yes. Writes are 1025 bytes (report ID `0x00` + 1024). Reads are 512 bytes with no report ID in front. hidapi isn't needed. |
| Keep-alive | With `CONNECT` every 10 s the device stayed on the bus for the whole test (50 s, longer than the 35 s it lasts without one) |
| Input decoding | `streamdock.decode()` decodes all 36 OpenCraft recordings to the expected events |
| Display/knob output | **Not yet checked by eye**. Run `python3 ~/streamdock/streamdock.py` and confirm keys show 1–10 in order, bars show "Knob 1–4", knobs are red/green/blue/white. |

Note: the Pi logs a steady stream of `hwmon: Undervoltage detected!`, which
started before the deck was connected. The deck draws up to 450 mA, and it goes
through a GenesysLogic hub. If it disconnects at random, check the Pi's PSU and
use a powered hub.

## Wire format

Everything goes over the vendor HID interface (interface 0).

**Output** reports are `0x00` (report ID), then 1024 bytes:

```
"CRT" 00 00 <ASCII op> <args...> 00 00 ... (zero-padded to 1024)
```

| Op | Args | Effect |
|---|---|---|
| `DIS` | none | Wake/start. The **first** DIS after connect blanks the logo and starts the keep-alive timer. Later DIS calls count as a keep-alive. |
| `CONNECT` | none | Keep-alive. Send one at least every 15 s, or ~35 s after DIS the device drops USB and reboots to its logo. |
| `LIG` | `00 00 <0-100>` | Screen brightness. Values 0–15 all look the same, and 0 does **not** turn the screen off. |
| `CLE` | `00 00 00 <slot>` | Clear one slot. Slot `0xFF` clears all. Needs a following `STP`. |
| `CLE` | `00 00 'D' 'C'` | "Disconnected": shows the logo and stops the keep-alive timer |
| `STP` | none | Commit/refresh |
| `BAT` | `<len u32 BE> <slot>` | Image header. Then raw JPEG/PNG in 1024-byte chunks (each its own report, last one zero-padded). |
| `BGPIC` | `<len u32> <x u16> <y u16> <w u16> <h u16> 00 <layer>` (BE) | Background image (800×480, or a sub-rect). Chunks as for `BAT`. |
| `BGCLE` | `<area>` | Remove background: 1 = key area, 2 = touch bar area, 3 = all |
| `SETLB` | `r g b` ×4 | Knob ring colours, left→right. All black gives the rainbow effect. |
| `LBLIG` | `<0-100>` | Knob ring brightness (0 = off) |
| `HAN` | none | Sleep: screens and rings off, images kept. Wake with `LIG` (screens) and `DIS` (rings). |
| `QUCMD` | 6 bytes | Persistent config. Byte 3 = vibration (`0x11` on, `0xFF` off). Byte 1 = `0xFF` makes `DC` go dark instead of showing the logo. The vendor app sends `1F 11 00 <vib> 00 11`. Leave the other bytes alone. Bytes 2 and 4 are USB-related. |
| `LOG` | — | **Never send.** Writes the boot logo to flash and can brick the device. |

**Start sequence** (after every connect): `DIS`, `LIG n`, `CLE 0xFF`, `STP`,
then the images, then `STP`. Sending `STP` *before* the first `DIS` breaks
image display until a `CLE 0xFF`. After `DC`, wait at least 0.1 s before the
next `DIS`.

**Clean stop**: `CLE DC` then `HAN` leaves the device dark, and it doesn't drop
off the bus. Killing the process leaves the images up until the ~35 s timeout,
then the device reboots to its logo.

### Images

- Rotate everything **180°** before encoding (the panel is mounted upside down).
- JPEG and PNG both work. A PNG with alpha shows the background through it.
- Slot images over ~58 KB are silently ignored. Backgrounds of >1 MB work.
- Slots:

  ```
  keys   11 12 13 14 15     112×112 each
          6  7  8  9 10
  bar     1    2    3    4  176×112 each
  ```
  Slot 5 is unused.
- One 800×480 panel sits behind everything. The keys and bar panels are windows
  onto it. Upright top-left positions: key columns x = 6, 176, 346, 514, 682.
  Rows at y = 8 and 178. Bar panels at x = 0, 203, 406, 609, y = 358. `BGPIC`
  x/y are in the *rotated* frame: `x = 800 - ux - w`, `y = 480 - uy - h`.
- An image bigger than its slot is drawn anchored at the slot's bottom-right
  and extends up and left over its neighbours. A 785×112 image in slot 4 fills
  the whole touch bar.

**Input** reports are 512 bytes:

```
control:  "ACK" ?? ?? "OK" ?? ?? <code @9> <state @10> <x u16 BE @11>
touch:    "ACK" ?? "ARX" ... <x u16 @10> <y u16 @12>   (every ~35 ms while touching)
```

| Code | Meaning | State |
|---|---|---|
| `0x01`–`0x05` | Top row keys, left→right | 1 press / 0 release |
| `0x06`–`0x0A` | Second row keys | 1 / 0 |
| `0xA0/A1`, `0x50/51`, `0x90/91`, `0x70/71` | Knob 1–4 turn left/right | 0 |
| `0x37`, `0x35`, `0x33`, `0x36` | Knob 1–4 push (no release is sent) | 1 |
| `0x00` | Touch-bar finger down, x at byte 11 | 1 |
| `0x40`–`0x43` | Tap on bar panel 1–4 (on lift) | 0 |
| `0x38` / `0x39` | Swipe right / left (on lift) | 0 |
| `0xB2` | Lift, gesture not recognised | 0 |
| `0xFF` | Ack, ignore | |

Quirks that matter for a lighting controller:

- **No chords.** The device reports only one key at a time. A second key going
  down makes the device report a *release* of the first key, and nothing for the
  second key. So don't design "hold shift + key" interactions. Use knob pushes or
  pages instead.
- Holding a key gives no auto-repeat, only a press and a release.
- Knobs report each detent, up to ~60/s on a fast spin. They have no
  acceleration info.
- Each key press buzzes (vibration). It's switchable with `QUCMD`, and the
  setting persists in the device.
- Interface 1 is a USB keyboard. It sent nothing in OpenCraft's tests while
  driven over the vendor interface. It's probably used for the device's "no host
  software" mode.

## Tools here

- `probe.py`: stdlib-only raw poking. `info` (firmware), `listen [s]` (hex dump
  of every input report), `send OP HEXARGS`, `raw HEX...`. Copy it to the Pi
  and run it there.

## Open questions

- Is the image output right on our unit? (See the table above: needs eyes on it.)
- `QUCMD` bytes 0 (`LedFollowKeyLight`), 2 (`CheckUsbPower`), 4 (`ResetUsbReport`),
  5 (`EnableBootVideo`). Untested. Be careful with 2 and 4.
- Does interface 1 (keyboard) ever send anything? Running `probe.py`-style
  reads on `/dev/hidraw2` while the deck is unattended would tell us.
- The `MOD` command (mode switch on the N1) has never been sent to an N4 Pro.
