// SPDX-License-Identifier: GPL-3.0-only
//! The home screen's pages: what is playing, if anything is, then the widgets, then the apps, a page
//! of icons at a time. A swipe turns whole pages; a knob, the arrow keys or the one button go on
//! through the widgets and then from app to app.
//!
//! Pure: bind.rs draws it and opens what is chosen.

/// Apps a page: large ones while there are few.
pub fn per_page(apps: usize) -> usize {
    if apps <= 4 {
        4
    } else {
        9
    }
}

/// Which app is at a place on a page `side` square, whose first app is `from`.
pub fn app_at(x: f32, y: f32, side: f32, from: usize, apps: usize) -> Option<usize> {
    let across = if per_page(apps) == 4 { 2 } else { 3 };
    if !(0.0..side).contains(&x) || !(0.0..side).contains(&y) {
        return None;
    }
    let place = |v: f32| ((v / side * across as f32) as usize).min(across - 1);
    Some(from + place(y) * across + place(x)).filter(|i| *i < apps)
}

/// Where the home screen is. It keeps to a widget, not a number, as widgets come and go.
#[derive(Debug, Default)]
pub struct Home {
    music: bool,
    on_music: bool,
    widgets: Vec<String>,
    widget: usize,
    apps: usize,
    /// On a page of apps: the app the focus is on, there or not.
    app: Option<usize>,
    /// The focus shows: something without a finger brought it here.
    pub pointed: bool,
}

impl Home {
    pub fn update(&mut self, music: bool, widgets: Vec<String>, apps: usize) {
        if music != self.music {
            self.on_music = music; // music starting shows itself; as it stops, the widget is back
        }
        self.music = music;
        let same = self.widgets.get(self.widget).and_then(|id| widgets.iter().position(|w| w == id));
        self.widget = same.unwrap_or(self.widget.min(widgets.len().saturating_sub(1)));
        self.widgets = widgets;
        self.apps = apps;
        self.app = self.app.map(|a| a.min(apps.saturating_sub(1))).filter(|_| apps > 0);
        if self.app.is_none() && self.before() == 0 && apps > 0 {
            self.app = Some(0); // nothing but apps
        }
    }

    /// Pages before the apps.
    fn before(&self) -> usize {
        usize::from(self.music) + self.widgets.len()
    }

    /// The page that is up, from 0.
    pub fn at(&self) -> usize {
        match self.app {
            Some(a) => self.before() + a / per_page(self.apps),
            None if self.on_music => 0,
            None => self.widget + usize::from(self.music),
        }
    }

    pub fn pages(&self) -> usize {
        self.before() + self.apps.div_ceil(per_page(self.apps))
    }

    fn go(&mut self, page: usize) {
        let first = usize::from(self.music);
        self.app = page.checked_sub(self.before()).map(|p| p * per_page(self.apps));
        if self.app.is_none() {
            self.on_music = self.music && page == 0;
            if !self.on_music {
                self.widget = page - first;
            }
        }
    }

    /// One page on or back, by a finger, stopping at the ends. False if there was nothing that way.
    pub fn turn(&mut self, by: i32) -> bool {
        let (was, last) = (self.at(), self.pages().saturating_sub(1));
        let to = (was as i32 + by).clamp(0, last as i32) as usize;
        self.pointed = false;
        if to != was {
            self.go(to);
        }
        to != was
    }

    /// One step on or back, without a finger: a page, or among the apps the next one.
    pub fn step(&mut self, by: i32) -> bool {
        let Some(a) = self.app else {
            let moved = self.turn(by);
            self.pointed = true;
            return moved;
        };
        if !self.pointed {
            self.pointed = true; // the first shows where the focus is
            return true;
        }
        match a as i32 + by {
            n if n < 0 && self.before() > 0 => self.go(self.before() - 1),
            n if n < 0 || n >= self.apps as i32 => return false,
            n => self.app = Some(n as usize),
        }
        true
    }

    /// One button only ever goes on, so after the last app comes the first page.
    pub fn next(&mut self) {
        if !self.step(1) {
            self.go(0);
        }
    }

    /// The app that is chosen, if a page of them is up.
    pub fn app(&self) -> Option<usize> {
        self.app
    }

    pub fn choose(&mut self, app: usize) {
        self.app = Some(app.min(self.apps.saturating_sub(1)));
    }

    /// The first app on the page that is up, if it is one of apps.
    pub fn first_app(&self) -> Option<usize> {
        self.app.map(|a| a - a % per_page(self.apps))
    }

    /// The widget that is up.
    pub fn widget(&self) -> Option<&str> {
        match self.app {
            None if !self.on_music => self.widgets.get(self.widget).map(String::as_str),
            _ => None,
        }
    }

    /// Back to the widgets, to the one that was up last.
    pub fn show_widgets(&mut self) {
        if self.before() > 0 {
            self.app = None;
        }
    }

    pub fn show_apps(&mut self, pointed: bool) {
        if self.apps > 0 {
            self.app = Some(0);
            self.pointed = pointed;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn home(music: bool, widgets: &[&str], apps: usize) -> Home {
        let mut h = Home::default();
        h.update(music, widgets.iter().map(|w| w.to_string()).collect(), apps);
        h
    }

    #[test]
    fn a_finger_goes_through_the_widgets_and_on_to_the_apps() {
        let mut h = home(false, &["a", "b"], 6);
        assert_eq!((h.at(), h.pages(), h.widget()), (0, 3, Some("a")));
        assert!(!h.turn(-1), "it stops at the first");
        assert!(h.turn(1) && h.widget() == Some("b"));
        assert!(h.turn(1) && h.widget().is_none());
        assert_eq!((h.at(), h.app(), h.pointed), (2, Some(0), false));
        assert!(!h.turn(1), "and at the last");
        assert!(h.turn(-1) && h.widget() == Some("b"));
        // Too many for a page: two of them.
        let mut h = home(false, &["a"], 10);
        assert_eq!(h.pages(), 3);
        h.turn(1);
        h.turn(1);
        assert_eq!((h.at(), h.first_app()), (2, Some(9)));
    }

    #[test]
    fn a_knob_goes_on_from_app_to_app() {
        let mut h = home(false, &["a"], 3);
        assert!(h.step(1) && h.app() == Some(0) && h.pointed);
        assert!(h.step(1) && h.step(1) && h.app() == Some(2) && h.at() == 1);
        assert!(!h.step(1) && h.app() == Some(2));
        h.next();
        assert_eq!((h.widget(), h.at()), (Some("a"), 0), "the one button goes round");
        h.step(1);
        assert!(h.step(-1) && h.widget() == Some("a"));
        // A finger brought the apps: the first click only shows where the focus is.
        h.turn(1);
        assert!(!h.pointed && h.step(1) && h.app() == Some(0) && h.pointed);
        // From one page of apps to the next.
        let mut h = home(false, &[], 12);
        h.pointed = true;
        (0..9).for_each(|_| assert!(h.step(1)));
        assert_eq!((h.app(), h.at()), (Some(9), 1));
        assert!(h.step(-1) && h.at() == 0);
    }

    #[test]
    fn pages_keep_to_their_widget_as_others_come_and_go() {
        let names = |n: &[&str]| n.iter().map(|w| w.to_string()).collect::<Vec<_>>();
        let mut h = home(false, &["a", "b", "c"], 2);
        h.turn(1);
        h.update(false, names(&["new", "a", "b", "c"]), 2);
        assert_eq!((h.widget(), h.at()), (Some("b"), 2));
        h.update(true, names(&["new", "a", "b", "c"]), 2);
        assert_eq!((h.widget(), h.at()), (None, 0), "music shows itself");
        h.update(false, names(&["new", "a", "b", "c"]), 2);
        assert_eq!(h.widget(), Some("b"));
        h.update(false, names(&["new"]), 2);
        assert_eq!(h.widget(), Some("new"));
        // On the apps, nothing that changes elsewhere moves the page from under a finger.
        h.show_apps(false);
        h.update(true, names(&["new", "x"]), 2);
        assert_eq!((h.app(), h.at()), (Some(0), 3));
        h.update(false, names(&[]), 1);
        assert_eq!((h.app(), h.at(), h.pages()), (Some(0), 0, 1), "nothing but apps");
        h.show_widgets();
        assert_eq!(h.app(), Some(0), "with no widgets the apps are home");
    }

    #[test]
    fn a_touch_finds_the_app_under_it() {
        assert_eq!(app_at(10.0, 10.0, 224.0, 0, 3), Some(0));
        assert_eq!(app_at(200.0, 10.0, 224.0, 0, 3), Some(1));
        assert_eq!(app_at(10.0, 200.0, 224.0, 0, 3), Some(2));
        assert_eq!(app_at(200.0, 200.0, 224.0, 0, 3), None, "an empty place");
        assert_eq!(app_at(200.0, 200.0, 224.0, 0, 9), Some(8));
        assert_eq!(app_at(10.0, 10.0, 224.0, 9, 11), Some(9));
        assert_eq!(app_at(-1.0, 10.0, 224.0, 0, 9), None);
        assert_eq!(app_at(10.0, 224.0, 224.0, 0, 9), None);
    }
}
