<img src="pods/assets/icon.png" width="96" align="left" alt="">

# Pods

AirPods control for Linux with an iOS-style interface, plus iPhone screen mirroring. GTK 4, libadwaita, Python.

<br clear="left">

| AirPods | Controls | iPhone |
| --- | --- | --- |
| ![AirPods](images/home.jpg) | ![Controls](images/controls.jpg) | ![iPhone](images/iphone.jpg) |

## Features

- Detects the model from its Bluetooth product ID
- Battery of both buds and the case, noise control modes, Conversation Awareness and other AirPods settings
- Scenes (Focus, Outside, Talk, Sleep), now-playing card, Music Auto (ANC while music plays)
- Head gestures (nod to pause, shake to skip), locate a bud by sound, estimated time left
- iPhone screen mirroring through UxPlay, and file/text exchange through a QR code
- Control the iPhone with mouse and keyboard, directly over cable or Wi-Fi (iOS 27), or over AirPlay and Bluetooth
- The other way round: see and control this computer in the browser of the iPhone, with a code to scan
- Glass, light and dark look. The blur behind the glass comes from a desktop that provides it, such as [liquid-glass](https://github.com/Lunoriy/liquid-glass)

## Install

Requires `python-gobject`, `libadwaita`, `bluez`, `libpulse`. Optional: `uxplay` (mirroring), `qrencode` (file exchange).

```sh
./install.sh           # install for the current user
./install.sh --direct  # also load the direct connection to the iPhone (about 260 MB)
./install.sh --remove  # uninstall
```

`pods --demo` runs with simulated AirPods. Shortcuts: `pods --mode next|anc|transparency|adaptive|off`, `pods --battery`.
Tests: `python3 -m unittest discover -s tests`

## Controlling the iPhone directly

Picture, sound, touches and keys go through Apple's own developer services, by way of
[pymobiledevice3](https://github.com/doronz88/pymobiledevice3). No root, no Mac, no Xcode. Needs iOS 27, `usbmuxd`, an
HEVC decoder for GStreamer (`gst-libav` or `gst-plugins-bad`) and `./install.sh --direct`.

1. Open the iPhone tab, plug the iPhone in, unlock it and tap Trust.
2. Turn on Settings → Privacy & Security → Developer Mode. iOS shows the switch only after Pods has asked for it.
   The iPhone restarts and asks once more.
3. Allow Pods to load Apple's developer files (20 MB) when it asks. The picture appears.

Click, drag, scroll and type. Right click holds, Ctrl+drag pinches, the middle button or Ctrl+1 goes home, Ctrl+2 shows open
apps, Ctrl+3 notifications, Ctrl+4 Control Center, Ctrl acts as ⌘. The loudspeaker button has
volume, mute and Do Not Disturb. The on-screen keyboard hides once you type on the computer. Later, the same Wi-Fi replaces the cable.

Developer Mode lowers the protection of the iPhone: a computer it trusts can do more with it. Turn it off again if you no
longer use this. While the iPhone tab is open and connected, the iPhone does not lock itself.

## Controlling the iPhone over Bluetooth

For older versions of iOS, or without Developer Mode. The computer acts as a Bluetooth LE mouse and keyboard. No root, no app on the iPhone, no jailbreak.

1. Open the iPhone tab and start Screen Mirroring from Control Center. Bluetooth carries only the input, not the picture. Then open Settings → Bluetooth, tap the computer's name and compare the code.
2. Turn on Settings → Accessibility → Touch → AssistiveTouch and leave Dwell Control off. iOS only shows a pointer while it is on.
3. Click on the picture. Right click holds, the middle button or Ctrl+1 goes home, Ctrl+2 shows open apps, Ctrl acts as ⌘.

Still sluggish? `sudo ./faster-bluetooth.sh` lets Bluetooth LE devices talk every 15 ms, `--undo` reverts it.

The Bluetooth adapter has to support the LE peripheral role. The iPhone hides its on-screen keyboard while connected.

## Product pictures

No Apple imagery is included; the app shows a neutral placeholder. You can add your own PNGs to `pods/assets/apple/`,
named `<model>-hero.png`, `-left.png`, `-right.png`, `-case.png` (model: `1`, `2`, `3`, `4`, `5`, `pro1`, `pro2`, `pro3`,
`max`, `max2`), and rotation frames to `pods/assets/apple/spin/<model>/`.

## Notes

- The file exchange page is unencrypted HTTP on your local network and only reachable while its sheet is open.
- "This computer on your iPhone" is unencrypted HTTP on your local network too. Whoever has the code controls the computer: use it at home only, never open the port to the internet. It runs while its sheet is open, or always if you switch that on.
- While the iPhone tab is open, devices on your network can mirror to this computer.
- Verified on real hardware: battery reading on AirPods 5, mode switching, head gestures, the locating sound and
  mirroring from a real iPhone.
- Direct connection: 60 pictures per second and sound measured with an iPhone 13 on iOS 27 over Wi-Fi. The cable lost its
  connection once after 20 seconds for an unknown reason; Pods then went on over Wi-Fi by itself.
- Bluetooth control: the Bluetooth connection is tested with a real iPhone, the clicks only with simulated input so far.
- The buttons for notifications, Control Center, volume and Do Not Disturb are verified with a real iPhone. Whether Do Not
  Disturb is on shows after the first change, iOS has no way to ask.
- The direct connection builds on pymobiledevice3 by doronz88 and contributors (GPL-3.0).
- AirPods protocol knowledge comes from the LibrePods documentation. How iOS treats an absolute mouse, including the
  measured drag steps, comes from [phoneuse](https://github.com/bard58/phoneuse) and
  [iphone-use](https://github.com/ohyeh/iphone-use), the BlueZ side from [airglass](https://github.com/Tjabooo/airglass)
  (all MIT).

Independent project, not affiliated with or endorsed by Apple. AirPods and iPhone are trademarks of Apple Inc.

## License

GPL-3.0-only, see [LICENSE](LICENSE).
