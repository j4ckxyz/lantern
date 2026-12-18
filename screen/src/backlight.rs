// SPDX-License-Identifier: GPL-3.0-only
//! The panel's backlight, for the screen's sleep.
//!
//! - A backlight device in `/sys/class/backlight/` (the Touch Display 2's, or fbtft's when the
//!   overlay has `led_pin`): `brightness` for dimming where it has levels, `bl_power` for off.
//!   The kernel lets only root write them; screen/device/99-lantern-backlight.rules lets the
//!   `video` group write them too.
//! - fbtft's backlight has no levels (`max_brightness` 0): dimming draws a dark veil instead.
//! - Without one, an fbdev panel is blanked with `FBIOBLANK` where its driver can (fbtft's
//!   ILI9341 cannot: the ioctl fails); otherwise the screen draws black while it sleeps.

use std::path::{Path, PathBuf};

pub struct Backlight {
    dir: PathBuf,
    max: u32,
}

impl Backlight {
    /// The device `named` (`display_backlight`: a name in /sys/class/backlight or a path), or with
    /// no name the one whose name is the panel's driver (`fb_ili9341`), else the first.
    pub fn find(named: Option<&str>, panel: &str, root: &Path) -> Option<Backlight> {
        let dir = match named.map(str::trim).filter(|n| !n.is_empty()) {
            Some(n) if n.contains('/') => PathBuf::from(n),
            Some(n) => root.join(n),
            None => {
                let mut all: Vec<PathBuf> = std::fs::read_dir(root).ok()?.flatten().map(|e| e.path()).collect();
                all.sort();
                let theirs = all.iter().position(|p| !panel.is_empty() && p.file_name().is_some_and(|n| n == panel));
                all.into_iter().nth(theirs.unwrap_or(0))?
            }
        };
        let max = std::fs::read_to_string(dir.join("max_brightness")).ok()?.trim().parse().ok()?;
        Some(Backlight { dir, max })
    }

    pub fn name(&self) -> String {
        self.dir.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default()
    }

    /// `bl_power`, to switch it back on as the program ends.
    pub fn power_path(&self) -> PathBuf {
        self.dir.join("bl_power")
    }

    /// Whether it has levels to dim to.
    pub fn dims(&self) -> bool {
        self.max > 1
    }

    /// Whether this program may switch it (the udev rule is installed), without changing it.
    pub fn writable(&self) -> Result<(), String> {
        std::fs::OpenOptions::new()
            .write(true)
            .open(self.power_path())
            .map(|_| ())
            .map_err(|e| format!("{}: {e}", self.power_path().display()))
    }

    /// Sets the level, 0 to 1; 0 switches it off.
    pub fn set(&self, level: f64) -> Result<(), String> {
        let write =
            |file: &str, value: String| std::fs::write(self.dir.join(file), value).map_err(|e| format!("{file}: {e}"));
        if level <= 0.0 {
            return write("bl_power", "4".into());
        }
        write("bl_power", "0".into())?;
        if self.dims() {
            write("brightness", level_to_steps(level, self.max).to_string())?;
        }
        Ok(())
    }
}

/// A level from 0 to 1 as the device's steps, never 0 while on.
pub fn level_to_steps(level: f64, max: u32) -> u32 {
    ((level.clamp(0.0, 1.0) * max as f64).round() as u32).clamp(1, max)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn levels_map_to_steps_and_never_to_zero_while_on() {
        assert_eq!(level_to_steps(1.0, 31), 31);
        assert_eq!(level_to_steps(0.8, 255), 204);
        assert_eq!(level_to_steps(0.01, 31), 1);
    }

    fn device(root: &Path, name: &str, max: u32) -> PathBuf {
        let dir = root.join(name);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("max_brightness"), format!("{max}\n")).unwrap();
        std::fs::write(dir.join("bl_power"), "0\n").unwrap();
        dir
    }

    #[test]
    fn writes_power_and_brightness() {
        let root = std::env::temp_dir().join(format!("lantern-bl-{}", std::process::id()));
        let dir = device(&root, "rpi_backlight", 31);
        let bl = Backlight::find(Some(dir.to_str().unwrap()), "", &root).unwrap();
        assert!(bl.dims());
        bl.writable().unwrap();
        bl.set(0.5).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("bl_power")).unwrap(), "0");
        assert_eq!(std::fs::read_to_string(dir.join("brightness")).unwrap(), "16");
        bl.set(0.0).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("bl_power")).unwrap(), "4");
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn fbtft_has_no_levels_and_is_found_by_the_panel_driver() {
        let root = std::env::temp_dir().join(format!("lantern-bl-fbtft-{}", std::process::id()));
        device(&root, "10-0045", 255);
        let dir = device(&root, "fb_ili9341", 0);
        let bl = Backlight::find(None, "fb_ili9341", &root).unwrap();
        assert_eq!(bl.name(), "fb_ili9341");
        assert!(!bl.dims());
        bl.set(0.3).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("bl_power")).unwrap(), "0");
        assert!(!dir.join("brightness").exists(), "no levels to set");
        assert_eq!(Backlight::find(None, "", &root).unwrap().name(), "10-0045");
        assert_eq!(Backlight::find(Some("fb_ili9341"), "", &root).unwrap().name(), "fb_ili9341");
        assert!(Backlight::find(Some("nope"), "", &root).is_none());
        std::fs::remove_dir_all(&root).unwrap();
    }
}
