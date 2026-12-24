# A bigger display: HDMI or the 5-inch Touch Display 2

One program draws every display. On a bigger one it uses the wide layout, with the panel beside the chat, and
sizes itself so that the short side is about 360 points: scale 2 on the 1280x720 Touch Display 2, 3 on a 1080p
monitor.

```sh
sudo bash install.sh --latest --touch-display     # or --hdmi
sudo reboot
```

Neither needs a driver line, because Raspberry Pi OS finds both by itself (`display_auto_detect=1`, which is how it
comes). The screen draws into the framebuffer the kernel keeps for the display.

| | |
|---|---|
| The picture is on its side or upside down | `sudo lantern config set display_turn=270` (or `0`, `90`, `180`), then `sudo systemctl restart lantern-screen`. A tall panel is turned to landscape by itself, by 90 degrees, and which way is right depends on how it is mounted |
| Everything is too big or too small | `--scale 1.5` in `/opt/lantern-screen/args`; the screen restarts by itself |
| Touch | A phone's kind of touch panel is one with its display, so there is nothing to line up. If touches land in the wrong place all the same, **Line up the stylus** in the menu corrects it |
| Another resolution on HDMI | The kernel's own setting, in `cmdline.txt`: `video=HDMI-A-1:1280x720@60` |
| Nothing shows | The display must be on and plugged in as the Pi starts. `sudo journalctl -u lantern-screen -b` says which framebuffer it found, its size, the turn and the scale |
| An SPI panel as well | The SPI panel comes first. To use the other: `sudo lantern config set display_fb=vc4drmfb` |

[tested.md](tested.md) says which of this has been run, and on what.
