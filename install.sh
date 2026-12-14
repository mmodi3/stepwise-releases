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

# A short `stepwise` command, so that a coding agent can hand a task to the app. It is ours only
# while it has the marker below; one that someone else wrote is left alone.
bin="$HOME/.local/bin"
wrapper="$bin/stepwise"
marker="# Installed by the Stepwise installer"
if [ ! -e "$wrapper" ] || grep -q "^$marker" "$wrapper" 2> /dev/null; then
  mkdir -p "$bin"
  printf '#!/bin/sh\n%s\nexec "%s/Stepwise.app/Contents/MacOS/stepwise-app" "$@"\n' \
    "$marker" "$target" > "$wrapper.new"
  chmod 755 "$wrapper.new"
  mv -f "$wrapper.new" "$wrapper"
  case ":$PATH:" in
    *":$bin:"*) ;;
    *) echo "To use the stepwise command, add $bin to your PATH: export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
  esac
else
  echo "Left $wrapper alone: it is not Stepwise's."
fi

# Teach Claude Code and Kiro to hand a plan over, where they are installed. Our files only: the
# command leaves one that someone else wrote alone. Undo: delete the file.
app="$target/Stepwise.app/Contents/MacOS/stepwise-app"
for agent in claude kiro; do
  [ -d "$HOME/.$agent" ] || continue
  case "$agent" in
    claude) file="$HOME/.claude/skills/stepwise/SKILL.md" ;;
    kiro) file="$HOME/.kiro/steering/stepwise.md" ;;
  esac
  if "$app" install-skill "--$agent" > /dev/null 2>&1; then
    echo "Added the stepwise skill for $agent ($file). To undo, delete that file."
  else
    echo "Left $file alone: it is not Stepwise's. Run: stepwise install-skill --$agent --force"
  fi
done

echo "Stepwise is in $target. Opening it…"
open "$target/Stepwise.app"
