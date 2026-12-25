# Icon Tint for Cutefish

Dark and tinted icons for the Cutefish desktop.

## Features

- Default, Dark and Tinted icon styles, with light, dark and auto modes
- Color from your wallpaper, a preset or any hex value
- Adjustable tint strength, corner radius, padding, depth and edge highlight
- Per-app settings
- Matching folder and trash icons
- One-click Restore
- Optional Launchpad button restyle

## Previews
<img width="1832" height="129" alt="image" src="https://github.com/user-attachments/assets/baa7f15a-ddf1-4f81-ac71-eba496f6aec7" />
<img width="1794" height="118" alt="Pasted image" src="https://github.com/user-attachments/assets/59fce50f-192a-4b63-a5dd-fb38a9e01ace" />


## Requirements

- A Debian-based distro running Cutefish
- The Cutefish toolkit development headers (`/usr/include/cutefish-toolkit`)

## Install

```bash
sudo apt install git g++ python3 python3-gi python3-gi-cairo python3-cairo gir1.2-rsvg-2.0 python3-pil python3-numpy
git clone https://github.com/icacafus-lang/cutefish-tint.git
cd cutefish-tint
sh install_app.sh
```

Then open **Icon Tint** from the launcher, pick a style and press **Apply**.

## Update

```bash
cd cutefish-tint
git pull
sh install_app.sh --update
```

## Uninstall

If you enabled the Launchpad button restyle, undo it first:

```bash
python3 cutefish_tint_launchpad.py undo
sh install_app.sh --remove
```

## Notes

- Custom icon packs work, but support is experimental.
- AppImages need a launcher (for example, added with Gear Lever) to be picked up. Press **Apply** again after updating them.
- The Launchpad restyle changes a system file, so it asks for your password. The original is kept. Log out and back in to see it.

## Reporting a bug

Open an issue with a screenshot, the app's name and the "Skipped:" line shown after Apply.
