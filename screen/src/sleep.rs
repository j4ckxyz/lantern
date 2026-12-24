// SPDX-License-Identifier: GPL-3.0-only
//! The screen's sleep: dim, then off (backlight off, no frames drawn), and what wakes it.
//!
//! - After `dim_after_s` without use the backlight dims; after `off_after_s` it goes off and the
//!   screen stops drawing. In quiet hours it goes straight to off at `dim_after_s`.
//! - With `off_during_quiet` (proposed for settings.toml's `[sleep]`), the screen stays off through
//!   quiet hours: only a touch, a key or the button wakes it, and it goes off again soon after.
//! - Going off locks the screen when the lock screen is on (`lock_after_s` > 0).
//! - A touch, key or button press that wakes the screen does nothing else. It is swallowed whole,
//!   so it can never answer an approval it could not see.
//! - Hermes wakes it when it needs you: a prompt, or a new message (`attention`), but not in
//!   quiet hours, and nothing from Hermes wakes it while `off_during_quiet` keeps it off.
//! - While Hermes works, asks, or a voice message is recorded, it does not go to sleep.

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Screen {
    On,
    Dim,
    Off,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Settings {
    pub dim_after_s: f64,
    pub off_after_s: f64,
    pub lock_after_s: f64,
    /// Quiet hours as minutes after midnight, start and end; they may run past midnight.
    pub quiet: Option<(u32, u32)>,
    pub off_during_quiet: bool,
    /// The backlight's level when on, 0.05 to 1.
    pub brightness: f64,
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            dim_after_s: 120.0,
            off_after_s: 600.0,
            lock_after_s: 120.0,
            quiet: Some((23 * 60, 7 * 60)),
            off_during_quiet: false,
            brightness: 0.8,
        }
    }
}

/// "HH:MM" as minutes after midnight.
pub fn minutes(text: &str) -> Option<u32> {
    let (h, m) = text.trim().split_once(':')?;
    let (h, m): (u32, u32) = (h.parse().ok()?, m.parse().ok()?);
    (h < 24 && m < 60).then_some(h * 60 + m)
}

pub fn in_quiet(quiet: Option<(u32, u32)>, now_min: u32) -> bool {
    match quiet {
        Some((start, end)) if start == end => false,
        Some((start, end)) if start < end => now_min >= start && now_min < end,
        Some((start, end)) => now_min >= start || now_min < end,
        None => false,
    }
}

/// How long the screen stays lit after a wake while `off_during_quiet` keeps it off.
const SCHEDULED_WAKE_S: f64 = 30.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Wake {
    /// A prompt: Hermes is waiting for an answer.
    Prompt,
    /// A new message in a chat the screen is not showing, or in the open one.
    Attention,
}

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Outcome {
    /// The input was the waking one: it must do nothing else.
    pub swallow: bool,
    /// Show the lock screen.
    pub lock: bool,
}

#[derive(Debug)]
pub struct Sleep {
    pub screen: Screen,
    last: f64,
    /// Hermes switched the screen off (`lock` with `off`): it stays off, whatever arrives, until
    /// a person touches it or a prompt needs them.
    held: bool,
}

impl Sleep {
    pub fn new(now: f64) -> Self {
        Sleep { screen: Screen::On, last: now, held: false }
    }

    /// The backlight's level for the state the screen is in.
    pub fn level(&self, s: &Settings) -> f64 {
        let on = s.brightness.clamp(0.05, 1.0);
        match self.screen {
            Screen::On => on,
            Screen::Dim => (on * 0.3).max(0.05),
            Screen::Off => 0.0,
        }
    }

    /// Whether frames should be drawn at all.
    pub fn drawing(&self) -> bool {
        self.screen != Screen::Off
    }

    /// A touch, key or button press. Returns whether it was the waking one, to be swallowed.
    pub fn input(&mut self, now: f64) -> Outcome {
        self.last = now;
        let waking = self.screen != Screen::On;
        self.screen = Screen::On;
        self.held = false;
        Outcome { swallow: waking, lock: false }
    }

    /// Hermes asked for the screen off: off now, and kept off until a person or a prompt.
    pub fn hold_off(&mut self) {
        self.screen = Screen::Off;
        self.held = true;
    }

    /// Someone is using the screen while it is on (a touch that something on screen took).
    pub fn activity(&mut self, now: f64) {
        if self.screen == Screen::On {
            self.last = now;
        }
    }

    /// Something from Hermes that may wake the screen.
    pub fn hermes(&mut self, now: f64, now_min: u32, what: Wake, s: &Settings) {
        let quiet = in_quiet(s.quiet, now_min);
        if quiet && (s.off_during_quiet || what == Wake::Attention) {
            return; // a routine at night does not light the desk up
        }
        if self.held && what != Wake::Prompt {
            return; // switched off by Hermes: only a question or an approval for you shows
        }
        self.last = now;
        self.screen = Screen::On;
        self.held = false;
    }

    /// Moves to the state the time calls for. `busy` is a turn, a prompt or a recording.
    pub fn tick(&mut self, now: f64, now_min: u32, busy: bool, s: &Settings) -> Outcome {
        let quiet = in_quiet(s.quiet, now_min);
        if busy && self.screen == Screen::On && !(quiet && s.off_during_quiet) {
            self.last = now;
        }
        let idle = now - self.last;
        let target = if quiet && s.off_during_quiet {
            let after = if s.dim_after_s > 0.0 { s.dim_after_s.min(SCHEDULED_WAKE_S) } else { SCHEDULED_WAKE_S };
            if idle >= after {
                Screen::Off
            } else {
                Screen::On
            }
        } else if s.off_after_s > 0.0 && idle >= s.off_after_s {
            Screen::Off
        } else if s.dim_after_s > 0.0 && idle >= s.dim_after_s {
            if quiet {
                Screen::Off
            } else {
                Screen::Dim
            }
        } else {
            Screen::On
        };
        let mut out = Outcome::default();
        // Only sleep deepens by itself; waking takes an input or Hermes.
        let deeper = matches!(
            (self.screen, target),
            (Screen::On, Screen::Dim) | (Screen::On, Screen::Off) | (Screen::Dim, Screen::Off)
        );
        if deeper {
            self.screen = target;
            out.lock = target == Screen::Off && s.lock_after_s > 0.0;
        }
        if !busy && s.lock_after_s > 0.0 && idle >= s.lock_after_s {
            out.lock = true;
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NOON: u32 = 12 * 60;
    const NIGHT: u32 = 2 * 60;

    #[test]
    fn dims_then_goes_off_and_locks() {
        let s = Settings::default();
        let mut z = Sleep::new(0.0);
        assert_eq!(z.tick(100.0, NOON, false, &s), Outcome::default());
        assert_eq!(z.screen, Screen::On);
        let at_dim = z.tick(121.0, NOON, false, &s);
        assert_eq!(z.screen, Screen::Dim);
        assert!(at_dim.lock, "lock_after_s (120) has passed too");
        z.tick(601.0, NOON, false, &s);
        assert_eq!(z.screen, Screen::Off);
        assert!(!z.drawing());
        assert_eq!(z.level(&s), 0.0);
    }

    #[test]
    fn going_off_locks_even_when_the_lock_timer_is_longer() {
        let s = Settings { dim_after_s: 0.0, off_after_s: 60.0, lock_after_s: 900.0, ..Settings::default() };
        let mut z = Sleep::new(0.0);
        let out = z.tick(61.0, NOON, false, &s);
        assert_eq!(z.screen, Screen::Off);
        assert!(out.lock);
        // With the lock screen off, sleeping does not lock.
        let s = Settings { lock_after_s: 0.0, ..s };
        let mut z = Sleep::new(0.0);
        assert!(!z.tick(61.0, NOON, false, &s).lock);
    }

    #[test]
    fn the_waking_input_is_swallowed() {
        let s = Settings::default();
        let mut z = Sleep::new(0.0);
        assert!(!z.input(10.0).swallow, "an input on a lit screen acts");
        z.tick(700.0, NOON, false, &s);
        assert_eq!(z.screen, Screen::Off);
        assert!(z.input(701.0).swallow);
        assert_eq!(z.screen, Screen::On);
        assert!(!z.input(702.0).swallow);
        // A dimmed screen is woken by a touch too, and that touch does nothing else.
        z.tick(702.0 + 121.0, NOON, false, &s);
        assert_eq!(z.screen, Screen::Dim);
        assert!(z.input(830.0).swallow);
    }

    #[test]
    fn does_not_sleep_while_hermes_works_or_asks() {
        let s = Settings::default();
        let mut z = Sleep::new(0.0);
        for t in (0..2000).step_by(10) {
            z.tick(t as f64, NOON, true, &s);
        }
        assert_eq!(z.screen, Screen::On);
    }

    #[test]
    fn quiet_hours_go_straight_to_off_and_ignore_routines() {
        let s = Settings::default();
        let mut z = Sleep::new(0.0);
        z.tick(121.0, NIGHT, false, &s);
        assert_eq!(z.screen, Screen::Off);
        z.hermes(130.0, NIGHT, Wake::Attention, &s);
        assert_eq!(z.screen, Screen::Off, "a routine at night does not wake it");
        z.hermes(131.0, NIGHT, Wake::Prompt, &s);
        assert_eq!(z.screen, Screen::On, "a question for you does");
    }

    #[test]
    fn off_overnight_stays_off_whatever_hermes_does() {
        let s = Settings { off_during_quiet: true, ..Settings::default() };
        let mut z = Sleep::new(0.0);
        z.tick(31.0, NIGHT, true, &s);
        assert_eq!(z.screen, Screen::Off, "even mid-turn");
        z.hermes(40.0, NIGHT, Wake::Prompt, &s);
        assert_eq!(z.screen, Screen::Off);
        // A touch wakes it, and it goes off again soon after.
        assert!(z.input(50.0).swallow);
        assert_eq!(z.screen, Screen::On);
        z.tick(70.0, NIGHT, false, &s);
        assert_eq!(z.screen, Screen::On);
        z.tick(81.0, NIGHT, false, &s);
        assert_eq!(z.screen, Screen::Off);
        // By day it behaves as usual.
        z.input(100.0);
        z.tick(150.0, NOON, false, &s);
        assert_eq!(z.screen, Screen::On);
    }

    #[test]
    fn switched_off_by_hermes_only_a_person_or_a_question_lights_it() {
        let s = Settings::default();
        let mut z = Sleep::new(0.0);
        z.hold_off();
        assert!(!z.drawing());
        // Messages and work do not light it, however long they go on.
        z.hermes(5.0, NOON, Wake::Attention, &s);
        for t in (5..400).step_by(10) {
            z.tick(t as f64, NOON, true, &s);
        }
        assert_eq!(z.screen, Screen::Off);
        // A question for the person does, and so does a touch (which does nothing else).
        z.hermes(401.0, NOON, Wake::Prompt, &s);
        assert_eq!(z.screen, Screen::On);
        z.hold_off();
        assert!(z.input(402.0).swallow);
        assert_eq!(z.screen, Screen::On);
        z.hermes(403.0, NOON, Wake::Attention, &s);
        assert_eq!(z.screen, Screen::On, "after a touch, it is an ordinary screen again");
    }

    #[test]
    fn quiet_hours_may_run_past_midnight() {
        let q = Some((minutes("23:00").unwrap(), minutes("07:00").unwrap()));
        assert!(in_quiet(q, minutes("23:30").unwrap()));
        assert!(in_quiet(q, minutes("06:59").unwrap()));
        assert!(!in_quiet(q, minutes("07:00").unwrap()));
        assert!(!in_quiet(q, NOON));
        let day = Some((minutes("13:00").unwrap(), minutes("14:00").unwrap()));
        assert!(in_quiet(day, minutes("13:30").unwrap()));
        assert!(!in_quiet(day, minutes("14:30").unwrap()));
        assert_eq!(minutes("24:00"), None);
    }
}
