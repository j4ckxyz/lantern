// SPDX-License-Identifier: GPL-3.0-only
//! Keyboards and buttons on the desk, read from `/dev/input` (evdev) and handed to the window as
//! Slint key events, so the desk and a development machine's window go through the same rules
//! (keys.rs):
//!
//! - A device with a space bar is a keyboard. It is taken for the screen alone while it is read
//!   (`EVIOCGRAB`), so what is typed never reaches the text console underneath.
//! - A device with a handful of keys and no space bar (the button on the header, a presenter
//!   remote) is the one button: any of its keys is the button.
//! - The key the `button` setting names, and `KEY_VOICECOMMAND`, are the button on any device.
//!   A keyboard that has only ever sent that key (a one-key pad that calls itself a keyboard)
//!   counts as the button, not a keyboard, for what the screen says to do, until it types.
//! - A small USB pad with three keys and a knob (the CH57x ones, vendor 1189, which say they are a
//!   keyboard, a volume control and a mouse) is a pad: its keys and its knob are controls, by the
//!   `keypad` setting, and it never types. A key it was not said to have does nothing.
//! - Never the touch panel or HDMI's remote control (CEC).
//! - Devices come and go (a Bluetooth keyboard sleeps and wakes): they are looked for every 2 s.
//!
//! Typing follows the layout in `display_keymap`, else the Pi's own (`/etc/default/keyboard`),
//! as long as it is `us` or `gb`. Nothing here logs which keys were pressed or what was typed.

use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::io::Read;
use std::os::fd::{AsRawFd, FromRawFd};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const EV_KEY: u16 = 0x01;
const BUS_CEC: u16 = 0x1E;
const BTN_TOUCH: u16 = 0x14a;
const EVENT_SIZE: usize = std::mem::size_of::<libc::input_event>();
const FEW_KEYS: u32 = 8;
const EV_REL: u16 = 0x02;
const REL_WHEEL: u16 = 0x08;
/// A mouse wheel, as `keypad` names it, past the last of the kernel's keys.
const WHEEL_UP: u16 = 0x300;
const WHEEL_DOWN: u16 = 0x301;
/// Who makes the pads with three keys and a knob.
const PAD_VENDOR: u16 = 0x1189;
const RESCAN: Duration = Duration::from_secs(2);

pub const KEY_ESC: u16 = 1;
pub const KEY_BACKSPACE: u16 = 14;
pub const KEY_TAB: u16 = 15;
pub const KEY_ENTER: u16 = 28;
pub const KEY_LEFTCTRL: u16 = 29;
pub const KEY_LEFTSHIFT: u16 = 42;
pub const KEY_RIGHTSHIFT: u16 = 54;
pub const KEY_LEFTALT: u16 = 56;
pub const KEY_SPACE: u16 = 57;
pub const KEY_CAPSLOCK: u16 = 58;
pub const KEY_KPENTER: u16 = 96;
pub const KEY_RIGHTCTRL: u16 = 97;
pub const KEY_RIGHTALT: u16 = 100;
pub const KEY_HOME: u16 = 102;
pub const KEY_UP: u16 = 103;
pub const KEY_PAGEUP: u16 = 104;
pub const KEY_LEFT: u16 = 105;
pub const KEY_RIGHT: u16 = 106;
pub const KEY_END: u16 = 107;
pub const KEY_DOWN: u16 = 108;
pub const KEY_PAGEDOWN: u16 = 109;
pub const KEY_DELETE: u16 = 111;
pub const KEY_LEFTMETA: u16 = 125;
pub const KEY_RIGHTMETA: u16 = 126;
pub const KEY_VOICECOMMAND: u16 = 0x246;

/// Slint's names for keys (`slint::platform::Key`), as the characters it uses.
mod slint_key {
    pub const BACKSPACE: char = '\u{8}';
    pub const TAB: char = '\t';
    pub const RETURN: char = '\n';
    pub const ESCAPE: char = '\u{1b}';
    pub const DELETE: char = '\u{7f}';
    pub const SHIFT: char = '\u{10}';
    pub const CONTROL: char = '\u{11}';
    pub const ALT: char = '\u{12}';
    pub const SHIFT_R: char = '\u{15}';
    pub const CONTROL_R: char = '\u{16}';
    pub const META: char = '\u{17}';
    pub const META_R: char = '\u{18}';
    pub const UP: char = '\u{F700}';
    pub const DOWN: char = '\u{F701}';
    pub const LEFT: char = '\u{F702}';
    pub const RIGHT: char = '\u{F703}';
    pub const F1: u32 = 0xF704;
    pub const F8: char = '\u{F70B}';
    pub const F13: u32 = 0xF710;
    pub const HOME: char = '\u{F729}';
    pub const END: char = '\u{F72B}';
    pub const PAGE_UP: char = '\u{F72C}';
    pub const PAGE_DOWN: char = '\u{F72D}';
}

/// Each key: what it types, then with Shift. Letters are added in `layout`.
const US: &[(u16, &str)] = &[
    (2, "1!"),
    (3, "2@"),
    (4, "3#"),
    (5, "4$"),
    (6, "5%"),
    (7, "6^"),
    (8, "7&"),
    (9, "8*"),
    (10, "9("),
    (11, "0)"),
    (12, "-_"),
    (13, "=+"),
    (26, "[{"),
    (27, "]}"),
    (39, ";:"),
    (40, "'\""),
    (41, "`~"),
    (43, "\\|"),
    (51, ",<"),
    (52, ".>"),
    (53, "/?"),
    (86, "\\|"),
    (KEY_SPACE, "  "),
];
const GB: &[(u16, &str)] = &[(3, "2\""), (4, "3£"), (40, "'@"), (41, "`¬"), (43, "#~"), (86, "\\|")];
const GB_ALT_GR: &[(u16, char)] = &[(5, '€'), (18, 'é'), (30, 'á'), (22, 'ú'), (23, 'í'), (24, 'ó')];
const LETTERS: &[(std::ops::RangeInclusive<u16>, &str)] =
    &[(16..=25, "qwertyuiop"), (30..=38, "asdfghjkl"), (44..=50, "zxcvbnm")];

/// The names the `button` setting takes, besides a key's number (keys.py's `KEY_NAMES`).
pub fn button_code(setting: &str) -> Option<u16> {
    let name = setting.trim().to_ascii_lowercase();
    let code: u16 = if let Ok(n) = name.parse::<u16>() {
        n
    } else {
        match name.as_str() {
            "voice" => KEY_VOICECOMMAND,
            "ok" => 0x160,
            "select" => 0x161,
            "pause" => 119,
            "scrolllock" => 70,
            "insert" => 110,
            "menu" => 139,
            "playpause" => 164,
            "nextsong" => 163,
            "previoussong" => 165,
            "mute" => 113,
            "home" => KEY_HOME,
            "end" => KEY_END,
            "printscreen" => 99,
            "compose" => 127,
            "f11" => 87,
            "f12" => 88,
            f if f.starts_with('f') => match f[1..].parse::<u16>() {
                Ok(n @ 1..=10) => 58 + n,
                Ok(n @ 13..=24) => 170 + n,
                _ => 0,
            },
            _ => 0,
        }
    };
    let types = Layout::new("us").map.contains_key(&code)
        || matches!(code, KEY_ENTER | KEY_KPENTER | KEY_BACKSPACE | KEY_ESC | KEY_TAB)
        || is_modifier(code);
    (code > 0 && code < 0x300 && !types).then_some(code)
}

/// A pad's keys as the `keypad` setting has them: left, middle, right, then the knob turned
/// anticlockwise, clockwise, and pressed. Empty, or not six keys this knows: F13 to F18, which
/// `lantern keypad` writes into the pad.
pub fn pad_codes(setting: &str) -> [u16; 6] {
    const OURS: [u16; 6] = [183, 184, 185, 186, 187, 188];
    let codes: Vec<u16> = setting.to_ascii_lowercase().split_whitespace().filter_map(pad_code).collect();
    codes.try_into().unwrap_or(OURS)
}

/// One name in `keypad` (config.py's `PAD_KEY_NAMES`).
fn pad_code(name: &str) -> Option<u16> {
    let mut chars = name.chars();
    if let (Some(c), None) = (chars.next(), chars.next()) {
        if let Some(n) = c.to_digit(10) {
            return Some(if n == 0 { 11 } else { n as u16 + 1 });
        }
        return LETTERS.iter().find_map(|(range, letters)| letters.find(c).map(|i| range.start() + i as u16));
    }
    Some(match name {
        "volumedown" => 114,
        "volumeup" => 115,
        "wheelup" => WHEEL_UP,
        "wheeldown" => WHEEL_DOWN,
        "up" => KEY_UP,
        "down" => KEY_DOWN,
        "left" => KEY_LEFT,
        "right" => KEY_RIGHT,
        "enter" => KEY_ENTER,
        "space" => KEY_SPACE,
        "esc" => KEY_ESC,
        "tab" => KEY_TAB,
        "backspace" => KEY_BACKSPACE,
        "pageup" => KEY_PAGEUP,
        "pagedown" => KEY_PAGEDOWN,
        "stop" => 166,
        "brightnessup" => 225,
        "brightnessdown" => 224,
        other => return button_code(other),
    })
}

/// A pad's keys and its knob.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Control {
    Left,
    Middle,
    Right,
    /// The knob, a click at a time: anticlockwise, then clockwise.
    TurnBack,
    TurnOn,
    Knob,
}

const CONTROLS: [Control; 6] =
    [Control::Left, Control::Middle, Control::Right, Control::TurnBack, Control::TurnOn, Control::Knob];

/// What a pad's report means, by `codes`. Only the keys it was said to have mean anything.
fn control(kind: u16, code: u16, value: i32, codes: &[u16; 6]) -> Option<(Control, bool)> {
    let (code, down) = match (kind, value) {
        (EV_KEY, 0 | 1) => (code, value == 1),
        (EV_REL, 1..) if code == REL_WHEEL => (WHEEL_UP, true),
        (EV_REL, ..=-1) if code == REL_WHEEL => (WHEEL_DOWN, true),
        _ => return None, // a key repeating, or something else it reports
    };
    codes.iter().position(|c| *c == code).map(|i| (CONTROLS[i], down))
}

fn is_modifier(code: u16) -> bool {
    matches!(
        code,
        KEY_LEFTSHIFT
            | KEY_RIGHTSHIFT
            | KEY_LEFTCTRL
            | KEY_RIGHTCTRL
            | KEY_LEFTALT
            | KEY_RIGHTALT
            | KEY_LEFTMETA
            | KEY_RIGHTMETA
            | KEY_CAPSLOCK
    )
}

/// The layout to type with: the setting if given, else the system's first XKBLAYOUT, as long as
/// it is one this knows; otherwise American.
pub fn layout_name(setting: &str, keyboard_file: &Path) -> &'static str {
    let mut wanted = setting.trim().to_ascii_lowercase();
    if wanted.is_empty() {
        if let Ok(text) = std::fs::read_to_string(keyboard_file) {
            for line in text.lines() {
                if let Some((name, value)) = line.split_once('=') {
                    if name.trim() == "XKBLAYOUT" {
                        let v = value.trim().trim_matches(|c| c == '"' || c == '\'');
                        wanted = v.split(',').next().unwrap_or("").trim().to_ascii_lowercase();
                    }
                }
            }
        }
    }
    match wanted.as_str() {
        "gb" | "uk" => "gb",
        _ => "us",
    }
}

#[derive(Debug, Clone)]
pub struct Layout {
    map: HashMap<u16, (char, char)>,
    alt_gr: HashMap<u16, char>,
}

impl Layout {
    pub fn new(name: &str) -> Layout {
        let mut map = HashMap::new();
        for (code, pair) in US.iter().chain(if name == "gb" { GB } else { &[] }) {
            let mut c = pair.chars();
            map.insert(*code, (c.next().unwrap_or(' '), c.next().unwrap_or(' ')));
        }
        for (range, letters) in LETTERS {
            for (code, ch) in range.clone().zip(letters.chars()) {
                map.insert(code, (ch, ch.to_ascii_uppercase()));
            }
        }
        let alt_gr = if name == "gb" { GB_ALT_GR.iter().copied().collect() } else { HashMap::new() };
        Layout { map, alt_gr }
    }
}

/// One key event for the window.
#[derive(Debug, Clone, PartialEq)]
pub enum Out {
    Press(String),
    Repeat(String),
    Release(String),
}

/// What the reader tells the screen: a key, or what is plugged in now.
#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    Key(Out),
    Devices(Vec<Kind>),
    /// A pad's key or knob, down (true) or up.
    Pad(Control, bool),
}

/// What a device is.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Kind {
    Keyboard,
    Button,
    Pad,
}

/// Raw key reports from one device into Slint key events.
pub struct Decoder {
    kind: Kind,
    layout: Layout,
    held: HashSet<u16>,
    caps: bool,
    /// What each key down said, so its repeats and release say the same.
    said: HashMap<u16, String>,
    /// It has sent the button's key, and it has sent another.
    sent_button: bool,
    typed: bool,
}

impl Decoder {
    pub fn new(kind: Kind, layout: &str) -> Decoder {
        Decoder {
            kind,
            layout: Layout::new(layout),
            held: HashSet::new(),
            caps: false,
            said: HashMap::new(),
            sent_button: false,
            typed: false,
        }
    }

    /// What the device counts as for the screen's hints: a keyboard that has only ever sent the
    /// button's key is a one-key pad, so the button.
    pub fn seen_as(&self) -> Kind {
        if self.kind == Kind::Keyboard && self.sent_button && !self.typed {
            Kind::Button
        } else {
            self.kind
        }
    }

    /// One key report (`value` 1 down, 2 repeating, 0 up). `button` is the `button` setting's key.
    pub fn key(&mut self, code: u16, value: i32, button: Option<u16>) -> Option<Out> {
        if value == 0 {
            self.held.remove(&code);
            if code == KEY_CAPSLOCK {
                return None;
            }
            return self.said.remove(&code).map(Out::Release);
        }
        if value == 2 {
            return self.said.get(&code).cloned().map(Out::Repeat);
        }
        if value != 1 {
            return None;
        }
        if Some(code) == button || code == KEY_VOICECOMMAND {
            self.sent_button = true;
        } else {
            self.typed = true;
        }
        self.held.insert(code);
        let text = self.text(code, button)?;
        self.said.insert(code, text.clone());
        Some(Out::Press(text))
    }

    fn text(&mut self, code: u16, button: Option<u16>) -> Option<String> {
        use slint_key::*;
        if Some(code) == button || code == KEY_VOICECOMMAND || self.kind == Kind::Button {
            return Some(F8.to_string());
        }
        let named = match code {
            KEY_CAPSLOCK => {
                self.caps = !self.caps;
                return None;
            }
            KEY_RIGHTALT => return None, // AltGr: this works out what it types
            KEY_LEFTSHIFT => SHIFT,
            KEY_RIGHTSHIFT => SHIFT_R,
            KEY_LEFTCTRL => CONTROL,
            KEY_RIGHTCTRL => CONTROL_R,
            KEY_LEFTALT => ALT,
            KEY_LEFTMETA => META,
            KEY_RIGHTMETA => META_R,
            KEY_ESC => ESCAPE,
            KEY_BACKSPACE => BACKSPACE,
            KEY_TAB => TAB,
            KEY_ENTER | KEY_KPENTER => RETURN,
            KEY_DELETE => DELETE,
            KEY_UP => UP,
            KEY_DOWN => DOWN,
            KEY_LEFT => LEFT,
            KEY_RIGHT => RIGHT,
            KEY_HOME => HOME,
            KEY_END => END,
            KEY_PAGEUP => PAGE_UP,
            KEY_PAGEDOWN => PAGE_DOWN,
            59..=68 => char::from_u32(F1 + (code - 59) as u32)?,
            87 | 88 => char::from_u32(F1 + 10 + (code - 87) as u32)?,
            183..=194 => char::from_u32(F13 + (code - 183) as u32)?,
            _ => return self.character(code).map(String::from),
        };
        Some(named.to_string())
    }

    /// What a key types with the modifiers held now. With Ctrl, the key itself (Slint adds Ctrl).
    fn character(&self, code: u16) -> Option<char> {
        if self.held.contains(&KEY_RIGHTALT) {
            return self.layout.alt_gr.get(&code).copied();
        }
        if [KEY_LEFTALT, KEY_LEFTMETA, KEY_RIGHTMETA].iter().any(|k| self.held.contains(k)) {
            return None;
        }
        let (plain, shifted) = *self.layout.map.get(&code)?;
        if self.held.contains(&KEY_LEFTCTRL) || self.held.contains(&KEY_RIGHTCTRL) {
            return Some(plain);
        }
        let mut shift = self.held.contains(&KEY_LEFTSHIFT) || self.held.contains(&KEY_RIGHTSHIFT);
        if plain.is_ascii_alphabetic() && self.caps {
            shift = !shift;
        }
        Some(if shift { shifted } else { plain })
    }

    /// Every key still down, let go (the device went away).
    pub fn release_all(&mut self) -> Vec<Out> {
        self.held.clear();
        self.said.drain().map(|(_, t)| Out::Release(t)).collect()
    }
}

/// What a device in /sys/class/input is: a keyboard, a button, or nothing to read.
pub fn classify(keys: &[u64], bus: u16, name: &str, button: Option<u16>) -> Option<Kind> {
    let has = |code: u16| -> bool {
        let (word, bit) = (code as usize / 64, code as usize % 64);
        keys.get(word).is_some_and(|w| w >> bit & 1 == 1)
    };
    if bus == BUS_CEC || name.to_ascii_lowercase().contains("hdmi") || has(BTN_TOUCH) {
        return None;
    }
    if has(KEY_SPACE) {
        return Some(Kind::Keyboard);
    }
    let count: u32 = keys.iter().map(|w| w.count_ones()).sum();
    let known = has(KEY_VOICECOMMAND) || has(KEY_ENTER) || button.is_some_and(has);
    (known && count <= FEW_KEYS).then_some(Kind::Button)
}

/// A capabilities bitmap from sysfs ("120013 0 ... 1f"): the last word is the lowest.
pub fn bits(text: &str) -> Vec<u64> {
    text.split_whitespace().rev().map(|w| u64::from_str_radix(w, 16).unwrap_or(0)).collect()
}

/// Devices with keys this can use: `(path, name, kind)`.
pub fn find(root: &Path, button: Option<u16>) -> Vec<(PathBuf, String, Kind)> {
    let mut found = Vec::new();
    let Ok(entries) = std::fs::read_dir(root) else { return found };
    let mut names: Vec<String> = entries
        .filter_map(|e| e.ok())
        .map(|e| e.file_name().to_string_lossy().to_string())
        .filter(|n| n.starts_with("event"))
        .collect();
    names.sort_by_key(|n| n[5..].parse::<u32>().unwrap_or(u32::MAX));
    for entry in names {
        let dev = root.join(&entry).join("device");
        let read = |p: &str| std::fs::read_to_string(dev.join(p)).map(|s| s.trim().to_string());
        let (Ok(name), Ok(keys)) = (read("name"), read("capabilities/key")) else { continue };
        let id = |p: &str| read(p).ok().and_then(|b| u16::from_str_radix(&b, 16).ok()).unwrap_or(0);
        let (bus, vendor) = (id("id/bustype"), id("id/vendor"));
        let pad = (vendor == PAD_VENDOR).then_some(Kind::Pad);
        if let Some(kind) = pad.or_else(|| classify(&bits(&keys), bus, &name, button)) {
            found.push((PathBuf::from("/dev/input").join(&entry), name, kind));
        }
    }
    found
}

/// How the reader is set up.
pub struct Config {
    pub layout: &'static str,
    /// The `button` setting's key, which the service may change while this runs.
    pub button: Arc<AtomicU32>,
    /// What a pad sends (the `keypad` setting), which the service may change too.
    pub pad: Arc<Mutex<[u16; 6]>>,
    /// Extra files to read, each as a keyboard or as the one button: a FIFO that something writes
    /// raw key reports to (for trying the desk out over SSH, or a button wired up by a script).
    pub extra: Vec<(PathBuf, Kind)>,
    /// Read the devices in /dev/input (false: `display_keys = "off"`).
    pub devices: bool,
}

struct Open {
    file: File,
    name: String,
    decoder: Decoder,
    partial: Vec<u8>,
    /// A pad's keys that are down.
    down: HashSet<Control>,
}

/// Reads keys forever on its own thread, handing each to `deliver`.
pub fn spawn(cfg: Config, deliver: impl Fn(Event) + Send + 'static) {
    std::thread::Builder::new().name("keys".into()).spawn(move || run(cfg, deliver)).expect("a thread for the keys");
}

fn button_of(cfg: &Config) -> Option<u16> {
    match cfg.button.load(Ordering::Relaxed) {
        0 => None,
        n => Some(n as u16),
    }
}

fn run(cfg: Config, deliver: impl Fn(Event)) {
    let mut open: HashMap<PathBuf, Open> = HashMap::new();
    let mut kinds: Option<Vec<Kind>> = None;
    let mut unreadable: HashSet<PathBuf> = HashSet::new();
    let mut scanned = Instant::now() - RESCAN;
    loop {
        if scanned.elapsed() >= RESCAN {
            scanned = Instant::now();
            let mut wanted: Vec<(PathBuf, String, Kind)> = Vec::new();
            if cfg.devices {
                wanted = find(Path::new("/sys/class/input"), button_of(&cfg));
            }
            for (p, kind) in &cfg.extra {
                wanted.push((p.clone(), format!("keys from {}", p.display()), *kind));
            }
            for (path, name, kind) in &wanted {
                if open.contains_key(path) {
                    continue;
                }
                match open_device(path, *kind != Kind::Button && path.starts_with("/dev/input")) {
                    Ok(file) => {
                        crate::link::log::info(&format!("keys: reading {name} ({kind:?})"));
                        unreadable.remove(path);
                        open.insert(
                            path.clone(),
                            Open {
                                file,
                                name: name.clone(),
                                decoder: Decoder::new(*kind, cfg.layout),
                                partial: Vec::new(),
                                down: HashSet::new(),
                            },
                        );
                    }
                    Err(e) => {
                        if unreadable.insert(path.clone()) {
                            crate::link::log::info(&format!("keys: can't read {} ({name}): {e}", path.display()));
                        }
                    }
                }
            }
            let gone: Vec<PathBuf> = open.keys().filter(|p| !wanted.iter().any(|(w, _, _)| w == *p)).cloned().collect();
            for p in gone {
                close(&mut open, &p, &deliver);
            }
            report(&open, &mut kinds, &deliver);
        }
        if open.is_empty() {
            std::thread::sleep(Duration::from_millis(500));
            continue;
        }
        let paths: Vec<PathBuf> = open.keys().cloned().collect();
        let mut fds: Vec<libc::pollfd> = paths
            .iter()
            .map(|p| libc::pollfd { fd: open[p].file.as_raw_fd(), events: libc::POLLIN, revents: 0 })
            .collect();
        // SAFETY: fds is a valid array of pollfd for its length.
        let n = unsafe { libc::poll(fds.as_mut_ptr(), fds.len() as libc::nfds_t, 500) };
        if n <= 0 {
            continue;
        }
        for (i, pfd) in fds.iter().enumerate() {
            if pfd.revents == 0 {
                continue;
            }
            let path = &paths[i];
            let mut buf = [0u8; EVENT_SIZE * 32];
            let read = open.get_mut(path).map(|o| o.file.read(&mut buf));
            match read {
                Some(Ok(0)) => {}
                Some(Ok(len)) => {
                    let button = button_of(&cfg);
                    let o = open.get_mut(path).expect("open");
                    o.partial.extend_from_slice(&buf[..len]);
                    let whole = o.partial.len() / EVENT_SIZE * EVENT_SIZE;
                    let events: Vec<u8> = o.partial.drain(..whole).collect();
                    for ev in events.as_chunks::<EVENT_SIZE>().0 {
                        let (kind, code, value) = parse(ev);
                        if o.decoder.kind == Kind::Pad {
                            let codes = *cfg.pad.lock().unwrap();
                            if let Some((c, down)) = control(kind, code, value, &codes) {
                                if down {
                                    o.down.insert(c);
                                } else {
                                    o.down.remove(&c);
                                }
                                deliver(Event::Pad(c, down));
                            }
                        } else if kind == EV_KEY {
                            if let Some(out) = o.decoder.key(code, value, button) {
                                deliver(Event::Key(out));
                            }
                        }
                    }
                }
                Some(Err(e)) if e.kind() == std::io::ErrorKind::WouldBlock => {}
                _ => {
                    close(&mut open, path, &deliver);
                    scanned = Instant::now() - RESCAN; // say what is left straight away
                }
            }
        }
        report(&open, &mut kinds, &deliver); // a pad's first press shows it is the button
    }
}

/// Say what kinds of device there are, when that changes.
fn report(open: &HashMap<PathBuf, Open>, kinds: &mut Option<Vec<Kind>>, deliver: &impl Fn(Event)) {
    let mut now: Vec<Kind> = open.values().map(|o| o.decoder.seen_as()).collect();
    now.sort_by_key(|k| *k as u8);
    now.dedup();
    if kinds.as_ref() != Some(&now) {
        deliver(Event::Devices(now.clone()));
        *kinds = Some(now);
    }
}

fn close(open: &mut HashMap<PathBuf, Open>, path: &Path, deliver: &impl Fn(Event)) {
    if let Some(mut o) = open.remove(path) {
        crate::link::log::info(&format!("keys: {} went away", o.name));
        for out in o.decoder.release_all() {
            deliver(Event::Key(out));
        }
        for c in o.down {
            deliver(Event::Pad(c, false)); // pulled out with a key held
        }
    }
}

/// One `struct input_event`: its type, code and value (the time before them is not needed).
pub fn parse(ev: &[u8]) -> (u16, u16, i32) {
    let at = EVENT_SIZE - 8;
    let kind = u16::from_ne_bytes([ev[at], ev[at + 1]]);
    let code = u16::from_ne_bytes([ev[at + 2], ev[at + 3]]);
    let value = i32::from_ne_bytes([ev[at + 4], ev[at + 5], ev[at + 6], ev[at + 7]]);
    (kind, code, value)
}

/// One key report, as the kernel writes it.
#[cfg(test)]
fn event(code: u16, value: i32) -> Vec<u8> {
    let mut out = vec![0u8; EVENT_SIZE];
    let at = EVENT_SIZE - 8;
    out[at..at + 2].copy_from_slice(&EV_KEY.to_ne_bytes());
    out[at + 2..at + 4].copy_from_slice(&code.to_ne_bytes());
    out[at + 4..at + 8].copy_from_slice(&value.to_ne_bytes());
    out
}

pub(crate) fn open_device(path: &Path, grab: bool) -> std::io::Result<File> {
    use std::os::unix::ffi::OsStrExt;
    let c = std::ffi::CString::new(path.as_os_str().as_bytes())?;
    // A FIFO is opened for writing too, so it never reads as closed when a writer goes away.
    let fifo = std::fs::metadata(path).map(|m| std::os::unix::fs::FileTypeExt::is_fifo(&m.file_type()))?;
    let flags = libc::O_NONBLOCK | libc::O_CLOEXEC | if fifo { libc::O_RDWR } else { libc::O_RDONLY };
    // SAFETY: c is a valid C string.
    let fd = unsafe { libc::open(c.as_ptr(), flags) };
    if fd < 0 {
        return Err(std::io::Error::last_os_error());
    }
    // SAFETY: fd was just opened and is owned here.
    let file = unsafe { File::from_raw_fd(fd) };
    if grab {
        const EVIOCGRAB: libc::c_ulong = (1 << 30) | (4 << 16) | ((b'E' as libc::c_ulong) << 8) | 0x90;
        // SAFETY: an ioctl on our own fd with an int argument.
        let r = unsafe { libc::ioctl(fd, EVIOCGRAB as _, 1 as libc::c_int) };
        if r < 0 {
            crate::link::log::info(&format!(
                "keys: can't take {} for the screen alone: {}",
                path.display(),
                std::io::Error::last_os_error()
            ));
        }
    }
    Ok(file)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn feed(d: &mut Decoder, keys: &[(u16, i32)]) -> Vec<Out> {
        keys.iter().filter_map(|(c, v)| d.key(*c, *v, None)).collect()
    }

    fn p(s: &str) -> Out {
        Out::Press(s.into())
    }

    fn r(s: &str) -> Out {
        Out::Release(s.into())
    }

    #[test]
    fn letters_shift_and_caps_lock() {
        let mut d = Decoder::new(Kind::Keyboard, "us");
        assert_eq!(feed(&mut d, &[(35, 1), (35, 0)]), vec![p("h"), r("h")]);
        assert_eq!(
            feed(&mut d, &[(KEY_LEFTSHIFT, 1), (35, 1), (KEY_LEFTSHIFT, 0), (35, 0)]),
            vec![p("\u{10}"), p("H"), r("\u{10}"), r("H")],
            "a key lets go as what it said, whatever is held by then"
        );
        assert_eq!(feed(&mut d, &[(KEY_CAPSLOCK, 1), (KEY_CAPSLOCK, 0), (30, 1), (30, 0)]), vec![p("A"), r("A")]);
        assert_eq!(feed(&mut d, &[(2, 1), (2, 0)]), vec![p("1"), r("1")], "Caps Lock leaves digits alone");
    }

    #[test]
    fn british_layout_and_alt_gr() {
        let mut d = Decoder::new(Kind::Keyboard, "gb");
        let typed: Vec<Out> = feed(&mut d, &[(KEY_LEFTSHIFT, 1), (3, 1), (3, 0), (4, 1), (4, 0), (40, 1), (40, 0)]);
        assert_eq!(&typed[1..], &[p("\""), r("\""), p("£"), r("£"), p("@"), r("@")]);
        let mut d = Decoder::new(Kind::Keyboard, "gb");
        assert_eq!(feed(&mut d, &[(KEY_RIGHTALT, 1), (5, 1), (5, 0), (KEY_RIGHTALT, 0)]), vec![p("€"), r("€")]);
        let mut us = Decoder::new(Kind::Keyboard, "us");
        assert_eq!(feed(&mut us, &[(KEY_LEFTSHIFT, 1), (3, 1)])[1], p("@"));
    }

    #[test]
    fn named_keys_ctrl_and_repeats() {
        let mut d = Decoder::new(Kind::Keyboard, "us");
        assert_eq!(feed(&mut d, &[(KEY_ESC, 1)]), vec![p("\u{1b}")]);
        assert_eq!(
            feed(&mut d, &[(KEY_ENTER, 1), (KEY_ENTER, 2), (KEY_ENTER, 0)]),
            vec![p("\n"), Out::Repeat("\n".into()), r("\n")]
        );
        assert_eq!(feed(&mut d, &[(KEY_LEFT, 1)]), vec![p("\u{F702}")]);
        assert_eq!(feed(&mut d, &[(66, 1)]), vec![p("\u{F70B}")]);
        assert_eq!(feed(&mut d, &[(183, 1)]), vec![p("\u{F710}")], "F13");
        // Ctrl+N says n with Control held (Slint keeps the modifiers).
        assert_eq!(feed(&mut d, &[(KEY_LEFTCTRL, 1), (49, 1)]), vec![p("\u{11}"), p("n")]);
        // Left Alt and Meta type nothing.
        let mut d = Decoder::new(Kind::Keyboard, "us");
        assert_eq!(feed(&mut d, &[(KEY_LEFTALT, 1), (30, 1), (30, 0)]), vec![p("\u{12}")]);
        // A repeat of a key never seen going down says nothing.
        assert_eq!(feed(&mut d, &[(31, 2)]), vec![]);
    }

    #[test]
    fn the_button_wherever_it_is() {
        let mut d = Decoder::new(Kind::Keyboard, "us");
        assert_eq!(d.key(70, 1, Some(70)), Some(p("\u{F70B}")), "the button setting's key");
        assert_eq!(d.key(KEY_VOICECOMMAND, 1, None), Some(p("\u{F70B}")));
        let mut b = Decoder::new(Kind::Button, "us");
        assert_eq!(b.key(KEY_ENTER, 1, None), Some(p("\u{F70B}")), "any key of a button device");
        assert_eq!(b.release_all(), vec![r("\u{F70B}")]);
    }

    #[test]
    fn a_one_key_pad_that_calls_itself_a_keyboard_is_the_button() {
        let mut pad = Decoder::new(Kind::Keyboard, "us");
        assert_eq!(pad.seen_as(), Kind::Keyboard, "until it is pressed, it is what it says");
        assert_eq!(pad.key(183, 1, Some(183)), Some(p("\u{F70B}")));
        pad.key(183, 0, Some(183));
        assert_eq!(pad.seen_as(), Kind::Button);
        // It types: a keyboard after all (a keyboard with F13 as the button).
        pad.key(30, 1, Some(183));
        assert_eq!(pad.seen_as(), Kind::Keyboard);
    }

    #[test]
    fn button_setting_names() {
        assert_eq!(button_code("f13"), Some(183));
        assert_eq!(button_code("F8"), Some(66));
        assert_eq!(button_code("f11"), Some(87));
        assert_eq!(button_code("scrolllock"), Some(70));
        assert_eq!(button_code("voice"), Some(KEY_VOICECOMMAND));
        assert_eq!(button_code("57"), None, "Space types");
        assert_eq!(button_code("a"), None);
        assert_eq!(button_code(""), None);
    }

    #[test]
    fn layouts_from_the_setting_or_the_system() {
        let dir = std::env::temp_dir().join(format!("lantern-kb-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("keyboard");
        std::fs::write(&file, "XKBMODEL=\"pc105\"\nXKBLAYOUT=\"gb\"\n").unwrap();
        assert_eq!(layout_name("", &file), "gb");
        assert_eq!(layout_name("us", &file), "us");
        std::fs::write(&file, "XKBLAYOUT=\"de\"\n").unwrap();
        assert_eq!(layout_name("", &file), "us");
        assert_eq!(layout_name("uk", &file), "gb");
        assert_eq!(layout_name("", &dir.join("missing")), "us");
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn devices_sorted_out() {
        // What a Pi 4 with a K380 and a USB microphone has (its /sys/class/input).
        let k380 = bits("40000000000000 0 1000002000007 ff9f307ac1405fff febeffdfffefffff fffffffffffffffe");
        assert_eq!(classify(&k380, 5, "Keyboard K380 Keyboard", None), Some(Kind::Keyboard));
        let cec = bits(
            "ffffc000000000 3ff 0 400000320fc200 40830c900000000 0 210300 49d2c040ec00 1e378000000000 8010000010000000",
        );
        assert_eq!(classify(&cec, BUS_CEC, "vc4-hdmi-0", None), None);
        // The microphone's volume keys: not a button unless the setting names one of them.
        let volume = bits("e000000000000 0");
        assert_eq!(classify(&volume, 3, "C-Media Electronics Inc. USB PnP Sound Device", None), None);
        assert_eq!(classify(&volume, 3, "C-Media", Some(113)), Some(Kind::Button));
        // A gpio-keys button sending KEY_VOICECOMMAND (0x246).
        let mut button = vec![0u64; 10];
        button[0x246 / 64] |= 1 << (0x246 % 64);
        assert_eq!(classify(&button, 0x19, "button@1a", None), Some(Kind::Button));
    }

    #[test]
    fn a_pad_sends_controls_and_never_types() {
        let codes = pad_codes("");
        assert_eq!(control(EV_KEY, 183, 1, &codes), Some((Control::Left, true)));
        assert_eq!(control(EV_KEY, 185, 0, &codes), Some((Control::Right, false)));
        assert_eq!(control(EV_KEY, 187, 1, &codes), Some((Control::TurnOn, true)));
        assert_eq!(control(EV_KEY, 188, 1, &codes), Some((Control::Knob, true)));
        assert_eq!(control(EV_KEY, 183, 2, &codes), None, "a key repeating");
        assert_eq!(control(EV_KEY, KEY_ENTER, 1, &codes), None, "a key it was not said to have");
        let own = pad_codes("1 2 F24 wheeldown wheelup enter");
        assert_eq!(own, [2, 3, 194, WHEEL_DOWN, WHEEL_UP, KEY_ENTER]);
        assert_eq!(control(EV_REL, REL_WHEEL, -1, &own), Some((Control::TurnBack, true)));
        assert_eq!(control(EV_REL, 0, 5, &own), None, "a mouse moving");
        assert_eq!(pad_codes("a b"), codes, "not six: the usual ones");
        assert_eq!(pad_codes("q z 0 left right space"), [16, 44, 11, KEY_LEFT, KEY_RIGHT, KEY_SPACE]);
    }

    #[test]
    fn a_pad_is_known_by_its_maker() {
        let root = std::env::temp_dir().join(format!("lantern-pad-{}", std::process::id()));
        for (n, vendor) in [(6, "1189"), (7, "046d")] {
            let dev = root.join(format!("event{n}/device"));
            std::fs::create_dir_all(dev.join("capabilities")).unwrap();
            std::fs::create_dir_all(dev.join("id")).unwrap();
            std::fs::write(dev.join("name"), "HID\n").unwrap();
            std::fs::write(dev.join("id/bustype"), "0003\n").unwrap();
            std::fs::write(dev.join("id/vendor"), format!("{vendor}\n")).unwrap();
            std::fs::write(
                dev.join("capabilities/key"),
                "1000000000007 ff800000000007ff febeffdff3cfffff fffffffffffffffe\n",
            )
            .unwrap();
        }
        let kinds: Vec<Kind> = find(&root, None).into_iter().map(|(_, _, k)| k).collect();
        std::fs::remove_dir_all(&root).ok();
        assert_eq!(kinds, [Kind::Pad, Kind::Keyboard]);
    }

    #[test]
    fn events_round_trip() {
        let ev = event(KEY_SPACE, 1);
        assert_eq!(ev.len(), EVENT_SIZE);
        assert_eq!(parse(&ev), (EV_KEY, KEY_SPACE, 1));
    }
}
