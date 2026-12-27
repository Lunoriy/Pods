#!/bin/sh
# Installs Pods for the current user. --direct adds the direct connection to the iPhone, --remove uninstalls
set -eu
cd "$(dirname "$0")"
id=io.github.pods.Pods
data="${XDG_DATA_HOME:-$HOME/.local/share}"; bin="$HOME/.local/bin"
app="$data/pods-airpods"; icon="$data/icons/hicolor/512x512/apps/$id.png"; desktop="$data/applications/$id.desktop"; svg="$data/icons/hicolor/scalable/apps/$id.svg"
if [ "${1:-}" = "--remove" ]; then
  rm -rf "${app:?}/pods" "${app:?}/direct"; rm -f "$bin/pods" "$icon" "$svg" "$desktop" "$HOME/.config/autostart/$id.desktop"
  echo "Pods was removed."; exit 0
fi
python3 -c 'import gi; gi.require_version("Adw","1"); from gi.repository import Adw' || {
  echo "Missing packages: sudo pacman -S python-gobject libadwaita bluez libpulse"; exit 1; }
if [ -e "$bin/pods" ] && ! grep -q pods-airpods "$bin/pods"; then echo "$bin/pods belongs to another program."; exit 1; fi
mkdir -p "$app" "$bin" "$(dirname "$icon")" "$(dirname "$desktop")"
rm -rf "${app:?}/pods"; cp -r pods "$app/pods"
cp pods/assets/icon.png "$icon"
mkdir -p "$(dirname "$svg")"; cp pods/assets/icon.svg "$svg"
if [ "${1:-}" = "--direct" ]; then      # a Python folder of its own, nothing is added to the system
  want=pymobiledevice3==11.84.0         # direct_helper.py uses its insides, so exactly this version
  if command -v uv >/dev/null; then
    [ -x "$app/direct/bin/python" ] || uv venv --quiet --python "$(command -v python3)" "$app/direct"
    uv pip install --quiet --python "$app/direct/bin/python" "$want"
  else
    [ -x "$app/direct/bin/python" ] || python3 -m venv "$app/direct"
    "$app/direct/bin/python" -m pip install --quiet "$want"
  fi
fi
cat > "$bin/pods" <<EOF
#!/bin/sh
PYTHONPATH="$app" exec python3 -P -m pods "\$@"
EOF
chmod +x "$bin/pods"
cat > "$desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Pods
GenericName=AirPods control
Comment=Noise control, battery and settings for AirPods
Exec=$bin/pods
Icon=$id
Categories=AudioVideo;Audio;
Keywords=AirPods;ANC;Bluetooth;Battery;Transparency;
StartupNotify=true
Actions=anc;transparency;adaptive;

[Desktop Action anc]
Name=Noise Cancellation
Exec=$bin/pods --mode anc

[Desktop Action transparency]
Name=Transparency
Exec=$bin/pods --mode transparency

[Desktop Action adaptive]
Name=Adaptive
Exec=$bin/pods --mode adaptive
EOF
command -v update-desktop-database >/dev/null && update-desktop-database "$data/applications" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -qtf "$data/icons/hicolor" || true
echo "Done. Start Pods from the app menu or with: pods"
