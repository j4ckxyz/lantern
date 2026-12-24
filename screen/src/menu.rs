// SPDX-License-Identifier: GPL-3.0-only
//! The menu's state: a few things to do, then every setting the service describes
//! (`settings.describe`, docs/local-api.md), by section, then putting them all back. A setting
//! opens a page of its own: its choices, its default, and, with a keyboard, a value of one's own.
//!
//! Pure: bind.rs shows it, and does what a choice asks (an operation, a chat, the lock screen).
//! Nothing here decides what a setting may be; the service checks every value it is sent.

use serde_json::Value;

/// Something to do, at the top of the menu.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Do {
    Back,
    Picture,
    Earlier,
    Chats,
    NewChat,
    Lock,
    /// The longer answer to the last question.
    Longer,
    /// Line the touch panel up with the picture.
    Calibrate,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Row {
    /// A section's name, over its settings.
    Head(String),
    Do(Do, String),
    /// A setting, as `settings.describe` gives it.
    Setting(Value),
    /// Every setting back to its default (with a page to confirm it).
    RestoreAll,
}

/// A choice on a page.
#[derive(Debug, Clone, PartialEq)]
pub enum Opt {
    Back,
    Choice(Value),
    Default,
    /// Type a value (with a keyboard).
    Type,
    Cancel,
    ConfirmAll,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Page {
    /// The setting's key; empty for restoring them all.
    pub key: String,
    pub title: String,
    pub about: String,
    pub note: String,
    /// Why the service refused the last change made here, in its words.
    pub warning: String,
    /// Each choice, its label, and a note beside it ("Now").
    pub options: Vec<(Opt, String, String)>,
    pub at: usize,
    pub editing: bool,
}

/// What a choice asks bind.rs to do.
#[derive(Debug, Clone, PartialEq)]
pub enum Outcome {
    Nothing,
    Do(Do),
    Set(String, Value),
    Reset(String),
    ResetAll,
    /// Typing begins, from this text.
    Type(String),
    Close,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Menu {
    pub rows: Vec<Row>,
    pub at: usize,
    pub page: Option<Page>,
    /// Settings have arrived from the service.
    pub described: bool,
    actions: Vec<(Do, String)>,
    settings: Vec<Value>,
    /// A keyboard, on the desk or on the screen, can type a value of one's own.
    keyboard: bool,
}

const RESTORE_ALL: &str = "Restore all defaults";

impl Menu {
    pub fn new(actions: Vec<(Do, String)>, keyboard: bool) -> Self {
        let mut m =
            Menu { rows: Vec::new(), at: 0, page: None, described: false, actions, settings: Vec::new(), keyboard };
        m.build();
        m
    }

    /// The things to do changed (a picture arrived, the chat moved on).
    pub fn set_actions(&mut self, actions: Vec<(Do, String)>) {
        if actions != self.actions {
            let keep = self.rows.get(self.at).cloned();
            self.actions = actions;
            self.build();
            self.refocus(keep);
        }
    }

    /// The service's `settings.describe`: the rows again, the focus on the row it was on, and an
    /// open page brought up to date.
    pub fn describe(&mut self, v: &Value) {
        let keep = self.rows.get(self.at).cloned();
        self.settings = v.get("settings").and_then(Value::as_array).cloned().unwrap_or_default();
        self.described = true;
        let sections: Vec<(String, String)> = v
            .get("sections")
            .and_then(Value::as_array)
            .map(|a| a.iter().map(|s| (text(s, "name"), heading(&text(s, "about")))).collect())
            .unwrap_or_default();
        self.build_with(&sections);
        self.refocus(keep);
        if let Some(page) = &self.page {
            if !page.key.is_empty() && !page.editing {
                let (key, at) = (page.key.clone(), page.at);
                if let Some(s) = self.setting(&key) {
                    let mut fresh = self.page_for(&s);
                    // The same choice stays in focus, unless the list of them changed.
                    if fresh.options.len() == self.page.as_ref().map_or(0, |p| p.options.len()) {
                        fresh.at = at;
                    }
                    fresh.warning = self.page.as_ref().map(|p| p.warning.clone()).unwrap_or_default();
                    self.page = Some(fresh);
                }
            }
        }
    }

    fn setting(&self, key: &str) -> Option<Value> {
        self.settings.iter().find(|s| text(s, "key") == key).cloned()
    }

    fn build(&mut self) {
        let sections: Vec<(String, String)> = Vec::new();
        self.build_with(&sections);
    }

    fn build_with(&mut self, sections: &[(String, String)]) {
        let mut rows: Vec<Row> = self.actions.iter().map(|(d, label)| Row::Do(*d, label.clone())).collect();
        let mut section = String::new();
        for s in &self.settings {
            let name = text(s, "section");
            if name != section {
                section = name.clone();
                let head = sections.iter().find(|(n, _)| *n == name).map(|(_, about)| about.clone());
                rows.push(Row::Head(head.filter(|h| !h.is_empty()).unwrap_or_else(|| capitalise(&name))));
            }
            rows.push(Row::Setting(s.clone()));
        }
        if !self.settings.is_empty() {
            rows.push(Row::RestoreAll);
        }
        self.rows = rows;
        self.at = self.at.min(self.rows.len().saturating_sub(1));
        while matches!(self.rows.get(self.at), Some(Row::Head(_))) && self.at + 1 < self.rows.len() {
            self.at += 1;
        }
    }

    /// Back on the row that was in focus, wherever it is now.
    fn refocus(&mut self, keep: Option<Row>) {
        let Some(keep) = keep else { return };
        let same = |r: &Row| match (r, &keep) {
            (Row::Setting(a), Row::Setting(b)) => text(a, "key") == text(b, "key"),
            (Row::Do(a, _), Row::Do(b, _)) => a == b,
            (a, b) => a == b,
        };
        if let Some(i) = self.rows.iter().position(same) {
            self.at = i;
        }
    }

    /// Moves the focus (keys): stops at the ends, and never on a section's name.
    /// Puts the focus on a setting's row, for the screenshot tour. False if it is not there.
    pub fn focus_setting(&mut self, key: &str) -> bool {
        let found = self
            .rows
            .iter()
            .position(|r| matches!(r, Row::Setting(s) if s.get("key").and_then(Value::as_str) == Some(key)));
        if let Some(at) = found {
            self.page = None;
            self.at = at;
        }
        found.is_some()
    }

    pub fn step(&mut self, delta: i32) {
        if let Some(page) = self.page.as_mut() {
            if !page.editing && !page.options.is_empty() {
                page.at = (page.at as i64 + delta as i64).clamp(0, page.options.len() as i64 - 1) as usize;
            }
            return;
        }
        let n = self.rows.len() as i64;
        if n == 0 {
            return;
        }
        let mut at = (self.at as i64 + delta as i64).clamp(0, n - 1);
        let dir = if delta < 0 { -1 } else { 1 };
        while matches!(self.rows.get(at as usize), Some(Row::Head(_))) {
            at += dir;
            if at < 0 || at >= n {
                at = self.at as i64; // nothing to stop on that way
                break;
            }
        }
        self.at = at as usize;
    }

    /// The button's tap: the next row, round to the first after the last.
    pub fn next(&mut self) {
        if let Some(page) = self.page.as_mut() {
            if !page.options.is_empty() && !page.editing {
                page.at = (page.at + 1) % page.options.len();
            }
            return;
        }
        if self.at + 1 >= self.rows.len() {
            self.at = 0;
        } else {
            self.step(1);
        }
    }

    /// Choose what is in focus.
    pub fn pick(&mut self) -> Outcome {
        match self.page.as_ref().map(|p| p.at) {
            Some(at) => self.pick_option(at),
            None => self.pick_row(self.at),
        }
    }

    /// Choose a row of the list (a touch, or the focus).
    pub fn pick_row(&mut self, i: usize) -> Outcome {
        let Some(row) = self.rows.get(i).cloned() else { return Outcome::Nothing };
        self.at = i;
        match row {
            Row::Head(_) => Outcome::Nothing,
            Row::Do(d, _) => Outcome::Do(d),
            Row::Setting(s) => {
                self.page = Some(self.page_for(&s));
                Outcome::Nothing
            }
            Row::RestoreAll => {
                self.page = Some(Page {
                    key: String::new(),
                    title: RESTORE_ALL.into(),
                    about: "Every setting a screen can change goes back to how the desk came, and \
                            Hermes's colours go too. The touch calibration stays."
                        .into(),
                    note: String::new(),
                    warning: String::new(),
                    options: vec![
                        (Opt::Cancel, "Keep them as they are".into(), String::new()),
                        (Opt::ConfirmAll, RESTORE_ALL.into(), String::new()),
                    ],
                    at: 0, // the safe one first, as approvals start on Deny
                    editing: false,
                });
                Outcome::Nothing
            }
        }
    }

    /// Choose a choice on the open page.
    pub fn pick_option(&mut self, i: usize) -> Outcome {
        let Some(page) = self.page.as_mut() else { return Outcome::Nothing };
        let Some((opt, _, _)) = page.options.get(i).cloned() else { return Outcome::Nothing };
        page.at = i;
        let key = page.key.clone();
        match opt {
            Opt::Back | Opt::Cancel => {
                self.page = None;
                Outcome::Nothing
            }
            Opt::Choice(v) => {
                self.page = None;
                Outcome::Set(key, v)
            }
            Opt::Default => {
                self.page = None;
                Outcome::Reset(key)
            }
            Opt::ConfirmAll => {
                self.page = None;
                Outcome::ResetAll
            }
            Opt::Type => {
                page.editing = true;
                let now = self.setting(&key).and_then(|s| s.get("value").and_then(Value::as_str).map(str::to_string));
                Outcome::Type(now.unwrap_or_default())
            }
        }
    }

    /// The service refused a change made here: that setting's page again, saying why, and the
    /// typing open again when it was typed. False if the menu has no such setting.
    pub fn refused(&mut self, key: &str, error: &str, typed: bool) -> bool {
        let Some(s) = self.setting(key) else { return false };
        if let Some(at) = self.rows.iter().position(|r| matches!(r, Row::Setting(x) if text(x, "key") == key)) {
            self.at = at;
        }
        let mut page = self.page_for(&s);
        page.warning = error.to_string();
        page.editing = typed && page.options.iter().any(|(o, _, _)| *o == Opt::Type);
        self.page = Some(page);
        true
    }

    /// The value typed (Enter in the text field).
    pub fn typed(&mut self, value: &str) -> Outcome {
        let Some(page) = self.page.take() else { return Outcome::Nothing };
        Outcome::Set(page.key, Value::String(value.trim().to_string()))
    }

    /// Back: from typing to the page, from a page to the list, from the list to the chat.
    pub fn back(&mut self) -> Outcome {
        match self.page.as_mut() {
            Some(p) if p.editing => {
                p.editing = false;
                Outcome::Nothing
            }
            Some(_) => {
                self.page = None;
                Outcome::Nothing
            }
            None => Outcome::Close,
        }
    }

    fn page_for(&self, s: &Value) -> Page {
        let key = text(s, "key");
        let screen = s.get("screen").and_then(Value::as_bool) == Some(true);
        let hermes = s.get("hermes").and_then(Value::as_bool) == Some(true);
        let value = s.get("value").cloned().unwrap_or(Value::Null);
        let default = s.get("default").cloned().unwrap_or(Value::Null);
        let mut about = text(s, "about");
        if !about.is_empty() && !about.ends_with('.') {
            about.push('.');
        }
        let note = if !screen {
            if key == "touch_calibration" {
                "Line up the stylus, in the menu, sets this.".to_string()
            } else {
                format!("Changed in settings.toml only: lantern config set {key}=…")
            }
        } else if hermes {
            "Hermes may change this too, when you ask it.".to_string()
        } else {
            "Only you can change this. Hermes cannot.".to_string()
        };
        let mut options = vec![(Opt::Back, "Back".to_string(), String::new())];
        let mut at = 0;
        if screen && text(s, "kind") != "fixed" {
            for c in s.get("choices").and_then(Value::as_array).into_iter().flatten() {
                let v = c.get("value").cloned().unwrap_or(Value::Null);
                let now = same(&v, &value);
                if now {
                    at = options.len();
                }
                options.push((Opt::Choice(v), text(c, "label"), if now { "Now".into() } else { String::new() }));
            }
            if !same(&value, &default) {
                options.push((Opt::Default, format!("Restore default: {}", text(s, "default_shown")), String::new()));
            }
            if s.get("free").and_then(Value::as_bool) == Some(true) && self.keyboard {
                options.push((Opt::Type, "Type another…".into(), String::new()));
            }
        } else {
            options.push((Opt::Back, format!("Now: {}", text(s, "shown")), String::new()));
        }
        Page { key, title: text(s, "label"), about, note, warning: String::new(), options, at, editing: false }
    }
}

/// Two values the same, with numbers compared as numbers (60 and 60.0).
fn same(a: &Value, b: &Value) -> bool {
    match (a.as_f64(), b.as_f64()) {
        (Some(x), Some(y)) => (x - y).abs() < 1e-9,
        _ => a == b,
    }
}

fn text(v: &Value, k: &str) -> String {
    v.get(k).and_then(Value::as_str).unwrap_or("").to_string()
}

/// A section's heading: the first part of what it is for ("The small display's panel. Read as
/// it starts…" is "The small display's panel").
fn heading(about: &str) -> String {
    let cut = [". ", ": "].iter().filter_map(|p| about.find(p)).min().unwrap_or(about.len());
    about[..cut].trim_end_matches('.').to_string()
}

fn capitalise(s: &str) -> String {
    let mut c = s.chars();
    c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default()
}

/// A setting's row as the list shows it: its name, its value, changed from the default, and
/// whether it is only shown here.
pub fn row_parts(s: &Value) -> (String, String, bool, bool) {
    let changed = !same(s.get("value").unwrap_or(&Value::Null), s.get("default").unwrap_or(&Value::Null));
    (text(s, "label"), text(s, "shown"), changed, s.get("screen").and_then(Value::as_bool) != Some(true))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn described() -> Value {
        json!({
            "sections": [{"name": "screen", "about": "How the desk looks"},
                         {"name": "sleep", "about": "Resting, switching off and quiet hours"},
                         {"name": "voice", "about": "Voice messages. The key is never here: lantern stt-key"}],
            "settings": [
                {"key": "text_size", "section": "screen", "label": "Text size", "about": "How big the text is",
                 "kind": "choice", "value": "large", "shown": "Large", "default": "comfortable",
                 "default_shown": "Comfortable", "free": false, "screen": true, "hermes": true,
                 "choices": [{"value": "compact", "label": "Compact"}, {"value": "comfortable", "label": "Comfortable"},
                             {"value": "large", "label": "Large"}]},
                {"key": "font", "section": "screen", "label": "Typeface", "about": "The typeface", "kind": "text",
                 "value": "", "shown": "Lantern's own", "default": "", "default_shown": "Lantern's own",
                 "free": true, "screen": true, "hermes": true,
                 "choices": [{"value": "", "label": "Lantern's own"}, {"value": "Atkinson Hyperlegible", "label": "Atkinson Hyperlegible"}]},
                {"key": "lock_after_s", "section": "sleep", "label": "Lock after", "about": "Seconds", "kind": "number",
                 "value": 120, "shown": "2 min", "default": 120, "default_shown": "2 min", "free": false,
                 "screen": true, "hermes": false,
                 "choices": [{"value": 0, "label": "Never"}, {"value": 120.0, "label": "2 min"}]},
                {"key": "stt_model", "section": "voice", "label": "Speech to text model", "about": "The model",
                 "kind": "fixed", "value": "m", "shown": "m", "default": "m", "default_shown": "m",
                 "free": false, "screen": false, "hermes": false, "choices": []}
            ]
        })
    }

    fn actions() -> Vec<(Do, String)> {
        vec![(Do::Back, "Back to the chat".into()), (Do::NewChat, "New chat".into())]
    }

    fn labels(m: &Menu) -> Vec<String> {
        m.rows
            .iter()
            .map(|r| match r {
                Row::Head(h) => format!("# {h}"),
                Row::Do(_, l) => l.clone(),
                Row::Setting(s) => text(s, "label"),
                Row::RestoreAll => "!".into(),
            })
            .collect()
    }

    #[test]
    fn every_setting_by_section_after_the_things_to_do() {
        let mut m = Menu::new(actions(), false);
        assert_eq!(labels(&m), ["Back to the chat", "New chat"]);
        m.describe(&described());
        assert_eq!(
            labels(&m),
            [
                "Back to the chat",
                "New chat",
                "# How the desk looks",
                "Text size",
                "Typeface",
                "# Resting, switching off and quiet hours",
                "Lock after",
                "# Voice messages",
                "Speech to text model",
                "!"
            ]
        );
        let Row::Setting(s) = &m.rows[3] else { panic!() };
        assert_eq!(row_parts(s), ("Text size".into(), "Large".into(), true, false));
        let Row::Setting(s) = &m.rows[6] else { panic!() };
        assert!(!row_parts(s).2, "120 and 120.0 are the same");
        let Row::Setting(s) = &m.rows[8] else { panic!() };
        assert!(row_parts(s).3, "only shown");
    }

    #[test]
    fn moving_skips_section_names_and_a_tap_goes_round() {
        let mut m = Menu::new(actions(), false);
        m.describe(&described());
        m.step(1);
        assert_eq!(m.at, 1);
        m.step(1);
        assert_eq!(m.at, 3, "over the heading");
        m.step(-1);
        assert_eq!(m.at, 1);
        m.step(100);
        assert_eq!(m.at, 9);
        m.next();
        assert_eq!(m.at, 0, "round to the top");
        m.step(-5);
        assert_eq!(m.at, 0);
    }

    #[test]
    fn a_setting_s_page_offers_its_choices_and_its_default() {
        let mut m = Menu::new(actions(), false);
        m.describe(&described());
        assert_eq!(m.pick_row(3), Outcome::Nothing);
        let page = m.page.clone().unwrap();
        assert_eq!(page.title, "Text size");
        assert_eq!(page.note, "Hermes may change this too, when you ask it.");
        let shown: Vec<(&str, &str)> = page.options.iter().map(|(_, l, n)| (l.as_str(), n.as_str())).collect();
        assert_eq!(
            shown,
            [
                ("Back", ""),
                ("Compact", ""),
                ("Comfortable", ""),
                ("Large", "Now"),
                ("Restore default: Comfortable", "")
            ]
        );
        assert_eq!(page.at, 3, "on the value it has");
        m.step(-1);
        assert_eq!(m.pick(), Outcome::Set("text_size".into(), json!("comfortable")));
        assert!(m.page.is_none());
        m.pick_row(3);
        assert_eq!(m.pick_option(4), Outcome::Reset("text_size".into()));
        // Back from a page is the list; back from the list closes.
        m.pick_row(3);
        assert_eq!(m.back(), Outcome::Nothing);
        assert!(m.page.is_none());
        assert_eq!(m.back(), Outcome::Close);
    }

    #[test]
    fn what_only_you_or_only_the_file_can_change_says_so() {
        let mut m = Menu::new(actions(), true);
        m.describe(&described());
        m.pick_row(6);
        let page = m.page.clone().unwrap();
        assert_eq!(page.note, "Only you can change this. Hermes cannot.");
        assert_eq!(page.options[page.at].2, "Now", "120.0 among the choices is the 120 it has");
        assert!(!page.options.iter().any(|(o, _, _)| *o == Opt::Default), "it has its default already");
        m.page = None;
        m.pick_row(8);
        let page = m.page.clone().unwrap();
        assert!(page.note.contains("settings.toml only"));
        assert!(page.options.iter().all(|(o, _, _)| *o == Opt::Back), "nothing to choose");
    }

    #[test]
    fn a_value_of_one_s_own_needs_a_keyboard() {
        let mut m = Menu::new(actions(), false);
        m.describe(&described());
        m.pick_row(4);
        assert!(!m.page.as_ref().unwrap().options.iter().any(|(o, _, _)| *o == Opt::Type));
        let mut m = Menu::new(actions(), true);
        m.describe(&described());
        m.pick_row(4);
        let n = m.page.as_ref().unwrap().options.len();
        assert_eq!(m.pick_option(n - 1), Outcome::Type(String::new()));
        assert!(m.page.as_ref().unwrap().editing);
        assert_eq!(m.back(), Outcome::Nothing, "Esc stops typing");
        assert!(!m.page.as_ref().unwrap().editing);
        m.pick_option(n - 1);
        assert_eq!(m.typed("  Inter "), Outcome::Set("font".into(), json!("Inter")));
    }

    #[test]
    fn restoring_everything_asks_first_and_starts_on_no() {
        let mut m = Menu::new(actions(), false);
        m.describe(&described());
        m.pick_row(9);
        let page = m.page.clone().unwrap();
        assert_eq!(page.at, 0);
        assert_eq!(page.options[0].0, Opt::Cancel);
        assert_eq!(m.pick(), Outcome::Nothing, "a hold straight away keeps everything");
        m.pick_row(9);
        m.next();
        assert_eq!(m.pick(), Outcome::ResetAll);
    }

    #[test]
    fn a_refused_value_comes_back_to_its_page_saying_why() {
        let mut m = Menu::new(actions(), true);
        m.describe(&described());
        assert!(m.focus_setting("font"));
        m.pick();
        let typing = m.page.as_ref().unwrap().options.iter().position(|(o, _, _)| *o == Opt::Type).unwrap();
        m.page.as_mut().unwrap().at = typing;
        m.pick();
        assert!(m.page.as_ref().unwrap().editing);
        assert_eq!(m.typed("Comic Sans"), Outcome::Set("font".into(), json!("Comic Sans")));
        assert!(m.page.is_none(), "the page closes while the service decides");
        assert!(m.refused("font", "There is no typeface called Comic Sans.", true));
        let page = m.page.as_ref().unwrap();
        assert_eq!((page.key.as_str(), page.editing), ("font", true));
        assert_eq!(page.warning, "There is no typeface called Comic Sans.");
        assert_eq!(
            m.rows[m.at],
            m.rows.iter().find(|r| matches!(r, Row::Setting(s) if text(s, "key") == "font")).unwrap().clone()
        );
        // A choice refused: the page, no typing. A setting the menu does not have: not here.
        assert!(m.refused("text_size", "No.", false));
        assert!(!m.page.as_ref().unwrap().editing);
        assert!(!m.refused("nothing_like_it", "No.", false));
    }

    #[test]
    fn new_values_keep_the_focus_where_it_was() {
        let mut m = Menu::new(actions(), false);
        m.describe(&described());
        m.at = 6;
        m.pick_row(3);
        let mut later = described();
        later["settings"][0]["value"] = json!("compact");
        later["settings"][0]["shown"] = json!("Compact");
        m.set_actions(vec![
            (Do::Back, "Back to the chat".into()),
            (Do::Picture, "See the picture".into()),
            (Do::NewChat, "New chat".into()),
        ]);
        m.describe(&later);
        assert_eq!(m.at, 4, "still on Text size, one row further down");
        let page = m.page.clone().unwrap();
        assert_eq!(page.options[1].2, "Now", "the page shows the new value");
    }
}
