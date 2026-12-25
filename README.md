<img src="pods/assets/icon.png" width="96" align="left" alt="">

# Pods

AirPods control for Linux with an iOS-style interface, plus iPhone screen mirroring. GTK 4, libadwaita, Python.

<br clear="left">

## Features

- Detects the model from its Bluetooth product ID
- Battery of both buds and the case, noise control modes, Conversation Awareness and other AirPods settings
- Scenes (Focus, Outside, Talk, Sleep), now-playing card, Music Auto (ANC while music plays)
- Head gestures (nod to pause, shake to skip), locate a bud by sound, estimated time left
- iPhone screen mirroring through UxPlay, and file/text exchange through a QR code
- Light and dark mode

## Install

Requires `python-gobject`, `libadwaita`, `bluez`, `libpulse`. Optional: `uxplay` (mirroring), `qrencode` (file exchange).

```sh
./install.sh           # install for the current user
./install.sh --remove  # uninstall
```

`pods --demo` runs with simulated AirPods. Shortcuts: `pods --mode next|anc|transparency|adaptive|off`, `pods --battery`.
Tests: `python3 -m unittest discover -s tests`

## Product pictures

No Apple imagery is included; the app shows a neutral placeholder. You can add your own PNGs to `pods/assets/apple/`,
named `<model>-hero.png`, `-left.png`, `-right.png`, `-case.png` (model: `1`, `2`, `3`, `4`, `5`, `pro1`, `pro2`, `pro3`,
`max`, `max2`), and rotation frames to `pods/assets/apple/spin/<model>/`.

## Notes

- The file exchange page is unencrypted HTTP on your local network and only reachable while its sheet is open.
- While the iPhone tab is open, devices on your network can mirror to this computer.
- Real-hardware coverage is limited: battery reading was checked on AirPods 5; mode switching, head gestures, the
  locating sound and mirroring from a real iPhone have not been verified yet.
- Protocol knowledge comes from the LibrePods documentation.

Independent project, not affiliated with or endorsed by Apple. AirPods and iPhone are trademarks of Apple Inc.

## License

GPL-3.0-only, see [LICENSE](LICENSE).
