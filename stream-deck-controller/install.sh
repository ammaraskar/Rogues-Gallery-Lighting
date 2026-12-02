#!/bin/sh
# Install the stream deck lighting console on the Pi.
# Run on the Pi from a copy of this stream-deck-controller/ directory:  sh install.sh
# Needs the QLC+ workspace from qlcplus/make_workspace.py (Speed frame, FX master).
set -eu
cd "$(dirname "$0")"

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3-pil python3-websockets fonts-dejavu-core

# hidraw nodes are root-only by default.
sudo cp 70-streamdock.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --action=change --subsystem-match=hidraw
id -nG | grep -qw plugdev || sudo usermod -aG plugdev "$(id -un)"

mkdir -p ~/streamdock
# (skip when run from ~/streamdock itself: cp refuses to copy a file onto itself)
if [ "$(pwd -P)" != "$(cd ~/streamdock && pwd -P)" ]; then
    cp streamdock.py console.py ~/streamdock/
fi

sudo cp streamdock-console.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable streamdock-console.service
sudo systemctl restart streamdock-console.service
