#!/usr/bin/env bash
# Install fonts-noto-cjk from the .deb in DIR when its SHA-256 is the expected one, or download it there first
# (3 attempts of at most 2 minutes; apt checks a download against the archive's signed index).
set -uo pipefail
dir=$1
expected=$2
mkdir -p "$dir"

digest() {
  sha256sum "$dir"/fonts-noto-cjk_*.deb 2> /dev/null | cut -d ' ' -f 1
}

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

[[ "$(digest)" == "$expected" ]] && install_package && exit 0
for attempt in 1 2 3; do
  if download_package && install_package; then
    # a new image brings a new package: it is downloaded in every run until action.yml names it
    found=$(digest)
    [[ "$found" == "$expected" ]] ||
      echo "::warning title=CJK_FONT_CHANGED::fonts-noto-cjk now has SHA-256 $found; update it in action.yml"
    exit 0
  fi
  echo "::warning::attempt $attempt to install fonts-noto-cjk failed or timed out"
done
echo "::error title=CJK_FONT_MISSING::fonts-noto-cjk could not be installed"
exit 1
