#!/bin/sh
# Install QLC+ 5 and this repo's fixtures/workspace/service on the Pi.
# Run on the Pi from a copy of this qlcplus/ directory:  sh install.sh
# Build the packages first (no upstream arm64 builds):  bash build-qlcplus.sh
set -eu
cd "$(dirname "$0")"

# Debian's own qlcplus 4.x packages split files differently from upstream's and
# block qlcplus-data from installing, so remove them first.
if dpkg-query -W -f='${Version}' qlcplus-data 2>/dev/null | grep -q -- '-1$'; then
    sudo dpkg -r qlcplus qlcplus-data
fi
# qt6-svg-plugins: QLC+ 5's interface icons are SVGs.
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y qt6-svg-plugins \
    ~/build/qlcplus-data_5.*_all.deb ~/build/qlcplus5_5.*_arm64.deb

# Audio beat detection from a USB mic: QLC+ 5 records through a PulseAudio
# socket, so run PipeWire in ammar's user session, kept alive without a login.
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    pipewire pipewire-pulse wireplumber pulseaudio-utils
sudo loginctl enable-linger "$(id -un)"
systemctl --user enable --now pipewire.socket pipewire-pulse.socket wireplumber.service

# User fixture definitions (QLC+ looks here in addition to the system library).
mkdir -p ~/.qlcplus/fixtures
cp fixtures/*.qxf ~/.qlcplus/fixtures/

# Only seed the workspace once: after that it's edited and saved from QLC+.
mkdir -p ~/qlcplus
cp stage-2d.png ~/qlcplus/  # 2D monitor background, referenced by the workspace
if [ ! -e ~/qlcplus/rogues-gallery.qxw ]; then
    cp rogues-gallery.qxw ~/qlcplus/
fi

# Mic & beat debug page on :9997, linked from the QLC+ web console's top bar.
# The page HTML belongs to the qlcplus5 package, so re-run this after reinstalling it.
mkdir -p ~/qlcplus/mic-debug
cp mic-debug/server.py mic-debug/index.html ~/qlcplus/mic-debug/
WEB=/usr/share/qlcplus/web/webaccess-v5.html
if ! grep -q "Mic debug" "$WEB"; then
    sudo sed -i 's|\(<a class="nav-btn" href="/config">Configuration</a>\)|\1\n          <a class="nav-btn" href="#" onclick="location.href=location.protocol+'"'"'//'"'"'+location.hostname+'"'"':9997/'"'"';return false;">Mic debug</a>|' "$WEB"
fi

# Music analysis (qlcplus-auto): aubio beat clock -> QLC+ via a virtual MIDI port,
# plus auto looks from the music's intensity. The workspace expects the port as
# "VirMIDI 5-0", so pin snd-virmidi to card 5 and load it at boot.
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3-numpy python3-websockets python3-aubio
echo "options snd-virmidi index=5 midi_devs=1" | sudo tee /etc/modprobe.d/snd-virmidi.conf >/dev/null
echo snd-virmidi | sudo tee /etc/modules-load.d/snd-virmidi.conf >/dev/null
sudo modprobe snd-virmidi
mkdir -p ~/qlcplus/auto-looks
cp auto-looks/auto_looks.py ~/qlcplus/auto-looks/

# "All off" also resets the console (qlcplus-alloff): sliders, speed dials, XY pad,
# Simple Desk and held wheel/tilt values.
mkdir -p ~/qlcplus/all-off
cp all-off/all_off.py ~/qlcplus/all-off/

sudo cp qlcplus.service qlcplus-debug.service qlcplus-auto.service qlcplus-alloff.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable qlcplus.service qlcplus-debug.service qlcplus-auto.service qlcplus-alloff.service
sudo systemctl restart qlcplus.service qlcplus-debug.service qlcplus-auto.service qlcplus-alloff.service
