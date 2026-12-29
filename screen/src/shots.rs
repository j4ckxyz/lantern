// SPDX-License-Identifier: GPL-3.0-only
//! A tour of the screen against a running service (the fake Hermes behind `lantern run --dev`),
//! written as PNGs, with the render times and memory that docs/native-ui.md quotes.
//!
//! It opens a new side chat first, so it never writes in a main chat (AGENTS.md, rule 6).

use crate::bind::App;
use crate::keys::Act as Key;
use crate::platform;
use serde_json::{json, Value};
use slint::{Timer, TimerMode};
use std::cell::RefCell;
use std::path::PathBuf;
use std::rc::Rc;
use std::time::{Duration, Instant};

type Wait = Box<dyn Fn(&App) -> bool>;
type Act = Box<dyn Fn(&Rc<RefCell<App>>, &mut Tour)>;

struct Step {
    what: &'static str,
    wait: Wait,
    /// How long to wait after the condition holds (animations, the next frame)
    settle: Duration,
    act: Act,
}

pub struct Tour {
    steps: Vec<Step>,
    at: usize,
    since: Instant,
    held: Option<Instant>,
    out: PathBuf,
    prefix: String,
    pub shots: Vec<String>,
    failed: Option<String>,
}

fn step(
    what: &'static str,
    wait: impl Fn(&App) -> bool + 'static,
    settle_ms: u64,
    act: impl Fn(&Rc<RefCell<App>>, &mut Tour) + 'static,
) -> Step {
    Step { what, wait: Box::new(wait), settle: Duration::from_millis(settle_ms), act: Box::new(act) }
}

fn send(text: &'static str) -> impl Fn(&Rc<RefCell<App>>, &mut Tour) {
    move |app, _| app.borrow_mut().fire("send", json!({ "text": text }))
}

fn shot(name: &'static str) -> impl Fn(&Rc<RefCell<App>>, &mut Tour) {
    move |_, tour| tour.capture(name)
}

/// The widget shots.sh made ready, and where the service looks for it.
fn widget_file() -> Option<(PathBuf, PathBuf)> {
    let home = PathBuf::from(std::env::var_os("SHOTS_HOME")?);
    Some((home.join("followers.json"), home.join("widgets").join("followers.json")))
}

fn place_widget_file(there: bool) {
    if let Some((from, to)) = widget_file() {
        let _ = to.parent().map(std::fs::create_dir_all);
        let _ = if there { std::fs::copy(from, to).map(|_| ()) } else { std::fs::remove_file(to) };
    }
}

fn idle(a: &App) -> bool {
    a.model.turn.is_none() && a.model.prompt.is_none() && a.settled()
}

impl Tour {
    fn capture(&mut self, name: &str) {
        let path = self.out.join(format!("{}-{name}.png", self.prefix));
        let path = path.to_string_lossy().to_string();
        match platform::with_frame(|f| f.write_png(&path)) {
            Some(Ok(())) => self.shots.push(path),
            Some(Err(e)) => self.failed = Some(format!("{name}: {e}")),
            None => self.failed = Some("no frame to capture (a desktop window?)".into()),
        }
    }

    fn steps() -> Vec<Step> {
        vec![
            step(
                "the service and Hermes",
                |a| a.model.connected && a.model.state == "ready" && !a.model.profiles.is_empty(),
                300,
                |app, _| {
                    app.borrow_mut().fire("chat.new", json!({}));
                },
            ),
            step(
                "a new side chat",
                |a| a.model.view.messages.is_empty() && !a.model.view.session_id.is_empty(),
                900,
                shot("empty"),
            ),
            step("", |_| true, 0, send("What is on today? Take it slow.")),
            step("Hermes at work", |a| a.model.turn.as_ref().is_some_and(|t| t.tools.len() >= 2), 500, shot("working")),
            step("the reply", idle, 500, shot("reply")),
            step("", |_| true, 0, send("Please approve the clean-up.")),
            step("an approval", |a| a.model.prompt.is_some(), 900, shot("approval")),
            // The one button: a tap moves to Allow once, then a hold fills it. Let go early: nothing.
            step("", |_| true, 0, |app, _| App::button_event(app, true)),
            step("", |_| true, 120, |app, _| App::button_event(app, false)),
            step(
                "",
                |_| true,
                300,
                |app, tour| {
                    App::button_event(app, true);
                    tour.held = Some(Instant::now());
                },
            ),
            step("a hold under way", |_| true, 620, shot("approval-hold")),
            step(
                "",
                |_| true,
                0,
                |app, tour| {
                    App::button_event(app, false);
                    tour.held = None;
                    // Asleep with the card open: the next press only wakes the screen, however long.
                    app.borrow_mut().sleep_now();
                },
            ),
            step("the screen off", |a| a.asleep(), 600, shot("asleep")),
            step("", |_| true, 0, |app, _| App::button_event(app, true)),
            step("a waking hold", |a| !a.asleep(), 1500, |app, _| App::button_event(app, false)),
            step(
                "the card still open",
                |_| true,
                900,
                |app, tour| {
                    if app.borrow().model.prompt.is_none() {
                        tour.failed = Some("the waking press answered the approval".into());
                    }
                    tour.capture("woken");
                },
            ),
            // Gestures for a pad where a press cancels: a hold moves to Allow once, and two presses
            // choose it, which only asks for the whole hold that allows.
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    let pad = json!({"button_press": "back", "button_double": "ok", "button_hold": "menu"});
                    app.borrow_mut().fire("settings.set", json!({ "changes": pad }));
                },
            ),
            step(
                "the gestures",
                |a| a.model.setting_str("button_hold", "talk") == "menu",
                0,
                |app, _| App::button_event(app, true),
            ),
            step("", |_| true, 600, |app, _| App::button_event(app, false)),
            step("", |_| true, 200, |app, _| App::button_event(app, true)),
            step("", |_| true, 80, |app, _| App::button_event(app, false)),
            step("", |_| true, 100, |app, _| App::button_event(app, true)),
            step("", |_| true, 80, |app, _| App::button_event(app, false)),
            step("Allow once asking for a hold", |a| a.button.confirming(), 250, shot("approval-confirm")),
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    let keys = json!(["button_press", "button_double", "button_hold"]);
                    app.borrow_mut().fire("settings.reset", json!({ "keys": keys }));
                },
            ),
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    let id = app.borrow().model.prompt.as_ref().map(|p| p.id.clone());
                    if let Some(id) = id {
                        app.borrow_mut().fire("answer", json!({"id": id, "choice": "deny"}));
                    }
                },
            ),
            step("the denial", idle, 300, send("Show me the media.")),
            step(
                "pictures",
                |a| idle(a) && a.model.view.messages.iter().any(|m| !m.media.is_empty()),
                700,
                shot("media"),
            ),
            // The picture seen whole, then the menu and one setting's page.
            step("", |_| true, 0, |app, _| app.borrow_mut().viewer_open(None)),
            step("a picture seen whole", |a| a.viewer_shown(), 500, shot("picture")),
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    let mut a = app.borrow_mut();
                    a.act(Key::ViewerClose);
                    a.act(Key::Menu);
                },
            ),
            step(
                "the menu",
                |a| a.menu_described(),
                300,
                |app, tour| {
                    if !app.borrow_mut().menu_at_setting("text_size") {
                        tour.failed = Some("the menu has no text size".into());
                    }
                },
            ),
            step("", |_| true, 400, shot("menu")),
            step("", |_| true, 0, |app, _| app.borrow_mut().act(Key::MenuPick)),
            step("a setting's page", |a| a.menu_page_open(), 400, shot("setting")),
            step("", |_| true, 0, |app, _| app.borrow_mut().act(Key::MenuClose)),
            step(
                "",
                |_| true,
                300,
                |app, _| app.borrow_mut().fire("send", json!({"text": "The long version, please.", "length": "full"})),
            ),
            step("a long reply", |a| idle(a) && a.model.view.messages.len() >= 8, 500, shot("long")),
            step("", |_| true, 0, send("Set up my home screen.")),
            step(
                "widgets",
                |a| idle(a) && !a.model.widgets.is_empty(),
                300,
                |app, _| app.borrow_mut().set_locked(true),
            ),
            step("the home screen", |_| true, 800, shot("lock")),
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    let mut a = app.borrow_mut();
                    a.set_locked(false);
                    a.fire("settings.set", json!({"changes": {"theme": "light"}}));
                },
            ),
            step("the light theme", |a| a.model.setting_str("theme", "dark") == "light", 900, shot("light")),
            // The home screen as pages, light then dark: a widget from a file, then Hermes's.
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    place_widget_file(true);
                    let mut a = app.borrow_mut();
                    a.fire("settings.set", json!({"changes": {"widget_pages": true}}));
                    a.set_locked(true);
                },
            ),
            step(
                "the widget file",
                |a| {
                    let there = |w: &Value| w["id"] == "file-followers";
                    a.model.setting_bool("widget_pages", false)
                        && (widget_file().is_none() || a.model.widgets.iter().any(there))
                },
                0,
                // Whichever page is up, back to the first.
                |app, _| (0..9).for_each(|_| app.borrow_mut().act(Key::PagePrevious)),
            ),
            step("", |_| true, 800, shot("page-light")),
            step("", |_| true, 0, |app, _| app.borrow_mut().act(Key::PageNext)),
            step("the next page", |_| true, 800, shot("page-next-light")),
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    let mut a = app.borrow_mut();
                    a.act(Key::PagePrevious);
                    a.fire("settings.set", json!({"changes": {"theme": "dark"}}));
                },
            ),
            step("pages, dark", |a| a.model.setting_str("theme", "light") == "dark", 900, shot("page")),
            step("", |_| true, 0, |app, _| (0..9).for_each(|_| app.borrow_mut().act(Key::PageNext))),
            // Past the widgets, the apps; and one of them, open.
            step("the apps", |_| true, 800, shot("apps")),
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    if widget_file().is_some() {
                        app.borrow_mut().open_app("bedroom");
                    }
                },
            ),
            step("a mini app", |a| widget_file().is_none() || a.applet_open(), 800, shot("app")),
            step("", |_| true, 0, |app, _| app.borrow_mut().set_locked(true)),
            step(
                "",
                |_| true,
                0,
                |app, _| {
                    place_widget_file(false);
                    let mut a = app.borrow_mut();
                    a.fire("settings.reset", json!({"keys": ["widget_pages"]}));
                    a.set_locked(false);
                },
            ),
            step(
                "no pages",
                |a| {
                    !a.model.setting_bool("widget_pages", false)
                        && !a.model.widgets.iter().any(|w| w["id"] == "file-followers")
                },
                300,
                |_, _| {},
            ),
        ]
    }

    /// Runs the tour on the event loop; quits it when done. Returns false on a failure.
    pub fn start(app: Rc<RefCell<App>>, out: PathBuf, prefix: String) -> Rc<RefCell<Tour>> {
        let tour = Rc::new(RefCell::new(Tour {
            steps: Tour::steps(),
            at: 0,
            since: Instant::now(),
            held: None,
            out,
            prefix,
            shots: Vec::new(),
            failed: None,
        }));
        let timer = Timer::default();
        let t = tour.clone();
        let mut ready_at: Option<Instant> = None;
        timer.start(TimerMode::Repeated, Duration::from_millis(40), move || {
            let mut tour = t.borrow_mut();
            if tour.at >= tour.steps.len() || tour.failed.is_some() {
                let _ = slint::quit_event_loop();
                return;
            }
            let step = &tour.steps[tour.at];
            let met = (step.wait)(&app.borrow());
            if !met {
                ready_at = None;
                if tour.since.elapsed() > Duration::from_secs(30) {
                    tour.failed = Some(format!("waited 30 s for {}", step.what));
                }
                return;
            }
            let at = *ready_at.get_or_insert_with(Instant::now);
            if at.elapsed() < step.settle {
                return;
            }
            ready_at = None;
            let at = tour.at;
            let act = std::mem::replace(&mut tour.steps[at].act, Box::new(|_, _| {}));
            act(&app, &mut tour);
            tour.at += 1;
            tour.since = Instant::now();
        });
        std::mem::forget(timer);
        tour
    }

    pub fn failed(&self) -> Option<String> {
        self.failed.clone()
    }
}

/// The process's memory: resident now and at most, in kB (Linux).
pub fn memory_kb() -> (u64, u64) {
    let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
    let field = |name: &str| -> u64 {
        status
            .lines()
            .find(|l| l.starts_with(name))
            .and_then(|l| l.split_whitespace().nth(1))
            .and_then(|v| v.parse().ok())
            .unwrap_or(0)
    };
    (field("VmRSS:"), field("VmHWM:"))
}

/// The numbers for docs/native-ui.md: render times from the platform, memory from Linux.
pub fn report(app: &App) -> Value {
    let (rss, hwm) = memory_kb();
    let stats = platform::with_frame(|f| (f.width, f.height, f.stats)).map(|(w, h, s)| {
        json!({
            "size": format!("{w}x{h}"),
            "frames": s.frames,
            "first_frame_ms": s.first_render_s * 1000.0,
            "mean_frame_ms": if s.frames > 0 { s.render_s * 1000.0 / s.frames as f64 } else { 0.0 },
            "max_frame_ms": s.max_render_s * 1000.0,
            "small_frames": s.small_frames,
            "mean_small_frame_ms": if s.small_frames > 0 { s.small_render_s * 1000.0 / s.small_frames as f64 } else { 0.0 },
            "mean_dirty_share": if s.frames > 0 { s.dirty_px as f64 / s.frames as f64 / (w * h) as f64 } else { 0.0 },
            "mean_copy_ms": if s.frames > 0 { s.present_s * 1000.0 / s.frames as f64 } else { 0.0 },
            "max_copy_ms": s.max_present_s * 1000.0,
        })
    });
    json!({
        "render": stats,
        "rss_kb": rss,
        "peak_rss_kb": hwm,
        "picture_cache_bytes": app.cache_bytes(),
    })
}
