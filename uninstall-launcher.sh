#!/usr/bin/env sh
# Removes the release manager from the applications of the Linux desktop, as added by install-launcher.sh.
set -e
case "$(uname -s)" in
    Linux|FreeBSD|OpenBSD|NetBSD) ;;
    *) echo "Desktop entries are for Linux and BSD desktops." >&2; exit 1 ;;
esac
target="${XDG_DATA_HOME:-$HOME/.local/share}/applications/tactility-release-manager.desktop"
if [ -f "$target" ]; then
    rm "$target"
    echo "Removed $target"
else
    echo "Not installed: $target doesn't exist"
fi
