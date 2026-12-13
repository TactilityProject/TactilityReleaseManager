#!/usr/bin/env sh
# Adds the release manager to the applications of the Linux desktop (GNOME, KDE and others).
# File managers such as GNOME Files open shell scripts in an editor instead of running them.
set -e
case "$(uname -s)" in
    Linux|FreeBSD|OpenBSD|NetBSD) ;;
    *) echo "Desktop entries are for Linux and BSD desktops. On macOS and Windows, run start.sh or start.cmd." >&2; exit 1 ;;
esac
root="$(cd "$(dirname "$0")" && pwd)"
target="${XDG_DATA_HOME:-$HOME/.local/share}/applications/tactility-release-manager.desktop"
mkdir -p "$(dirname "$target")"
cat > "$target" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Release Manager
Keywords=Tactility;tt;release;
Comment=Releases of Tactility and TactilityApps
Exec="$root/start.sh"
Path=$root
Icon=$root/logo.svg
Terminal=false
Categories=Development;
DESKTOP
echo "Installed $target"
