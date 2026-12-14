#!/bin/sh
# Installs or updates Stepwise on a Mac:
#   curl -fsSL https://raw.githubusercontent.com/mmodi3/stepwise-releases/main/install.sh | sh
# It downloads the latest release's disk image with curl and copies Stepwise.app to /Applications
# (or ~/Applications when /Applications is not writable). Files curl downloads are not marked as
# downloaded from the internet, so the app opens without the "unidentified developer" block.
set -eu

repo="mmodi3/stepwise-releases"
[ "$(uname -s)" = "Darwin" ] || { echo "Stepwise's installer is for a Mac." >&2; exit 1; }

echo "Looking for the latest Stepwise…"
url="$(curl -fsSL "https://api.github.com/repos/$repo/releases/latest" \
  | grep -o '"browser_download_url": *"[^"]*\.dmg"' | head -1 | sed 's/.*"\(https[^"]*\)"/\1/')"
[ -n "$url" ] || { echo "No disk image in the latest release of $repo." >&2; exit 1; }

work="$(mktemp -d)"
mount="$work/mount"
cleanup() {
  hdiutil detach "$mount" -quiet -force > /dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

echo "Downloading ${url##*/}…"
curl -fL --progress-bar "$url" -o "$work/Stepwise.dmg"
mkdir "$mount"
hdiutil attach "$work/Stepwise.dmg" -readonly -nobrowse -quiet -mountpoint "$mount"

target="/Applications"
[ -w "$target" ] || { target="$HOME/Applications"; mkdir -p "$target"; }
if pgrep -xq stepwise-app; then
  echo "Quit Stepwise first, then run this again." >&2
  exit 1
fi
rm -rf "$target/Stepwise.app"
ditto "$mount/Stepwise.app" "$target/Stepwise.app"
xattr -dr com.apple.quarantine "$target/Stepwise.app" 2> /dev/null || true

echo "Stepwise is in $target. Opening it…"
open "$target/Stepwise.app"
