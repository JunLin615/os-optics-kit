#!/usr/bin/env bash
# Install fonts-noto-cjk from the .deb in DIR, or download it there first (3 attempts of at most 2 minutes).
set -uo pipefail
dir=$1
mkdir -p "$dir"

install_package() {
  compgen -G "$dir/fonts-noto-cjk_*.deb" > /dev/null &&
    sudo dpkg --install "$dir"/fonts-noto-cjk_*.deb &&
    fc-list ':lang=zh-cn' family | grep 'Noto Sans CJK' > /dev/null
}

download_package() {
  rm -f "$dir"/*.deb
  sudo timeout --kill-after=5 60 apt-get update -q &&
    (cd "$dir" && timeout --kill-after=5 120 apt-get download -q fonts-noto-cjk)
}

install_package && exit 0
for attempt in 1 2 3; do
  if download_package && install_package; then exit 0; fi
  echo "::warning::attempt $attempt to install fonts-noto-cjk failed or timed out"
done
echo "::error title=CJK_FONT_MISSING::fonts-noto-cjk could not be installed"
exit 1
