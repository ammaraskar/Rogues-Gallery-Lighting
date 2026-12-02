#!/usr/bin/env python3
"""Low-level probe for the VSD N4 Pro over raw /dev/hidraw (stdlib only).

Usage (on the Pi):
  probe.py info                  # find the device, print firmware version
  probe.py listen [seconds]      # start the device and dump every input report
  probe.py send OP [hexbytes]    # start, then send one CRT command, e.g. `send LIG 000032`
  probe.py raw HEX...            # send raw 1024-byte reports (no start sequence)

Every command is a 1025-byte output report: report ID 0x00, "CRT\\0\\0", an
ASCII op code, its arguments, zero padding. See ../reverse-engineering/README.md.
"""
import fcntl
import glob
import os
import select
import sys
import time

VID, PID = 0x5548, 0x1023
OUT_SIZE = 1024
IN_SIZE = 512


def find_vendor_hidraw():
    """The vendor interface is USB interface 0 (input0); interface 1 is a keyboard."""
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent = open(os.path.join(path, "device/uevent")).read()
        if f"{VID:08X}:{PID:08X}" in uevent.upper() and "/input0" in uevent:
            return "/dev/" + os.path.basename(path)
    raise SystemExit("N4 Pro vendor interface not found")


def hidiocgfeature(length):
    # _IOC(_IOC_READ|_IOC_WRITE, 'H', 0x07, len)
    return (3 << 30) | (length << 16) | (ord("H") << 8) | 0x07


def get_feature(fd, report_id, length=512):
    buf = bytearray(length)
    buf[0] = report_id
    n = fcntl.ioctl(fd, hidiocgfeature(length), buf)
    return bytes(buf[:n])


def cmd(op: bytes, args: bytes = b"") -> bytes:
    body = b"CRT\x00\x00" + op + args
    return b"\x00" + body.ljust(OUT_SIZE, b"\x00")


def start(fd):
    os.write(fd, cmd(b"DIS"))
    os.write(fd, cmd(b"LIG", b"\x00\x00\x64"))
    os.write(fd, cmd(b"CLE", b"\x00\x00\x00\xff"))
    os.write(fd, cmd(b"STP"))


def fmt(report: bytes) -> str:
    end = len(report.rstrip(b"\x00")) or 1
    head = report[:max(end, 14)]
    ascii_ = "".join(chr(b) if 32 <= b < 127 else "." for b in head)
    return f"{head.hex(' ')}  |{ascii_}|"


def listen(fd, seconds):
    deadline = time.monotonic() + seconds
    last_ka = time.monotonic()
    while time.monotonic() < deadline:
        if time.monotonic() - last_ka > 10:
            os.write(fd, cmd(b"CONNECT"))
            last_ka = time.monotonic()
        r, _, _ = select.select([fd], [], [], 0.5)
        if r:
            data = os.read(fd, IN_SIZE)
            print(f"{time.monotonic():.3f} len={len(data)} {fmt(data)}", flush=True)


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    dev = find_vendor_hidraw()
    fd = os.open(dev, os.O_RDWR)
    what = sys.argv[1]
    if what == "info":
        print("device:", dev)
        for rid in (0x00, 0x01, 0x02):
            try:
                print(f"feature 0x{rid:02x}:", fmt(get_feature(fd, rid)))
            except OSError as e:
                print(f"feature 0x{rid:02x}: {e}")
    elif what == "listen":
        start(fd)
        listen(fd, float(sys.argv[2]) if len(sys.argv) > 2 else 30)
    elif what == "send":
        start(fd)
        args = bytes.fromhex(sys.argv[3]) if len(sys.argv) > 3 else b""
        os.write(fd, cmd(sys.argv[2].encode(), args))
        listen(fd, 3)
    elif what == "raw":
        for h in sys.argv[2:]:
            os.write(fd, b"\x00" + bytes.fromhex(h).ljust(OUT_SIZE, b"\x00"))
        listen(fd, 3)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
