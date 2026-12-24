# Prompt: set up the Lantern desk on a Raspberry Pi

For a coding agent with a shell on the Pi (over SSH). Paste everything below the line.

---

Set up this Raspberry Pi as my Lantern desk device and connect it to my Hermes. Work through these
steps, show me what each check printed, and stop to ask when a step needs something only I can
give.

1. **Look first.** `cat /proc/device-tree/model`, `cat /etc/os-release`, `uname -m`, `free -m`,
   `python3 --version`. The desk expects a Raspberry Pi 4 or 5, Raspberry Pi OS Lite 64-bit
   (Trixie), `aarch64` and Python 3.11 or later. Tell me if anything differs before going on.
2. **The release.** Unless I give you a bundle (`lantern-<version>-arm64.tar.zst`), fetch the
   installer from the newest release:
   `curl -fsSLO https://github.com/j4ckxyz/lantern/releases/latest/download/install.sh`.
3. **Install.** The desk has a 2.8-inch ILI9341 SPI panel, wired as in `docs/small-display.md`. Give
   its three driver lines, one `--overlay` each:

   ```sh
   sudo bash install.sh --latest \
       --overlay dtparam=spi=on \
       --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270 \
       --overlay dtoverlay=ads7846,cs=1,penirq=17,penirq_pull=2,xohms=80,pmax=255
   ```

   Ask me how touch is wired. On five wires of its own, the last line is
   `--overlay dtoverlay=lantern-touch` instead. With no touch, leave it out; if I have wired a button on
   pins 37 and 39, give `--overlay dtoverlay=gpio-key,gpio=26,keycode=582,label=lantern` in its place
   (keep `keycode=582`: without it the button is the power key).

   (`--bundle <the bundle>` in place of `--latest` for one I give you; the installer checks either
   against its checksums.) It installs packages, makes the `lantern` and `kiosk`
   accounts, edits `config.txt` and `cmdline.txt` (backing both up), and enables the service and the
   screen. Show me the summary it prints.
4. **Tailscale.** `tailscale status`. If it is not logged in, run `sudo tailscale up --ssh` and give
   me the link it prints; I will approve it. Then check that this machine can reach my Hermes:
   `curl -s <address>/api/status` should return JSON with a `version`.
5. **Connect.** Either I do it on the screen after a reboot (it asks for the address and my
   sign-in), or you run `lantern setup <address>`. If you run it, let me type the password
   myself: do not ask me to paste it into this chat, and never write it to a file yourself.
6. **Check.** `lantern doctor` should end with "all good"; `lantern status` should say `ready`.
7. **Reboot** and check: `cat /proc/fb` should show `fb_ili9341`, `lantern-screen-use status` should
   say the screen is active and starts at boot, and `arecord -l` should list the USB microphone. Ask me
   whether the picture is the right way up. If it is upside down, run the installer again with
   `rotate=90` in the `fbtft` line instead of 270, and reboot. With touch, ask me to touch the screen and
   press the four rings with the stylus (it needs me at the desk).
8. **Only when I ask:** `sudo bash install.sh --bundle <the bundle> --lock-ssh` turns OpenSSH off
   so the desk is reachable only over Tailscale SSH. It refuses unless Tailscale SSH already works.
9. **Voice:** ask me for an OpenRouter key and let me paste it into `lantern stt-key` myself (never
   into this chat). Then `lantern talk --seconds 5` tries the microphone and prints what was heard
   and how long each step took.

If something fails, `journalctl -u lantern -u lantern-screen -b` and `lantern doctor` say why. Do not work around a failure by turning off
authentication on Hermes or exposing it to the internet.
