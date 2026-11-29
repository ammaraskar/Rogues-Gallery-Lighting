#!/bin/bash
# Build QLC+ 5 arm64 .debs on the Pi from an upstream release tag. Upstream only
# publishes amd64 packages. Takes ~45 min on a Pi 5; the .debs land in ~/build.
# Usage: bash build-qlcplus.sh [tag]     (default QLC+_5.3.1)
set -euo pipefail
TAG="${1:-QLC+_5.3.1}"

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    git build-essential fakeroot debhelper devscripts cmake pkg-config \
    libasound2-dev libfftw3-dev libftdi1-dev libsndfile1-dev libudev-dev \
    libusb-1.0-0-dev libxml2-utils shared-mime-info \
    qt6-base-dev qt6-multimedia-dev qt6-serialport-dev qt6-websockets-dev \
    qt6-declarative-dev qt6-3d-dev qt6-tools-dev qt6-tools-dev-tools qt6-svg-dev \
    qt6-l10n-tools qml6-module-qtqml-workerscript qml6-module-qtquick-controls \
    qml6-module-qtquick-dialogs qml6-module-qtquick-layouts \
    qml6-module-qtquick-templates qml6-module-qtquick-window

mkdir -p ~/build && cd ~/build
rm -rf qlcplus
git clone --depth 1 --branch "$TAG" https://github.com/mcallegari/qlcplus.git
cd qlcplus

# Same as upstream's create-deb.sh for the v5 flavour (qlcplus5 + qlcplus-data),
# but 3 jobs instead of --jobs=auto: 4 parallel compiles can exhaust 2 GB of RAM.
cp debian/changelog-v5 debian/changelog
dpkg-buildpackage -rfakeroot -I.git --jobs=3 -us -uc -b
ls -1 ~/build/*.deb
