// SPDX-License-Identifier: GPL-3.0-only
//! The few settings the screen reads from settings.toml itself, as it starts: the panel's, which
//! no screen can change through the local API (docs/configuration.md, `[display]`). Everything
//! else comes from the service in `hello` and `settings` events.
//!
//! Only `key = value` lines are read here, with strings, numbers and booleans: the panel's
//! settings never need more. Sections are ignored, as the service ignores them.

use std::collections::HashMap;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Str(String),
    Num(f64),
    Bool(bool),
}

/// Where settings.toml is, in [`dir`].
pub fn path() -> PathBuf {
    dir().join("settings.toml")
}

/// The folder settings.toml and `fonts/` are in, as the service finds it: `$LANTERN_CONFIG`, else
/// `$LANTERN_HOME` (a development machine's), else `/etc/lantern`.
pub fn dir() -> PathBuf {
    for var in ["LANTERN_CONFIG", "LANTERN_HOME"] {
        match std::env::var_os(var) {
            Some(d) if !d.is_empty() => return PathBuf::from(d),
            _ => {}
        }
    }
    PathBuf::from("/etc/lantern")
}

pub fn parse(text: &str) -> HashMap<String, Value> {
    let mut out = HashMap::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') || line.starts_with('[') {
            continue;
        }
        let Some((key, rest)) = line.split_once('=') else { continue };
        let key = key.trim();
        if key.is_empty() || !key.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
            continue;
        }
        let rest = rest.trim();
        let value = if let Some(q) = rest.chars().next().filter(|c| *c == '"' || *c == '\'') {
            let mut s = String::new();
            let mut chars = rest[1..].chars();
            let mut closed = false;
            while let Some(c) = chars.next() {
                if c == q {
                    closed = true;
                    break;
                }
                if c == '\\' && q == '"' {
                    match chars.next() {
                        Some('n') => s.push('\n'),
                        Some('t') => s.push('\t'),
                        Some(other) => s.push(other),
                        None => break,
                    }
                } else {
                    s.push(c);
                }
            }
            if !closed {
                continue;
            }
            Value::Str(s)
        } else {
            let bare = rest.split('#').next().unwrap_or("").trim();
            match bare {
                "true" => Value::Bool(true),
                "false" => Value::Bool(false),
                n => match n.replace('_', "").parse::<f64>() {
                    Ok(v) => Value::Num(v),
                    Err(_) => continue,
                },
            }
        };
        out.insert(key.to_string(), value);
    }
    out
}

/// The settings in the file, or none if it cannot be read.
pub fn load(path: &Path) -> HashMap<String, Value> {
    std::fs::read_to_string(path).map(|t| parse(&t)).unwrap_or_default()
}

pub fn string(map: &HashMap<String, Value>, key: &str) -> String {
    match map.get(key) {
        Some(Value::Str(s)) => s.clone(),
        Some(Value::Num(n)) => n.to_string(),
        _ => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_panel_settings_from_a_commented_file() {
        let text = r#"
# Lantern's settings
schema = 1

[display]
# display_fb = ""
display_fb = "fb_ili9341"   # the 2.8 inch panel
display_keymap = 'gb'
display_backlight = "fb_ili9341"
display_rotate = 90
[sleep]
off_during_quiet = true
quiet_start = "23:00"
odd = "unterminated
touch_calibration = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
"#;
        let m = parse(text);
        assert_eq!(string(&m, "display_fb"), "fb_ili9341");
        assert_eq!(string(&m, "display_keymap"), "gb");
        assert_eq!(m.get("display_rotate"), Some(&Value::Num(90.0)));
        assert_eq!(m.get("off_during_quiet"), Some(&Value::Bool(true)));
        assert_eq!(m.get("schema"), Some(&Value::Num(1.0)));
        assert!(!m.contains_key("odd"));
        assert!(!m.contains_key("touch_calibration"), "arrays are not needed here");
        assert_eq!(string(&m, "missing"), "");
        assert_eq!(string(&parse("a = \"say \\\"hi\\\"\""), "a"), "say \"hi\"");
    }
}
