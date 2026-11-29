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

# User fixture definitions (QLC+ looks here in addition to the system library).
mkdir -p ~/.qlcplus/fixtures
cp fixtures/*.qxf ~/.qlcplus/fixtures/

# Only seed the workspace once: after that it's edited and saved from QLC+.
mkdir -p ~/qlcplus
cp stage-2d.png ~/qlcplus/  # 2D monitor background, referenced by the workspace
if [ ! -e ~/qlcplus/rogues-gallery.qxw ]; then
    cp rogues-gallery.qxw ~/qlcplus/
fi

sudo cp qlcplus.service /etc/systemd/system/qlcplus.service
sudo systemctl daemon-reload
sudo systemctl enable qlcplus.service
sudo systemctl restart qlcplus.service
