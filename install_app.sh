#!/bin/sh
# Builds the app against your installed Cutefish toolkit and puts it in your
# home folder. Run again after updating any of the files.
#
#   sh install_app.sh            build and install
#   sh install_app.sh --update   the same, for updating (settings are kept)
#   sh install_app.sh --remove   take the app out and restore your icons
set -e
here=$(cd "$(dirname "$0")" && pwd)
app="$HOME/.local/share/cutefish-tint/app"
desktop="$HOME/.local/share/applications/cutefish-tint.desktop"
icon="$HOME/.local/share/icons/hicolor/scalable/apps/cutefish-tint.svg"

if [ "$1" = "--remove" ]; then
    if [ -f "$app/cutefish_tint_theme.py" ] && ! /usr/bin/python3 -B "$app/cutefish_tint_theme.py" restore; then
        echo "Could not restore your icons, so nothing was removed."
        exit 1
    fi
    rm -rf "$app"
    rm -f "$desktop" "$icon"
    echo "Removed. If you changed the Launchpad button, undo that with:"
    echo "  python3 cutefish_tint_launchpad.py undo"
    exit 0
fi

command -v g++ >/dev/null || { echo "A compiler is needed once:  sudo apt install g++"; exit 1; }
if [ ! -f /usr/include/cutefish-toolkit/ui/window.h ]; then
    echo "The Cutefish toolkit headers are not in /usr/include/cutefish-toolkit."
    echo "Send me the output of:  dpkg -L cutefish-toolkit | head -40"
    exit 1
fi
for file in app.cpp service.py engine.py theme.py launchpad.py; do
    [ -f "$here/cutefish_tint_$file" ] || { echo "Missing $here/cutefish_tint_$file"; exit 1; }
done

mkdir -p "$app" "$(dirname "$desktop")" "$(dirname "$icon")"
echo "Building (about a minute)..."
g++ -std=c++20 -O1 "$here/cutefish_tint_app.cpp" -o "$app/cutefish-tint-app.new" \
    -I/usr/include/cutefish-toolkit -I/usr/include/cutefish-toolkit-base \
    -lcutefish-toolkit -lcutefish-toolkit-base
mv "$app/cutefish-tint-app.new" "$app/cutefish-tint-app"
for file in service engine theme launchpad; do
    cp "$here/cutefish_tint_$file.py" "$app/"
done

cat > "$icon" <<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="#8b6cf6"/><stop offset="1" stop-color="#3b6fe8"/></linearGradient></defs>
<rect x="4" y="4" width="56" height="56" rx="16" fill="url(#g)"/>
<rect x="15" y="15" width="15" height="15" rx="4.5" fill="#fff"/>
<rect x="34" y="15" width="15" height="15" rx="4.5" fill="#fff" opacity=".65"/>
<rect x="15" y="34" width="15" height="15" rx="4.5" fill="#fff" opacity=".65"/>
<circle cx="41.500" cy="41.500" r="7.5" fill="#fff"/>
</svg>
SVG
cat > "$desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=Icon Tint
Comment=Tinted and dark icons
Exec="$app/cutefish-tint-app"
Icon=cutefish-tint
Categories=Settings;
ENTRY
if [ "$1" = "--update" ]; then
    echo "Updated. Close Icon Tint if it is open, open it again and press Apply."
else
    echo "Installed. Open \"Icon Tint\" from the launcher."
fi
