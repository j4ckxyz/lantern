// SPDX-License-Identifier: GPL-3.0-only
//! The touch panel, read from `/dev/input` (evdev): the small panel's resistive layer (an
//! XPT2046, which Linux drives as an ADS7846), or any other single-touch panel.
//!
//! A resistive panel is noisy, so:
//!
//! - a reading counts only with the pen down and enough pressure;
//! - a touch begins after two readings in a row that agree, and ends only after the pen has been
//!   up for a moment, so a flicker of contact is not a second tap;
//! - a touch moves by the middle of its last three readings, so the stray one as the pen lifts
//!   does not count;
//! - raw readings become pixels through a calibration: targets to press ([`Calibration`]), saved
//!   in the `touch_calibration` setting that both screens share. It also takes care of the panel
//!   being turned or mirrored.
//!
//! bind.rs decides what a touch does; Slint's own touch areas do most of it.

use std::fs::File;
use std::io::Read;
use std::os::fd::AsRawFd;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

const EV_SYN: u16 = 0;
const EV_KEY: u16 = 1;
const EV_ABS: u16 = 3;
const SYN_REPORT: u16 = 0;
const BTN_TOUCH: u16 = 0x14a;
const ABS_X: u16 = 0x00;
const ABS_Y: u16 = 0x01;
const ABS_PRESSURE: u16 = 0x18;
const ABS_MT_POSITION_X: u16 = 0x35;
const EVENT_SIZE: usize = std::mem::size_of::<libc::input_event>();

/// The pen must stay up this long before a touch is over.
const RELEASE: Duration = Duration::from_millis(60);
/// Readings below this share of the panel's pressure range are not a touch.
const PRESSURE_SHARE: f64 = 0.05;
/// Two readings closer than this share of each axis's range are steady.
const STEADY_SHARE: f64 = 0.04;
const RESCAN: Duration = Duration::from_secs(2);

/// What the panel says, in its own units.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Event {
    /// A panel is there to touch, or no longer is.
    Present(bool),
    /// The panel is one with its display (a phone's kind, not a layer stuck on): these ranges are the
    /// display's own corners, so it needs no lining up.
    Direct(Ranges),
    Down(f64, f64),
    Move(f64, f64),
    Up,
}

/// The ranges the driver reports, from `EVIOCGABS`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Ranges {
    pub x: (i32, i32),
    pub y: (i32, i32),
    pub pressure: (i32, i32),
}

impl Default for Ranges {
    /// What the ADS7846 driver reports, set up as docs/small-display.md has it.
    fn default() -> Self {
        Ranges { x: (0, 4095), y: (0, 4095), pressure: (0, 255) }
    }
}

/// Raw reports in, steady touches out.
pub struct Steady {
    min_pressure: f64,
    tolerance: (f64, f64),
    x: i32,
    y: i32,
    pressure: Option<i32>,
    contact: bool,
    recent: Vec<(i32, i32)>,
    touching: bool,
    up_since: Option<Instant>,
}

fn middle(mut v: Vec<i32>) -> f64 {
    v.sort_unstable();
    v[v.len() / 2] as f64
}

impl Steady {
    pub fn new(r: Ranges) -> Self {
        let span = |(low, high): (i32, i32)| (high - low).max(0) as f64;
        Steady {
            min_pressure: r.pressure.0 as f64 + span(r.pressure) * PRESSURE_SHARE,
            tolerance: ((span(r.x) * STEADY_SHARE).max(4.0), (span(r.y) * STEADY_SHARE).max(4.0)),
            x: 0,
            y: 0,
            pressure: None,
            contact: false,
            recent: Vec::new(),
            touching: false,
            up_since: None,
        }
    }

    /// One event from the device: its type, code and value.
    pub fn feed(&mut self, (kind, code, value): (u16, u16, i32), now: Instant) -> Option<Event> {
        match (kind, code) {
            (EV_ABS, ABS_X) => self.x = value,
            (EV_ABS, ABS_Y) => self.y = value,
            (EV_ABS, ABS_PRESSURE) => self.pressure = Some(value),
            (EV_KEY, BTN_TOUCH) => self.contact = value != 0,
            (EV_SYN, SYN_REPORT) => return self.report(now),
            _ => {}
        }
        None
    }

    fn report(&mut self, now: Instant) -> Option<Event> {
        let pressed = self.contact && self.pressure.is_none_or(|p| p as f64 >= self.min_pressure);
        if !pressed {
            if self.touching {
                self.up_since.get_or_insert(now);
            } else {
                self.recent.clear();
            }
            return None;
        }
        let at = (self.x, self.y);
        if !self.touching && self.recent.last().is_some_and(|last| !self.close(*last, at)) {
            self.recent.clear(); // it jumped as the pen landed: start again from here
        }
        self.recent.push(at);
        if self.recent.len() > 3 {
            self.recent.remove(0);
        }
        if self.recent.len() < 2 {
            return None;
        }
        self.up_since = None; // after a flicker, the same touch goes on
        let x = middle(self.recent.iter().map(|p| p.0).collect());
        let y = middle(self.recent.iter().map(|p| p.1).collect());
        if self.touching {
            return Some(Event::Move(x, y));
        }
        self.touching = true;
        Some(Event::Down(x, y))
    }

    fn close(&self, a: (i32, i32), b: (i32, i32)) -> bool {
        (a.0 - b.0).abs() as f64 <= self.tolerance.0 && (a.1 - b.1).abs() as f64 <= self.tolerance.1
    }

    /// Ends a touch whose pen has stayed up long enough.
    pub fn tick(&mut self, now: Instant) -> Option<Event> {
        if self.up_since.is_some_and(|since| now.duration_since(since) >= RELEASE) {
            return self.end();
        }
        None
    }

    /// Ends any touch at once (the panel went away).
    pub fn end(&mut self) -> Option<Event> {
        self.up_since = None;
        self.recent.clear();
        std::mem::take(&mut self.touching).then_some(Event::Up)
    }

    fn lifting(&self) -> bool {
        self.up_since.is_some()
    }
}

// -- calibration ----------------------------------------------------------------------------------

/// Raw readings to pixels: `x = a·rx + b·ry + c`, `y = d·rx + e·ry + f`.
pub type Matrix = [f64; 6];

pub fn apply(m: &Matrix, (rx, ry): (f64, f64)) -> (f64, f64) {
    (m[0] * rx + m[1] * ry + m[2], m[3] * rx + m[4] * ry + m[5])
}

/// The map for a panel that is one with its display: its corners are the display's, turned as the
/// picture (`width` by `height` pixels) is.
pub fn direct(r: &Ranges, width: f64, height: f64, turn: u32) -> Matrix {
    let (sx, sy) = ((r.x.1 - r.x.0).max(1) as f64, (r.y.1 - r.y.0).max(1) as f64);
    let (x0, y0) = (r.x.0 as f64, r.y.0 as f64);
    let (w, h) = (width, height);
    match turn {
        90 => [0.0, w / sy, -y0 * w / sy, -h / sx, 0.0, h + x0 * h / sx],
        180 => [-w / sx, 0.0, w + x0 * w / sx, 0.0, -h / sy, h + y0 * h / sy],
        270 => [0.0, -w / sy, w + y0 * w / sy, h / sx, 0.0, -x0 * h / sx],
        _ => [w / sx, 0.0, -x0 * w / sx, 0.0, h / sy, -y0 * h / sy],
    }
}

/// The map taking three raw readings to three points, or None when the readings are (nearly) in
/// a line, as three taps in one place are.
pub fn solve(points: &[(f64, f64)], raw: &[(f64, f64)]) -> Option<Matrix> {
    let [(x0, y0), (x1, y1), (x2, y2)] = <[(f64, f64); 3]>::try_from(raw).ok()?;
    let (ax, ay, bx, by) = (x1 - x0, y1 - y0, x2 - x0, y2 - y0);
    let det = ax * by - bx * ay;
    // The targets make a large triangle: one place tapped three times (the driver's readings go
    // to 4095), or a sliver, against its own sides, is a wrong tap.
    let sides = (ax.hypot(ay) * bx.hypot(by)).max((ax - bx).hypot(ay - by).powi(2));
    if sides < 100.0 * 100.0 || det.abs() < sides * 0.1 {
        return None;
    }
    let row = |v: [f64; 3]| {
        let (p, q) = (v[1] - v[0], v[2] - v[0]);
        let (a, b) = ((p * by - q * ay) / det, (q * ax - p * bx) / det);
        [a, b, v[0] - a * x0 - b * y0]
    };
    let x = row([points.first()?.0, points.get(1)?.0, points.get(2)?.0]);
    let y = row([points[0].1, points[1].1, points[2].1]);
    Some([x[0], x[1], x[2], y[0], y[1], y[2]])
}

/// The `touch_calibration` setting: six numbers, or nothing.
pub fn matrix(setting: Option<&serde_json::Value>) -> Option<Matrix> {
    let numbers: Vec<f64> = setting?.as_array()?.iter().filter_map(|v| v.as_f64()).collect();
    <Matrix>::try_from(numbers).ok().filter(|m| m.iter().all(|v| v.is_finite()))
}

/// How a tap on a target went.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Tap {
    /// On to the next target.
    Next,
    /// The last target was hit: this is the calibration.
    Done(Matrix),
    /// The three taps make no sense together, or the fourth missed: from the start again.
    Again,
}

/// Lining the panel up with the picture: three targets to press, and a fourth that must be hit
/// with what the first three gave, so a slip of the pen is never saved.
#[derive(Debug)]
pub struct Calibration {
    width: f64,
    height: f64,
    taps: Vec<(f64, f64)>,
    matrix: Option<Matrix>,
    samples: Vec<(f64, f64)>,
    pub again: bool,
    pub since: Instant,
}

pub const TARGETS: usize = 4;

impl Calibration {
    /// `width` and `height` in the panel's own pixels, as the setting's numbers are.
    pub fn new(width: f64, height: f64, now: Instant) -> Self {
        Calibration { width, height, taps: Vec::new(), matrix: None, samples: Vec::new(), again: false, since: now }
    }

    fn points(&self) -> [(f64, f64); TARGETS] {
        [(0.15, 0.20), (0.85, 0.50), (0.35, 0.85), (0.62, 0.25)].map(|(x, y)| (x * self.width, y * self.height))
    }

    /// Which target is up, counting from 0.
    pub fn at(&self) -> usize {
        self.taps.len()
    }

    /// Where that target is.
    pub fn target(&self) -> (f64, f64) {
        self.points()[self.at().min(TARGETS - 1)]
    }

    pub fn sample(&mut self, x: f64, y: f64) {
        self.samples.push((x, y));
    }

    /// The pen is on the target now.
    pub fn sampling(&self) -> bool {
        !self.samples.is_empty()
    }

    /// The pen lifted. None when it had not touched since the target appeared.
    pub fn lifted(&mut self, now: Instant) -> Option<Tap> {
        if self.samples.is_empty() {
            return None;
        }
        self.since = now;
        let mid = |mut v: Vec<f64>| {
            v.sort_by(f64::total_cmp);
            v[v.len() / 2]
        };
        let samples = std::mem::take(&mut self.samples);
        let raw = (mid(samples.iter().map(|s| s.0).collect()), mid(samples.iter().map(|s| s.1).collect()));
        let points = self.points();
        if let Some(m) = self.matrix {
            let (x, y) = apply(&m, raw);
            let (tx, ty) = points[TARGETS - 1];
            if (x - tx).hypot(y - ty) <= (self.width.max(self.height) * 0.06).max(12.0) {
                return Some(Tap::Done(m.map(|v| (v * 1e6).round() / 1e6)));
            }
            return Some(self.restart());
        }
        self.taps.push(raw);
        if self.taps.len() == TARGETS - 1 {
            self.matrix = solve(&points[..TARGETS - 1], &self.taps);
            if self.matrix.is_none() {
                return Some(self.restart());
            }
        }
        self.again = false;
        Some(Tap::Next)
    }

    fn restart(&mut self) -> Tap {
        self.taps.clear();
        self.matrix = None;
        self.again = true;
        Tap::Again
    }
}

// -- reading the device ---------------------------------------------------------------------------

/// The panel's event device: the one `setting` (`display_touch`) names, by its path or name; with
/// no setting, a name like ADS7846 first, else anything that reports a touch with X and Y.
pub fn find(root: &Path, setting: &str) -> Option<(PathBuf, String)> {
    let mut found: Vec<(bool, u32, PathBuf, String)> = Vec::new();
    for e in std::fs::read_dir(root).ok()?.filter_map(|e| e.ok()) {
        let entry = e.file_name().to_string_lossy().to_string();
        let Some(number) = entry.strip_prefix("event").and_then(|n| n.parse::<u32>().ok()) else { continue };
        let read = |p: &str| std::fs::read_to_string(e.path().join("device").join(p)).map(|s| s.trim().to_string());
        let (Ok(name), Ok(abs), Ok(keys)) = (read("name"), read("capabilities/abs"), read("capabilities/key")) else {
            continue;
        };
        let has = |text: &str, code: u16| {
            crate::evdev::bits(text).get(code as usize / 64).is_some_and(|w| w >> (code % 64) & 1 == 1)
        };
        if !(has(&abs, ABS_X) && has(&abs, ABS_Y) && has(&keys, BTN_TOUCH)) {
            continue;
        }
        let path = PathBuf::from("/dev/input").join(&entry);
        if !setting.is_empty() && setting != "auto" && Path::new(setting) != path && setting != name {
            continue;
        }
        let lower = name.to_ascii_lowercase();
        let known = ["ads7846", "xpt2046", "touchscreen"].iter().any(|w| lower.contains(w));
        found.push((!known, number, path, name));
    }
    found.sort();
    found.into_iter().next().map(|(_, _, path, name)| (path, name))
}

fn range(file: &File, code: u16) -> Option<(i32, i32)> {
    let mut info = [0i32; 6]; // value, minimum, maximum, fuzz, flat, resolution
    let request = (2 << 30) | (24 << 16) | ((b'E' as libc::c_ulong) << 8) | (0x40 + code as libc::c_ulong);
    // SAFETY: EVIOCGABS writes one struct input_absinfo, six 32-bit integers, into info.
    let r = unsafe { libc::ioctl(file.as_raw_fd(), request as _, info.as_mut_ptr()) };
    (r >= 0 && info[2] > info[1]).then_some((info[1], info[2]))
}

/// Where touches come from: the `display_touch` setting, or a file or FIFO of raw reports (for
/// trying the screen without a panel).
pub enum Source {
    Device(String),
    File(PathBuf),
}

/// Reads touches forever on its own thread, handing each to `deliver`.
pub fn spawn(source: Source, deliver: impl Fn(Event) + Send + 'static) {
    std::thread::Builder::new().name("touch".into()).spawn(move || run(source, deliver)).expect("a thread for touch");
}

fn run(source: Source, deliver: impl Fn(Event)) {
    let mut complained = false;
    loop {
        let found = match &source {
            Source::Device(setting) => find(Path::new("/sys/class/input"), setting),
            Source::File(p) => Some((p.clone(), format!("touches from {}", p.display()))),
        };
        if let Some((path, name)) = found {
            match crate::evdev::open_device(&path, false) {
                Ok(file) => {
                    crate::link::log::info(&format!("touch: reading {name}"));
                    complained = false;
                    deliver(Event::Present(true));
                    read(file, &deliver);
                    deliver(Event::Present(false));
                    crate::link::log::info(&format!("touch: {name} went away"));
                }
                Err(e) if !complained => {
                    complained = true;
                    crate::link::log::info(&format!("touch: can't read {} ({name}): {e}", path.display()));
                }
                Err(_) => {}
            }
        }
        std::thread::sleep(RESCAN);
    }
}

/// Reads one device until it goes away.
fn read(mut file: File, deliver: &impl Fn(Event)) {
    let d = Ranges::default();
    let ranges = Ranges {
        x: range(&file, ABS_X).unwrap_or(d.x),
        y: range(&file, ABS_Y).unwrap_or(d.y),
        pressure: range(&file, ABS_PRESSURE).unwrap_or(d.pressure),
    };
    if range(&file, ABS_MT_POSITION_X).is_some() {
        deliver(Event::Direct(ranges)); // several fingers: a capacitive panel
    }
    let mut steady = Steady::new(ranges);
    let mut partial: Vec<u8> = Vec::new();
    let mut buf = [0u8; EVENT_SIZE * 64];
    loop {
        let mut fd = libc::pollfd { fd: file.as_raw_fd(), events: libc::POLLIN, revents: 0 };
        // SAFETY: fd is one valid pollfd.
        let n = unsafe { libc::poll(&mut fd, 1, if steady.lifting() { 15 } else { 1000 }) };
        if n > 0 {
            match file.read(&mut buf) {
                Ok(len) if len > 0 => {
                    partial.extend_from_slice(&buf[..len]);
                    let whole = partial.len() / EVENT_SIZE * EVENT_SIZE;
                    let events: Vec<u8> = partial.drain(..whole).collect();
                    // Only the newest place of a run of moves matters: the panel reports far more
                    // often than the screen draws.
                    let mut last_move = None;
                    for ev in events.as_chunks::<EVENT_SIZE>().0 {
                        match steady.feed(crate::evdev::parse(ev), Instant::now()) {
                            Some(m @ Event::Move(..)) => last_move = Some(m),
                            Some(e) => deliver(e),
                            None => {}
                        }
                    }
                    if let Some(m) = last_move {
                        deliver(m);
                    }
                }
                Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::Interrupted) => {}
                _ => break,
            }
        }
        if let Some(e) = steady.tick(Instant::now()) {
            deliver(e);
        }
    }
    if let Some(e) = steady.end() {
        deliver(e);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_phones_kind_of_panel_needs_no_lining_up() {
        // The Touch Display 2, 720 by 1280, turned to landscape: the picture's top left corner is the
        // panel's top right.
        let r = Ranges { x: (0, 719), y: (0, 1279), pressure: (0, 255) };
        let near = |(ax, ay): (f64, f64), (bx, by): (f64, f64)| (ax - bx).hypot(ay - by) < 3.0;
        assert!(near(apply(&direct(&r, 1280.0, 720.0, 90), (719.0, 0.0)), (0.0, 0.0)));
        assert!(near(apply(&direct(&r, 1280.0, 720.0, 90), (0.0, 1279.0)), (1280.0, 720.0)));
        assert!(near(apply(&direct(&r, 1280.0, 720.0, 270), (0.0, 1279.0)), (0.0, 0.0)));
        assert!(near(apply(&direct(&r, 720.0, 1280.0, 180), (719.0, 1279.0)), (0.0, 0.0)));
        assert!(near(apply(&direct(&r, 720.0, 1280.0, 0), (100.0, 200.0)), (100.0, 200.0)));
    }

    fn press(s: &mut Steady, x: i32, y: i32, p: i32, now: Instant) -> Option<Event> {
        s.feed((EV_KEY, BTN_TOUCH, 1), now);
        s.feed((EV_ABS, ABS_X, x), now);
        s.feed((EV_ABS, ABS_Y, y), now);
        s.feed((EV_ABS, ABS_PRESSURE, p), now);
        s.feed((EV_SYN, SYN_REPORT, 0), now)
    }

    fn lift(s: &mut Steady, now: Instant) -> Option<Event> {
        s.feed((EV_KEY, BTN_TOUCH, 0), now);
        s.feed((EV_ABS, ABS_PRESSURE, 0), now);
        s.feed((EV_SYN, SYN_REPORT, 0), now)
    }

    #[test]
    fn a_touch_starts_when_steady_and_ends_after_a_moment() {
        let t = Instant::now();
        let mut s = Steady::new(Ranges::default());
        assert_eq!(press(&mut s, 500, 3000, 200, t), None, "one reading is not a touch");
        assert_eq!(press(&mut s, 2000, 2000, 200, t), None, "nor are two far apart");
        assert_eq!(press(&mut s, 2010, 2005, 200, t), Some(Event::Down(2010.0, 2005.0)));
        // One stray reading in three does not move it.
        press(&mut s, 2012, 2004, 200, t);
        assert_eq!(press(&mut s, 3900, 90, 200, t), Some(Event::Move(2012.0, 2004.0)));
        lift(&mut s, t);
        assert_eq!(s.tick(t + Duration::from_millis(30)), None);
        assert!(matches!(press(&mut s, 2011, 2003, 200, t), Some(Event::Move(..))), "a flicker: the same touch");
        lift(&mut s, t);
        assert_eq!(s.tick(t + Duration::from_millis(61)), Some(Event::Up));
        assert_eq!(s.tick(t + Duration::from_millis(200)), None, "once");
    }

    #[test]
    fn a_light_brush_is_not_a_touch() {
        let t = Instant::now();
        let mut s = Steady::new(Ranges::default());
        for _ in 0..5 {
            assert_eq!(press(&mut s, 2000, 2000, 5, t), None);
        }
        assert_eq!(s.end(), None);
    }

    /// A panel on its side and mirrored, as the ILI9341's is with rotate=270.
    fn raw(x: f64, y: f64) -> (f64, f64) {
        (3800.0 - y * 14.6, 250.0 + x * 11.2)
    }

    fn tap(c: &mut Calibration, at: (f64, f64)) -> Option<Tap> {
        let (x, y) = raw(at.0, at.1);
        c.sample(x + 3.0, y - 2.0);
        c.sample(x, y);
        c.sample(x - 2.0, y + 4.0);
        c.lifted(Instant::now())
    }

    #[test]
    fn four_targets_line_up_a_turned_panel() {
        let mut c = Calibration::new(320.0, 240.0, Instant::now());
        assert_eq!(c.lifted(Instant::now()), None, "the touch that opened it is not a tap");
        for n in 0..3 {
            assert_eq!(c.at(), n);
            let target = c.target();
            assert_eq!(tap(&mut c, target), Some(Tap::Next));
        }
        let target = c.target();
        let Some(Tap::Done(m)) = tap(&mut c, target) else { panic!("the fourth was hit") };
        for (x, y) in [(0.0, 0.0), (319.0, 0.0), (0.0, 239.0), (319.0, 239.0), (160.0, 120.0)] {
            let (px, py) = apply(&m, raw(x, y));
            assert!((px - x).abs() < 1.0 && (py - y).abs() < 1.0, "{x},{y} came out at {px},{py}");
        }
    }

    #[test]
    fn a_slip_starts_again_and_is_never_saved() {
        let mut c = Calibration::new(320.0, 240.0, Instant::now());
        // Three taps in one place.
        tap(&mut c, (100.0, 100.0));
        tap(&mut c, (101.0, 100.0));
        assert_eq!(tap(&mut c, (100.0, 101.0)), Some(Tap::Again));
        assert_eq!((c.at(), c.again), (0, true));
        // The second tap was wrong, so the fourth misses.
        let t = c.target();
        tap(&mut c, t);
        tap(&mut c, (180.0, 60.0));
        let t = c.target();
        tap(&mut c, t);
        let t = c.target();
        assert_eq!(tap(&mut c, t), Some(Tap::Again));
    }

    #[test]
    fn the_setting() {
        let v = serde_json::json!([0.0, 0.08, -20.0, -0.07, 0, 260.0]);
        assert_eq!(matrix(Some(&v)), Some([0.0, 0.08, -20.0, -0.07, 0.0, 260.0]));
        assert_eq!(matrix(Some(&serde_json::json!([]))), None);
        assert_eq!(matrix(Some(&serde_json::json!(null))), None);
        assert_eq!(matrix(None), None);
    }

    #[test]
    fn finds_the_panel_and_not_a_mouse_or_a_keyboard() {
        let root = std::env::temp_dir().join(format!("lantern-touch-{}", std::process::id()));
        let device = |n: u32, name: &str, abs: &str, key: &str| {
            let d = root.join(format!("event{n}/device/capabilities"));
            std::fs::create_dir_all(&d).unwrap();
            std::fs::write(d.join("../name"), format!("{name}\n")).unwrap();
            std::fs::write(d.join("abs"), abs).unwrap();
            std::fs::write(d.join("key"), key).unwrap();
        };
        device(0, "Logitech K380", "0", "1000000000007 ff9f207ac14057ff febeffdfffefffff fffffffffffffffe");
        device(1, "Some pad", "3", "400 0 0 0 0 0");
        device(2, "ADS7846 Touchscreen", "1000003", "400 0 0 0 0 0");
        assert_eq!(find(&root, ""), Some(("/dev/input/event2".into(), "ADS7846 Touchscreen".into())));
        assert_eq!(find(&root, "Some pad").map(|f| f.1), Some("Some pad".into()));
        assert_eq!(find(&root, "/dev/input/event1").map(|f| f.1), Some("Some pad".into()));
        assert_eq!(find(&root, "Logitech K380"), None);
        std::fs::remove_dir_all(&root).unwrap();
    }
}
