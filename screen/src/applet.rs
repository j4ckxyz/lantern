// SPDX-License-Identifier: GPL-3.0-only
//! The mini app that is open: its controls, which of them has the focus, and what a knob, a key or a
//! finger does to them. The service has already checked the app and filled it in (`app.open`,
//! docs/local-api.md); this only says which control was worked, and a slider's number.
//!
//! With one slider and no more than one button there is nothing to choose between, so a knob works the
//! slider and its press is the button. Otherwise a turn moves between the controls, a press works a
//! button, and on a slider it takes hold: the knob moves it until the next press.

use serde_json::Value;
use std::time::{Duration, Instant};

/// A slider moved here stays where it was put for this long, while what it works catches up.
const SETTLE: Duration = Duration::from_millis(2500);

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Control {
    Button,
    Slider { min: f64, max: f64, step: f64, value: f64 },
}

/// What to do about a turn, a press or a touch.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Does {
    Nothing,
    /// The focus moved, or took hold.
    Show,
    /// A button: tell the service.
    Press(usize),
    /// A slider is at this number now.
    Slide(usize, f64),
    Close,
}

#[derive(Debug, Default)]
pub struct Applet {
    pub id: String,
    pub rev: String,
    /// As the service sent it, for drawing.
    pub app: Value,
    /// By number; those that did not fit the screen are not here.
    controls: Vec<(usize, Control)>,
    at: usize,
    /// The focus shows: something without a finger moved it.
    pub pointed: bool,
    pub held: bool,
    /// The slider moved here, where to, and when.
    moved: Option<(usize, f64, Instant)>,
}

impl Applet {
    pub fn new(app: &Value) -> Self {
        let mut a = Applet::default();
        a.update(app);
        a
    }

    pub fn update(&mut self, app: &Value) {
        let text = |k: &str| app.get(k).and_then(Value::as_str).unwrap_or("").to_string();
        if self.rev != text("rev") {
            self.held = false;
            self.moved = None;
        }
        self.id = text("id");
        self.rev = text("rev");
        self.app = app.clone();
    }

    /// The controls that are on the screen, by their numbers.
    pub fn shown(&mut self, numbers: &[usize]) {
        let mut found = Vec::new();
        let parts = self.app.get("parts").and_then(Value::as_array).cloned().unwrap_or_default();
        for part in &parts {
            let columns = part.get("columns").and_then(Value::as_array).cloned().unwrap_or_default();
            for p in std::iter::once(part).chain(columns.iter().filter_map(Value::as_array).flatten()) {
                let Some(n) = p.get("control").and_then(Value::as_u64).map(|n| n as usize) else { continue };
                if !numbers.contains(&n) {
                    continue;
                }
                let num = |k: &str, or: f64| p.get(k).and_then(Value::as_f64).unwrap_or(or);
                found.push((
                    n,
                    match p.get("type").and_then(Value::as_str) {
                        Some("slider") => Control::Slider {
                            min: num("min", 0.0),
                            max: num("max", 100.0),
                            step: num("step", 1.0),
                            value: num("value", 0.0),
                        },
                        _ => Control::Button,
                    },
                ));
            }
        }
        self.controls = found;
        self.at = self.at.min(self.controls.len().saturating_sub(1));
    }

    /// One slider and at most one button: nothing to choose between.
    fn plain(&self) -> bool {
        let sliders = self.controls.iter().filter(|(_, c)| *c != Control::Button).count();
        sliders == 1 && self.controls.len() <= 2
    }

    fn slider(&self) -> Option<usize> {
        self.controls.iter().position(|(_, c)| *c != Control::Button)
    }

    /// The control the focus is on, if it shows.
    pub fn focus(&self) -> Option<usize> {
        self.controls.get(self.at).filter(|_| self.pointed && !self.plain()).map(|(n, _)| *n)
    }

    /// How far along a slider is at `value` (0 to 1), and what it says there.
    pub fn reading(&self, number: usize, value: f64) -> Option<(f64, String)> {
        let (min, max, ..) = self.range(number)?;
        let parts = self.app.get("parts")?.as_array()?;
        let inside = parts.iter().filter_map(|p| p.get("columns")?.as_array()).flatten();
        let all = parts.iter().chain(inside.filter_map(Value::as_array).flatten());
        let part = all.into_iter().find(|p| p.get("control").and_then(Value::as_u64) == Some(number as u64))?;
        let unit = part.get("unit").and_then(Value::as_str).unwrap_or("");
        Some(((value - min) / (max - min), reading(value, min, max, unit)))
    }

    /// The slider that was moved here a moment ago, and where to.
    pub fn moving(&self, now: Instant) -> Option<(usize, f64)> {
        self.moved.filter(|(_, _, at)| now.duration_since(*at) < SETTLE).map(|(n, v, _)| (n, v))
    }

    pub fn settled(&mut self, now: Instant) -> bool {
        let over = self.moved.is_some() && self.moving(now).is_none();
        if over {
            self.moved = None;
        }
        over
    }

    fn range(&self, number: usize) -> Option<(f64, f64, f64, f64)> {
        self.controls.iter().find_map(|(n, c)| match c {
            Control::Slider { min, max, step, value } if *n == number => {
                Some((*min, *max, *step, self.moved.filter(|m| m.0 == number).map_or(*value, |m| m.1)))
            }
            _ => None,
        })
    }

    fn put(&mut self, number: usize, value: f64, now: Instant) -> Does {
        let Some((min, max, step, was)) = self.range(number) else { return Does::Nothing };
        let value = (min + ((value - min) / step).round() * step).clamp(min, max);
        self.moved = Some((number, value, now));
        if value == was {
            Does::Show
        } else {
            Does::Slide(number, value)
        }
    }

    /// A finger on a slider, this far along it (0 to 1).
    pub fn drag(&mut self, number: usize, along: f64, now: Instant) -> Does {
        self.pointed = false;
        self.held = false;
        match self.range(number) {
            Some((min, max, ..)) => self.put(number, min + along.clamp(0.0, 1.0) * (max - min), now),
            None => Does::Nothing,
        }
    }

    /// A finger on a button.
    pub fn touch(&mut self, number: usize) -> Does {
        self.pointed = false;
        self.held = false;
        if self.controls.contains(&(number, Control::Button)) {
            Does::Press(number)
        } else {
            Does::Nothing
        }
    }

    /// A click of a knob's worth: a twentieth of the way, in whole steps.
    fn nudge(&mut self, i: usize, by: i32, round: bool, now: Instant) -> Does {
        let n = self.controls[i].0;
        let Some((min, max, step, value)) = self.range(n) else { return Does::Nothing };
        let click = ((max - min) / 20.0 / step).round().max(1.0) * step;
        let to = if round && value >= max { min } else { value + f64::from(by) * click };
        self.put(n, to, now)
    }

    /// A click of a knob, or an arrow key.
    pub fn turn(&mut self, by: i32, now: Instant) -> Does {
        if self.plain() {
            return self.slider().map_or(Does::Nothing, |i| self.nudge(i, by, false, now));
        }
        if self.controls.is_empty() {
            return Does::Nothing;
        }
        if self.held {
            return self.nudge(self.at, by, false, now);
        }
        if self.pointed {
            self.at = (self.at as i32 + by).clamp(0, self.controls.len() as i32 - 1) as usize;
        }
        self.pointed = true;
        Does::Show
    }

    /// The press of a knob, or Enter.
    pub fn press(&mut self) -> Does {
        if self.plain() {
            let button = self.controls.iter().find(|(_, c)| *c == Control::Button);
            return button.map_or(Does::Nothing, |(n, _)| Does::Press(*n));
        }
        self.choose()
    }

    /// One button's press goes on to the next control, or moves the slider it has hold of.
    pub fn next(&mut self, now: Instant) -> Does {
        if self.controls.is_empty() {
            return Does::Close; // nothing to choose: the one button would have no way out
        }
        if self.held {
            return self.nudge(self.at, 1, true, now);
        }
        if self.pointed {
            self.at += 1;
            if self.at >= self.controls.len() {
                self.at = 0;
                self.pointed = false;
                return Does::Close; // past the last control is home
            }
        }
        self.pointed = true;
        Does::Show
    }

    /// Works the control in focus.
    pub fn choose(&mut self) -> Does {
        let Some((n, c)) = self.controls.get(self.at).copied() else { return Does::Nothing };
        if !self.pointed {
            self.pointed = true;
            return Does::Show;
        }
        match c {
            Control::Button => Does::Press(n),
            Control::Slider { .. } => {
                self.held = !self.held;
                Does::Show
            }
        }
    }

    pub fn back(&mut self) -> Does {
        if self.held {
            self.held = false;
            Does::Show
        } else {
            Does::Close
        }
    }
}

/// A slider's number as a person reads it: with its unit, or as how far along it is.
pub fn reading(value: f64, min: f64, max: f64, unit: &str) -> String {
    if unit.is_empty() {
        return format!("{:.0}%", (value - min) / (max - min).max(f64::MIN_POSITIVE) * 100.0);
    }
    let number = format!("{value:.2}");
    let number = number.trim_end_matches('0').trim_end_matches('.');
    if unit.starts_with(['%', '°']) {
        format!("{number}{unit}")
    } else {
        format!("{number} {unit}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn applet(parts: Value) -> Applet {
        let mut a = Applet::new(&json!({"id": "x", "rev": "1", "parts": parts}));
        a.shown(&[0, 1, 2, 3]);
        a
    }

    fn light() -> Applet {
        applet(json!([{"type": "stat", "value": "on"},
            {"type": "slider", "control": 0, "min": 0, "max": 255, "step": 5, "value": 100},
            {"type": "button", "control": 1, "label": "On or off"}]))
    }

    #[test]
    fn a_knob_works_a_light() {
        let (mut a, now) = (light(), Instant::now());
        assert_eq!(a.turn(1, now), Does::Slide(0, 115.0));
        assert_eq!(a.turn(1, now), Does::Slide(0, 130.0), "on from where it was put, not from what the lamp says");
        assert_eq!(a.press(), Does::Press(1));
        assert_eq!(a.focus(), None);
        (0..20).for_each(|_| {
            a.turn(1, now);
        });
        assert_eq!(a.moving(now), Some((0, 255.0)));
        assert_eq!(a.turn(1, now), Does::Show, "no more to say at the end");
        assert!(!a.settled(now) && a.settled(now + SETTLE) && a.moving(now + SETTLE).is_none());
        assert_eq!(a.turn(-1, now), Does::Slide(0, 85.0), "then from what the lamp says again");
        assert_eq!(a.back(), Does::Close);
    }

    #[test]
    fn with_more_controls_a_turn_moves_and_a_press_takes_hold() {
        let now = Instant::now();
        let mut a = applet(json!([{"type": "columns", "columns": [[{"type": "button", "control": 0}],
            [{"type": "button", "control": 1}]]},
            {"type": "slider", "control": 2, "min": 0, "max": 10, "step": 1, "value": 9}]));
        assert_eq!((a.focus(), a.press(), a.focus()), (None, Does::Show, Some(0)), "the first press only shows it");
        assert_eq!(a.press(), Does::Press(0));
        a.turn(1, now);
        a.turn(1, now);
        a.turn(1, now);
        assert_eq!((a.focus(), a.press(), a.held), (Some(2), Does::Show, true));
        assert_eq!(a.turn(1, now), Does::Slide(2, 10.0));
        assert_eq!(a.next(now), Does::Slide(2, 0.0), "one button goes round");
        assert_eq!((a.back(), a.held, a.back()), (Does::Show, false, Does::Close));
        assert_eq!(a.next(now), Does::Close, "past the last control is home");
    }

    #[test]
    fn a_finger_and_what_is_not_there() {
        let (mut a, now) = (light(), Instant::now());
        assert_eq!(a.drag(0, 0.5, now), Does::Slide(0, 130.0));
        assert_eq!(a.drag(0, 7.0, now), Does::Slide(0, 255.0));
        assert_eq!((a.drag(1, 0.5, now), a.touch(0), a.touch(9)), (Does::Nothing, Does::Nothing, Does::Nothing));
        assert_eq!(a.touch(1), Does::Press(1));
        a.shown(&[0]); // the button did not fit
        assert_eq!((a.touch(1), a.press()), (Does::Nothing, Does::Nothing));
        let mut none = applet(json!([{"type": "text", "text": "x"}]));
        assert_eq!((none.turn(1, now), none.press(), none.next(now)), (Does::Nothing, Does::Nothing, Does::Close));
    }

    #[test]
    fn numbers_as_a_person_reads_them() {
        assert_eq!(reading(128.0, 0.0, 255.0, ""), "50%");
        assert_eq!(reading(21.5, 5.0, 30.0, "°C"), "21.5°C");
        assert_eq!(reading(20.0, 0.0, 60.0, "min"), "20 min");
    }
}
