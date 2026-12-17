// SPDX-License-Identifier: GPL-3.0-only
//! The typeface the `font` setting names, followed as it changes, with no restart.
//!
//! It is either a folder in `fonts/` beside settings.toml (`/etc/lantern/fonts/<family>/`, where
//! the font store puts the Google Fonts families Hermes adds, and where a person may put their
//! own), whose TrueType files are read and added to Slint's font collection; or a family
//! installed on the system, by its name. Anything else leaves the screen's own, Inter. Only
//! `.ttf` and `.otf` files are read, at most 12 a family and 8 MB each.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use slint::fontique_012::fontique;

const FILES: usize = 12;
const FILE_BYTES: u64 = 8_000_000;

pub struct Fonts {
    dir: PathBuf,
    /// Settings already found, and the family each gave.
    found: HashMap<String, String>,
}

impl Fonts {
    /// `dir`: the `fonts/` folder beside settings.toml.
    pub fn new(dir: PathBuf) -> Self {
        Fonts { dir, found: HashMap::new() }
    }

    /// The family to draw with for the `font` setting, or None for the screen's own.
    pub fn family(&mut self, setting: &str) -> Option<String> {
        let name = setting.trim();
        // A family's name, never a path.
        if name.is_empty() || name.contains(['/', '\\']) || name.starts_with('.') {
            return None;
        }
        if let Some(family) = self.found.get(name) {
            return Some(family.clone());
        }
        let mut collection = slint::fontique_012::shared_collection();
        let mut family = None;
        for file in font_files(&self.dir.join(name)) {
            let Ok(bytes) = std::fs::read(&file) else { continue };
            let fonts = collection.register_fonts(fontique::Blob::new(Arc::new(bytes)), None);
            if family.is_none() {
                family = fonts.first().and_then(|(id, _)| collection.family_name(*id).map(str::to_string));
            }
        }
        if family.is_none() && collection.family_id(name).is_some() {
            family = Some(name.to_string()); // installed on the system
        }
        match &family {
            Some(f) => {
                crate::link::log::info(&format!("font: {f}"));
                self.found.insert(name.to_string(), f.clone());
            }
            None => crate::link::log::info(&format!("font: no family called {name}, so the screen's own")),
        }
        family
    }
}

/// The font files in `folder`, in order, within the limits.
fn font_files(folder: &Path) -> Vec<PathBuf> {
    let Ok(entries) = std::fs::read_dir(folder) else { return Vec::new() };
    let mut files: Vec<PathBuf> = entries
        .flatten()
        .filter(|e| e.file_type().map(|t| t.is_file()).unwrap_or(false))
        .filter(|e| e.metadata().map(|m| m.len() <= FILE_BYTES).unwrap_or(false))
        .map(|e| e.path())
        .filter(|p| {
            let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
            ext == "ttf" || ext == "otf"
        })
        .collect();
    files.sort();
    files.truncate(FILES);
    files
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_font_files_in_the_family_s_folder_are_read() {
        let dir = std::env::temp_dir().join(format!("lantern-fonts-{}", std::process::id()));
        let family = dir.join("Some Family");
        std::fs::create_dir_all(&family).unwrap();
        for name in ["b.ttf", "a.OTF", "OFL.txt", ".lantern-font"] {
            std::fs::write(family.join(name), b"x").unwrap();
        }
        let names: Vec<String> =
            font_files(&family).iter().map(|p| p.file_name().unwrap().to_string_lossy().into()).collect();
        assert_eq!(names, ["a.OTF", "b.ttf"]);
        assert!(font_files(&dir.join("missing")).is_empty());
        let mut fonts = Fonts::new(dir.clone());
        for bad in ["", "  ", "../etc", "a/b", ".hidden"] {
            assert_eq!(fonts.family(bad), None, "{bad:?}");
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
