#!/bin/sh
# Install QLC+ and this repo's fixtures/workspace/service on the Pi.
# Run on the Pi from a copy of this qlcplus/ directory:  sh install.sh
set -eu
cd "$(dirname "$0")"

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y qlcplus

# User fixture definitions (QLC+ looks here in addition to the system library).
mkdir -p ~/.qlcplus/fixtures
cp fixtures/*.qxf ~/.qlcplus/fixtures/

# Only seed the workspace once: after that it's edited and saved from QLC+.
mkdir -p ~/qlcplus
if [ ! -e ~/qlcplus/rogues-gallery.qxw ]; then
    cp rogues-gallery.qxw ~/qlcplus/
fi

sudo cp qlcplus.service /etc/systemd/system/qlcplus.service
sudo systemctl daemon-reload
sudo systemctl enable qlcplus.service
sudo systemctl restart qlcplus.service
