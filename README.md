# nopaws

> 🐾 Freeze your keyboard and mouse on Linux. The screen keeps playing. No paws, no pause.

nopaws blocks all keyboard, mouse and touchpad input on Wayland while your
screen stays visible: videos keep playing, builds keep printing, downloads
keep going. Press your secret keys to unlock. Made for cats, kids and
keyboard cleaning. While it's frozen, a cartoon cat keeps watch and takes a
photo of whoever touches the laptop.

<!-- TODO: demo GIF (about 5 s): a cat or a hand mashing the keyboard while a video keeps playing. -->
![nopaws demo](docs/demo.gif)

> **nopaws is not a security tool.** It stops paws and small hands, not a
> person who wants your data. Use your normal lock screen to protect your data.

## How it works

Press **Ctrl+Alt+Shift+L**. Every keyboard, mouse, touchpad and touchscreen
stops reaching the desktop, and the **Caps Lock LED blinks**. Type your **PIN**
and press **Enter** to unlock.

Wayland doesn't let an app block input for the whole desktop, so nopaws works
one level below it. A small root daemon grabs the kernel input devices
(`/dev/input/event*`) so that only nopaws receives their events. The power
button and lid switch are never grabbed, so suspend keeps working.

## Install

Needs Linux with systemd and Python 3.11+. Tested on Ubuntu 26.04 with GNOME
on Wayland.

```sh
git clone https://github.com/syedosman9/nopaws
cd nopaws
sudo ./install.sh
```

The installer asks you to choose a PIN (4 to 12 digits), then starts the
`nopaws` service.

## Use

| | |
|---|---|
| **Freeze** | Ctrl+Alt+Shift+L, or `sudo nopaws` |
| **Unfreeze** | type your PIN, then Enter (Backspace and Esc work too) |
| Unfreeze from another device | `sudo nopaws unlock` (for example over SSH) |
| Is it frozen? | `sudo nopaws status` |
| Change the PIN | `sudo nopaws set-pin` |
| Which devices get frozen | `nopaws devices` |
| Who touched it? | `sudo nopaws photos` |

While frozen, the Caps Lock LED blinks. After 3 wrong PINs it stays lit while
you have to wait before the next try (5 s, then 10, 20, up to 60 s).

## Getting out, always

Every lock ends by itself after **30 minutes**. Change that with
`timeout_minutes` (1 to 240) in `/etc/nopaws/config.toml`. There is no "never".

If something goes wrong:

1. `sudo nopaws unlock` from another device (SSH).
2. `sudo systemctl stop nopaws`. When the daemon stops, the kernel gives
   input back.
3. If the daemon hangs, systemd's watchdog kills it within about 15 seconds,
   and input comes back.
4. Last resort: hold the power button for about 10 seconds.

## The watch cat

While frozen, a small cat peeks in from the right edge of your screen, near
the top. If someone touches the keyboard, mouse or touchpad, it jumps out and says "Hey! Paws off!
📸 Smile, you're on camera." and nopaws takes one webcam photo per touch.

The cat starts with your desktop session (log out and in after installing, or
run `nopaws cat &`). It needs `ffmpeg` and GTK 3 for Python; on Debian and
Ubuntu the installer adds them.

- **PIN rule:** a photo is taken on each touch. It is thrown away only if
  that touch was nothing but PIN typing (digits, Backspace, Esc, Enter) and
  ended with the correct PIN, so unlocking doesn't photograph you, however
  long it takes. Anything else keeps the photo: the mouse or touchpad, any
  other key, or a wrong PIN. If you bump the touchpad or mistype, your own
  photo may be kept; delete it with sudo.
- **See photos:** `sudo nopaws photos`, or `sudo nopaws status`. They are in
  `/var/lib/nopaws/photos`.
- **No photos:** set `camera = "off"` in `/etc/nopaws/config.toml`. The cat
  then only says "Hey! Paws off!".
- The cat only shows while the screen is on. nopaws doesn't change your
  screen blanking.
- The cat learns the lock state from `/run/nopaws/events.sock`, which any
  local user can read (it says only frozen, touched, quiet or unfrozen, and
  whether the camera is on; never keys or photos). It serves up to 16
  connections, so another local user could take them all and hide your cat,
  but nothing on that socket can affect the lock.

## Privacy

nopaws never logs or stores the keys you type. The PIN is kept only as a
salted scrypt hash in `/etc/nopaws/config.toml`, readable by root only. The
journal (`journalctl -u nopaws`) records locks, unlocks, wrong tries,
timeouts, touches while frozen and whether a photo was saved, nothing more.

Photos from the watch cat are readable by root only and never leave the
laptop. You are always told about the camera: the cat says so every time. There
is no secret mode.

## Uninstall

```sh
sudo ./uninstall.sh          # keeps your PIN, settings and photos
sudo ./uninstall.sh --purge  # removes them too
```

## Development

```sh
python3 -m pytest                 # unit and end-to-end tests, no root needed
scripts/try-lock.sh               # a real 10 s lock, killed from outside after 20 s
scripts/try-daemon.sh             # the daemon in dev mode for 90 s
scripts/import-cat.py SHEET.png   # cut a new 3x3 cat sheet into nopaws/art/
```

The cat art comes from one Gemini image; the prompt is in
`docs/art/cat-prompt.md`.

Tests that need root use a virtual keyboard, so your real input is never
frozen. See the top of `tests/test_root_uinput.py`.

## License

MIT
