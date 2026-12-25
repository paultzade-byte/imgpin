# imgpin

Pin an image to your X11 desktop from the command line: floating above all
windows, or full screen below them. Handy for a keyboard layout you are
learning, a cheat sheet, a reference picture, or a plot that keeps updating.

```sh
imgpin layout.png                       # floating, always on top
imgpin photo.jpg --bg                   # full screen, below all windows
imgpin photo.jpg --bg -w 2              # only on workspace 2
imgpin plot.png --watch                 # reload whenever the file changes
imgpin --latest ~/Screenshots --watch   # always show the newest image
imgpin --latest ~/plots --match 'loss_*.png'

imgpin list
imgpin close 2
imgpin close --all
```

In a pin: **right click** closes it. In a floating one, drag to move, drag the
bottom right corner to resize, and press **Ctrl+C** to copy the image.

With `--bg`, an image shaped roughly like the screen fills it and is slightly
cropped; any other is shown whole. Force either with `--fill` or `--fit`.

Pins follow your monitors: plug one in, unplug it or change the resolution, and
`--bg` rescales the image to every monitor separately, while a floating pin left
off-screen moves back into view.

## Install

Needs Linux with X11, Python 3.10+ and Tk. `wmctrl` is needed for `--bg` and
`-w`, `xclip` for Ctrl+C.

```sh
sudo apt install python3-tk wmctrl xclip pipx
pipx install git+https://github.com/paultzade-byte/imgpin
```

## Limits

- X11 only; tested on Xfce (xfwm4).
- `--bg` is a window, not a wallpaper: it hides desktop icons.
- Pins do not come back after a reboot.

## How it was made

Written with Claude Code, starting from the author's own small Tk viewer.

## Tests

On a virtual display (needs `xvfb`, `xfwm4`, `wmctrl`, `x11-utils`):

```sh
xvfb-run -a -s '-screen 0 1280x720x24' dbus-run-session python3 -m pytest -q
```
