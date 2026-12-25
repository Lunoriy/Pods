#!/usr/bin/env bash
# Smoother control of the iPhone: lets Bluetooth LE devices talk every 15 ms instead of every 30 to 50 ms.
# Changes two lines in /etc/bluetooth/main.conf and restarts Bluetooth. Undo with: sudo ./faster-bluetooth.sh --undo
set -euo pipefail
conf=${CONF:-/etc/bluetooth/main.conf}
[[ -w $conf ]] || { echo "Please run with sudo."; exit 1; }
if [[ ${1:-} == --undo ]]; then
  sed -i -E '/^\[LE\]/,/^\[[^L]/ s/^(M(in|ax)ConnectionInterval=)12$/#\1/' "$conf"
else
  grep -qE '^(Min|Max)ConnectionInterval=' "$conf" && { echo "A connection interval is already set in $conf, nothing changed."; exit 0; }
  [[ -e $conf.before-pods ]] || cp -p "$conf" "$conf.before-pods"
  sed -i -E '/^\[LE\]/,/^\[[^L]/ { /^#?M(in|ax)ConnectionInterval=/d }' "$conf"
  if grep -q '^\[LE\]' "$conf"; then
    sed -i '/^\[LE\]/a MinConnectionInterval=12\nMaxConnectionInterval=12' "$conf"
  else
    printf '\n[LE]\nMinConnectionInterval=12\nMaxConnectionInterval=12\n' >> "$conf"
  fi
fi
[[ -n ${CONF:-} ]] || systemctl restart bluetooth
echo "Done. Bluetooth devices reconnect in a few seconds."
