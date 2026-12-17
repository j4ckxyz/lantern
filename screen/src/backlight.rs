//! The panel's backlight, for the screen's sleep.
//!
//! - A backlight device in `/sys/class/backlight/` (the Touch Display 2's, or fbtft's when the
//!   overlay has `led_pin`): `brightness` for dimming where it has levels, `bl_power` for off.
//!   The installer's udev rule lets the `video` group write both.
//! - Otherwise, an fbdev panel is blanked with `FBIOBLANK` (fbtft switches its backlight pin with it).
//! - With neither, the screen draws black while it sleeps, as `lantern display` does now.

use std::path::{Path, PathBuf};

pub struct Backlight {
    dir: PathBuf,
    max: u32,
}

impl Backlight {
    /// The device named, or the first one there is.
    pub fn find(named: Option<&str>) -> Option<Backlight> {
        let root = Path::new("/sys/class/backlight");
        let dir = match named {
            Some(n) if n.contains('/') => PathBuf::from(n),
            Some(n) => root.join(n),
            None => {
                let mut all: Vec<PathBuf> = std::fs::read_dir(root).ok()?.flatten().map(|e| e.path()).collect();
                all.sort();
                all.into_iter().next()?
            }
        };
        let max = std::fs::read_to_string(dir.join("max_brightness")).ok()?.trim().parse().ok()?;
        Some(Backlight { dir, max })
    }

    pub fn name(&self) -> String {
        self.dir.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default()
    }

    /// Sets the level, 0 to 1; 0 switches it off.
    pub fn set(&self, level: f64) -> Result<(), String> {
        let write =
            |file: &str, value: String| std::fs::write(self.dir.join(file), value).map_err(|e| format!("{file}: {e}"));
        if level <= 0.0 {
            return write("bl_power", "4".into());
        }
        write("bl_power", "0".into())?;
        if self.max > 1 {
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

    #[test]
    fn writes_power_and_brightness() {
        let dir = std::env::temp_dir().join(format!("lantern-bl-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("max_brightness"), "31\n").unwrap();
        let bl = Backlight::find(Some(dir.to_str().unwrap())).unwrap();
        bl.set(0.5).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("bl_power")).unwrap(), "0");
        assert_eq!(std::fs::read_to_string(dir.join("brightness")).unwrap(), "16");
        bl.set(0.0).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("bl_power")).unwrap(), "4");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
