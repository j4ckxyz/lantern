//! The model into Slint, and the screen's actions back out as operations.
//!
//! Everything here runs on the UI thread. The link and picture threads hand their results over
//! with `slint::invoke_from_event_loop`.

use crate::button::{self, Button, Context};
use crate::light::{self, Lights, Mix, Rgb, Shape};
use crate::link::{self, Endpoint, Ops};
use crate::markdown::{self, Block};
use crate::media::{self, Cache, Picture};
use crate::model::{Changed, Model, Mood, Pacer};
use crate::sleep::{self, Screen, Sleep, Wake};
use crate::{
    backlight::Backlight, AppWindow, BlockData, ChoiceData, MessageData, Metrics, Motion, Palette, PromptData,
    ToolData, WidgetData, WidgetLine, WidgetRow,
};
use serde_json::{json, Value};
use slint::{
    Color, ComponentHandle, Image, Model as _, ModelRc, SharedPixelBuffer, StyledText, Timer, TimerMode, VecModel,
};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::sync::mpsc::Sender;
use std::time::{Duration, Instant};

/// What the screen is, as the platform or window says.
#[derive(Debug, Clone, Copy)]
pub struct Display {
    pub width: f32,
    pub height: f32,
    pub scale: f32,
    pub depth16: bool,
    /// Frames a second the panel affords: 30 or less means SPI, and light motion.
    pub fps: u32,
}

impl Display {
    pub fn layout(&self) -> &'static str {
        if self.width.max(self.height) <= 480.0 {
            "mini"
        } else if self.width >= self.height {
            "wide"
        } else {
            "tall"
        }
    }

    pub fn light_motion(&self) -> bool {
        self.fps <= 30
    }

    pub fn panel(&self) -> f32 {
        (self.width * 0.31).clamp(180.0, 300.0)
    }
}

/// A fixed time for screenshots, or the real one.
#[derive(Debug, Clone)]
pub enum Clock {
    Real,
    Fixed(String, String, String),
}

impl Clock {
    fn now(&self) -> (String, String, String) {
        match self {
            Clock::Fixed(t, d, dt) => (t.clone(), d.clone(), dt.clone()),
            Clock::Real => {
                let now = chrono::Local::now();
                (now.format("%H:%M").to_string(), now.format("%A").to_string(), now.format("%-d %B").to_string())
            }
        }
    }
}

struct Row {
    id: String,
    blocks: Rc<VecModel<BlockData>>,
    data: MessageData,
}

pub struct App {
    pub model: Model,
    ui: slint::Weak<AppWindow>,
    display: Display,
    ops: Ops,
    pictures: Sender<PictureRequest>,
    pending: HashSet<(String, u32)>,
    cache: Cache<(Image, u32, u32)>,
    parsed: HashMap<String, (String, Vec<Block>)>,
    rows: Vec<Row>,
    messages: Rc<VecModel<MessageData>>,
    pacer: Pacer,
    pacing_turn: Option<String>,
    mix: Mix,
    turn_started: Instant,
    effects: Timer,
    effects_last: Instant,
    clock: Clock,
    pub button: Button,
    button_down: bool,
    started: Instant,
    sleep: Sleep,
    backlight: Option<Backlight>,
    pub locked: bool,
    prompt_key: Option<String>,
    prompt_hold: f64,
    /// When the prompt on screen starts listening
    armed_at: Instant,
    me: std::rc::Weak<RefCell<App>>,
    avatar: Option<Image>,
    avatar_for: String,
    lights_key: String,
}

pub struct PictureRequest {
    pub url: String,
    pub width: u32,
    pub height: u32,
    pub cover: bool,
}

fn rgb(c: Color) -> Rgb {
    Rgb(c.red() as f32, c.green() as f32, c.blue() as f32)
}

fn hex(text: &Option<String>) -> Option<Color> {
    let c = Rgb::hex(text.as_deref()?)?;
    Some(Color::from_rgb_u8(c.0 as u8, c.1 as u8, c.2 as u8))
}

fn image_of(p: &Picture) -> Image {
    let mut buf = SharedPixelBuffer::<slint::Rgba8Pixel>::new(p.width, p.height);
    buf.make_mut_bytes().copy_from_slice(&p.rgba);
    Image::from_rgba8(buf)
}

fn image_rgb(pixels: &[u8], w: u32, h: u32) -> Image {
    let mut buf = SharedPixelBuffer::<slint::Rgb8Pixel>::new(w, h);
    buf.make_mut_bytes().copy_from_slice(pixels);
    Image::from_rgb8(buf)
}

fn styled(md: &str) -> StyledText {
    StyledText::from_markdown(md).unwrap_or_else(|_| StyledText::from_plain_text(md))
}

fn size_text(bytes: Option<u64>) -> String {
    match bytes {
        Some(n) if n >= 1 << 20 => format!("{:.1} MB", n as f64 / (1u64 << 20) as f64),
        Some(n) if n >= 1 << 10 => format!("{} KB", n >> 10),
        Some(n) => format!("{n} bytes"),
        None => String::new(),
    }
}

fn time_of(ts: f64) -> String {
    use chrono::TimeZone;
    match chrono::Local.timestamp_opt(ts as i64, 0) {
        chrono::LocalResult::Single(t) => t.format("%H:%M").to_string(),
        _ => String::new(),
    }
}

fn key_of(id: &str) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    id.hash(&mut h);
    h.finish()
}

impl App {
    pub fn new(
        ui: &AppWindow,
        display: Display,
        ops: Sender<Value>,
        pictures: Sender<PictureRequest>,
        clock: Clock,
        backlight: Option<Backlight>,
    ) -> Rc<RefCell<App>> {
        let messages = Rc::new(VecModel::<MessageData>::default());
        ui.set_messages(ModelRc::from(messages.clone()));
        let budget = if display.width * display.height * display.scale * display.scale <= 320.0 * 480.0 {
            8 << 20
        } else {
            48 << 20
        };
        let app = Rc::new(RefCell::new(App {
            model: Model::default(),
            ui: ui.as_weak(),
            display,
            ops: Ops::new(ops),
            pictures,
            pending: HashSet::new(),
            cache: Cache::new(budget),
            parsed: HashMap::new(),
            rows: Vec::new(),
            messages,
            pacer: Pacer::default(),
            pacing_turn: None,
            mix: Mix { away: 1.0, breath: 1.0, ..Default::default() },
            turn_started: Instant::now(),
            effects: Timer::default(),
            effects_last: Instant::now(),
            clock,
            button: Button::default(),
            button_down: false,
            started: Instant::now(),
            sleep: Sleep::new(0.0),
            backlight,
            locked: false,
            prompt_key: None,
            prompt_hold: 0.0,
            armed_at: Instant::now(),
            me: std::rc::Weak::new(),
            avatar: None,
            avatar_for: String::new(),
            lights_key: String::new(),
        }));
        app.borrow_mut().me = Rc::downgrade(&app);
        App::wire(&app, ui);
        {
            let mut a = app.borrow_mut();
            a.apply_layout();
            a.apply_theme();
            a.refresh_header();
            a.refresh_clock();
            a.draw_lights(true);
        }
        // The clock, sleep and lock: once a second.
        let weak = Rc::downgrade(&app);
        let ticker = Timer::default();
        ticker.start(TimerMode::Repeated, Duration::from_secs(1), move || {
            if let Some(app) = weak.upgrade() {
                app.borrow_mut().second();
            }
        });
        std::mem::forget(ticker);
        app
    }

    fn wire(app: &Rc<RefCell<App>>, ui: &AppWindow) {
        let a = Rc::downgrade(app);
        ui.on_send(move |text| {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().send(text.as_str());
            }
        });
        let a = Rc::downgrade(app);
        ui.on_stop(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().ops.fire("stop", json!({}));
            }
        });
        let a = Rc::downgrade(app);
        ui.on_retry(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().ops.fire("retry", json!({}));
            }
        });
        let a = Rc::downgrade(app);
        ui.on_answer(move |choice| {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().answer(choice.as_str());
            }
        });
        let a = Rc::downgrade(app);
        ui.on_answer_focused(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                let id =
                    app.model.prompt.as_ref().and_then(|p| p.answers().get(app.button.focus()).map(|c| c.id.clone()));
                if let Some(id) = id {
                    app.answer(&id);
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_move_focus(move |delta| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                if let Some(ctx) = app.context().filter(|c| matches!(c, Context::Prompt { .. })) {
                    let Context::Prompt { answers, .. } = ctx else { return };
                    if answers > 0 {
                        let next = (app.button.focus() as i32 + delta).rem_euclid(answers as i32) as usize;
                        app.button.set_focus(ctx, next);
                        app.refresh_prompt();
                    }
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_unlock(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                if app.input().swallow {
                    return;
                }
                app.set_locked(false);
            }
        });
        let a = Rc::downgrade(app);
        ui.on_touched(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().activity();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_wake(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().input();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_button(move |down| {
            if let Some(app) = a.upgrade() {
                App::button_event(&app, down);
            }
        });
        let a = Rc::downgrade(app);
        ui.on_link(move |url| {
            if a.upgrade().is_some() {
                // No browser on the desk: a link is for a phone, as a QR code (not built yet).
                link::log::debug(&format!("link: {url}"));
            }
        });
        let a = Rc::downgrade(app);
        ui.on_resized(move |w, h| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                if (app.display.width - w).abs() > 0.5 || (app.display.height - h).abs() > 0.5 {
                    app.display.width = w;
                    app.display.height = h;
                    app.apply_layout();
                    app.lights_key.clear();
                    app.draw_lights(true);
                    app.refresh_messages();
                }
            }
        });
    }

    // -- events ----------------------------------------------------------------------------

    pub fn event(app: &Rc<RefCell<App>>, incoming: link::Incoming) {
        let mut a = app.borrow_mut();
        let changed = match incoming {
            link::Incoming::Event(v) => {
                if v.get("type").and_then(Value::as_str) == Some("result") {
                    if v.get("ok") == Some(&Value::Bool(false)) {
                        link::log::info(&format!("refused: {}", v.get("error").and_then(Value::as_str).unwrap_or("")));
                    }
                    return;
                }
                let kind = v.get("type").and_then(Value::as_str).unwrap_or("").to_string();
                let c = a.model.apply(&v);
                if kind == "hello" {
                    let view = if a.locked { "lock" } else { "chat" };
                    a.ops.fire("screen", json!({ "view": view }));
                }
                if c.attention {
                    let (now, minute) = (a.now(), a.minute());
                    let what = if kind == "prompt" { Wake::Prompt } else { Wake::Attention };
                    let s = a.sleep_settings();
                    a.sleep.hermes(now, minute, what, &s);
                    a.apply_sleep();
                    if kind == "prompt" {
                        a.set_locked(false);
                    }
                }
                c
            }
            link::Incoming::Closed => a.model.disconnected(),
        };
        a.changed(changed);
        drop(a);
        App::ensure_effects(app);
    }

    fn changed(&mut self, c: Changed) {
        if c.settings || c.theme {
            self.apply_layout();
            self.apply_theme();
            self.lights_key.clear();
            self.draw_lights(true);
        }
        if c.turn || c.messages {
            self.update_pacer();
        }
        if c.messages || c.turn || c.settings {
            self.refresh_messages();
        }
        if c.prompt {
            self.refresh_prompt();
        }
        if c.header || c.link || c.prompt || c.turn {
            self.refresh_header();
        }
        if c.widgets {
            self.refresh_widgets();
        }
    }

    fn ui(&self) -> AppWindow {
        self.ui.upgrade().expect("the window lives as long as the app")
    }

    fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    fn minute(&self) -> u32 {
        use chrono::Timelike;
        let now = chrono::Local::now();
        now.hour() * 60 + now.minute()
    }

    // -- layout and theme -------------------------------------------------------------------

    fn apply_layout(&mut self) {
        let ui = self.ui();
        let m = ui.global::<Metrics>();
        let layout = self.display.layout();
        m.set_layout(layout.into());
        let size = self.model.setting_str("text_size", "comfortable");
        let mini = layout == "mini";
        // ui/src/styles/mini.css and tokens.css: body, line, code, meta, small, name
        let t: [f32; 6] = match (mini, size.as_str()) {
            (true, "compact") => [14.0, 20.0, 11.0, 11.0, 12.0, 13.0],
            (true, "large") => [18.0, 25.0, 13.0, 13.0, 14.0, 15.0],
            (true, _) => [16.0, 22.0, 12.0, 12.0, 13.0, 14.0],
            (false, "compact") => [16.0, 24.0, 13.0, 12.0, 14.0, 16.0],
            (false, "large") => [21.0, 31.0, 16.0, 14.0, 17.0, 18.0],
            (false, _) => [18.0, 27.0, 14.0, 13.0, 15.0, 17.0],
        };
        m.set_fs_body(t[0]);
        m.set_lh_body(t[1]);
        m.set_fs_code(t[2]);
        m.set_fs_meta(t[3]);
        m.set_fs_small(t[4]);
        m.set_fs_name(t[5]);
        m.set_gutter(if mini { 12.0 } else { 16.0 });
        m.set_bar(if mini { 40.0 } else { 56.0 });
        m.set_hit(if mini { 36.0 } else { 46.0 });
        m.set_radius(if mini { 14.0 } else { 16.0 });
        m.set_panel(self.display.panel());
        m.set_portrait(self.display.height > self.display.width);
        m.set_chat_width(self.avail());
        m.set_screen_width(self.display.width);
        let motion = ui.global::<Motion>();
        let light = self.display.light_motion();
        motion.set_local(if light { 0.0 } else { 1.0 });
        motion.set_screen(if light { 0.0 } else { 1.0 });
        motion.set_tick(if light { 66 } else { 16 });
    }

    fn dark(&self) -> bool {
        match self.model.setting_str("theme", "dark").as_str() {
            "light" => false,
            "auto" => {
                use chrono::Timelike;
                let h = chrono::Local::now().hour();
                !(7..19).contains(&h)
            }
            _ => true,
        }
    }

    fn apply_theme(&mut self) {
        let ui = self.ui();
        let p = ui.global::<Palette>();
        let dark = self.dark();
        let c = |h: u32| Color::from_rgb_u8((h >> 16) as u8, (h >> 8) as u8, h as u8);
        let ca = |h: u32, a: u8| Color::from_argb_u8(a, (h >> 16) as u8, (h >> 8) as u8, h as u8);
        p.set_dark(dark);
        if dark {
            p.set_bg(c(0x000000));
            p.set_surface(c(0x0f1130));
            p.set_surface_2(c(0x181b45));
            p.set_surface_3(c(0x232860));
            p.set_line(ca(0x96a0ff, 31));
            p.set_line_strong(ca(0x96a0ff, 61));
            p.set_text(c(0xf2f3fb));
            p.set_text_2(c(0xaab0d6));
            p.set_text_3(c(0x858bb6));
            p.set_accent(c(0x6f93ff));
            p.set_accent_fill(c(0x2f58d6));
            p.set_accent_soft(ca(0x6f93ff, 41));
            p.set_on_accent(c(0xffffff));
            p.set_user_bubble(c(0x1c2160));
            p.set_code_bg(c(0x07081c));
            p.set_danger(c(0xff8a8a));
            p.set_danger_soft(ca(0xff6e6e, 31));
            p.set_success(c(0x5fd6a4));
            p.set_warning(c(0xf5bd64));
        } else {
            p.set_bg(c(0xf4f5fb));
            p.set_surface(c(0xffffff));
            p.set_surface_2(c(0xe9ecf8));
            p.set_surface_3(c(0xdce1f5));
            p.set_line(ca(0x141c5a, 26));
            p.set_line_strong(ca(0x141c5a, 51));
            p.set_text(c(0x0c0e2e));
            p.set_text_2(c(0x464c76));
            p.set_text_3(c(0x5b618d));
            p.set_accent(c(0x2a52cc));
            p.set_accent_fill(c(0x2f58d6));
            p.set_accent_soft(ca(0x2f58d6, 26));
            p.set_on_accent(c(0xffffff));
            p.set_user_bubble(c(0xdfe5fb));
            p.set_code_bg(c(0xf0f2fa));
            p.set_danger(c(0xc22c2c));
            p.set_danger_soft(ca(0xc82828, 20));
            p.set_success(c(0x17804f));
            p.set_warning(c(0x9a6300));
        }
        // Colours from the look in settings.toml or from Hermes, already checked by theme.py:
        // the accent everywhere, the background and lights in the dark theme only.
        let t = &self.model.theme;
        if let Some(accent) = hex(&t.accent) {
            p.set_accent(accent);
            p.set_accent_fill(accent);
            p.set_accent_soft(accent.with_alpha(0.16));
        }
        if let Some(on) = hex(&t.on_accent) {
            p.set_on_accent(on);
        }
        if dark {
            if let Some(bg) = hex(&t.background) {
                p.set_bg(bg);
            }
        }
    }

    fn lights(&self) -> Lights {
        let mut l = if self.dark() { Lights::dark() } else { Lights::light() };
        if self.dark() {
            let aura = &self.model.theme.aura;
            if let Some(c) = aura.idle.as_deref().and_then(Rgb::hex) {
                l.idle.0 = c;
            }
            if let Some(c) = aura.working.as_deref().and_then(Rgb::hex) {
                l.working.0 = c;
            }
            if let Some(c) = aura.waiting.as_deref().and_then(Rgb::hex) {
                l.waiting.0 = c;
            }
        }
        l
    }

    /// Draws the state light (and the lock screen's) if anything about it changed.
    fn draw_lights(&mut self, force: bool) {
        let ui = self.ui();
        let d = self.display;
        let shape = if d.layout() == "wide" { Shape::Panel { panel: d.panel() } } else { Shape::Header };
        let (lw, lh) = light::extent(shape, d.width, d.height);
        let (pw, ph) = ((lw * d.scale).round() as u32, (lh * d.scale).round() as u32);
        let key = format!("{:?}{lw}{lh}{}", self.mix, self.dark());
        if !force && key == self.lights_key {
            return;
        }
        let bg = rgb(ui.global::<Palette>().get_bg());
        let lights = self.lights();
        let px = light::draw(shape, &self.mix, &lights, bg, pw.max(1), ph.max(1), d.scale, d.depth16);
        ui.set_light(image_rgb(&px, pw.max(1), ph.max(1)));
        ui.set_light_width(lw);
        ui.set_light_height(lh);
        if force || self.lights_key.is_empty() {
            let (w, h) = ((d.width * d.scale) as u32, (d.height * d.scale) as u32);
            let idle = Mix { idle: 1.0, breath: 1.0, ..Default::default() };
            let lock = light::draw(Shape::Lock, &idle, &lights, bg, w.max(1), h.max(1), d.scale, d.depth16);
            ui.set_lock_light(image_rgb(&lock, w.max(1), h.max(1)));
        }
        self.lights_key = key;
    }

    // -- the header ---------------------------------------------------------------------------

    fn refresh_header(&mut self) {
        let ui = self.ui();
        let mood = self.model.mood();
        ui.set_mood(
            match mood {
                Mood::Idle => "idle",
                Mood::Working => "working",
                Mood::Waiting => "waiting",
                Mood::Away => "away",
            }
            .into(),
        );
        let name = self.model.name();
        ui.set_initial(name.chars().next().map(|c| c.to_uppercase().to_string()).unwrap_or_default().into());
        ui.set_name(name.into());
        let (l1, l2) = self.model.header_lines();
        ui.set_line1(l1.into());
        ui.set_line2(l2.into());
        ui.set_working(self.model.turn.is_some());
        ui.set_progress(self.model.progress().map(|p| p as f32).unwrap_or(-1.0));
        let tools: Vec<ToolData> = self
            .model
            .turn
            .as_ref()
            .map(|t| {
                t.tools
                    .iter()
                    .rev()
                    .take(3)
                    .rev()
                    .map(|t| ToolData { label: t.label().into(), state: t.state.clone().into() })
                    .collect()
            })
            .unwrap_or_default();
        ui.set_tools(ModelRc::new(VecModel::from(tools)));
        let (text, warn) = if !self.model.connected {
            ("Waiting for this device's service".to_string(), false)
        } else {
            match self.model.state.as_str() {
                "connecting" => ("Reaching your Hermes".into(), false),
                "offline" => (
                    if self.model.error.is_empty() {
                        "Hermes is not answering".into()
                    } else {
                        self.model.error.clone()
                    },
                    true,
                ),
                "setup" | "signin" => ("Set this desk up first: lantern setup, over SSH".into(), true),
                _ => (String::new(), false),
            }
        };
        ui.set_link_text(text.into());
        ui.set_link_warn(warn);
        ui.set_can_send(self.model.connected && self.model.state == "ready");
        // The avatar, once per profile.
        if let Some(url) = self.model.profile().and_then(|p| p.avatar.clone()) {
            if self.avatar_for != url {
                self.avatar_for = url.clone();
                self.avatar = None;
                ui.set_has_avatar(false);
                let size = (48.0 * self.display.scale) as u32;
                self.request(&url, size, size, true);
            }
        }
        let target = match mood {
            Mood::Idle => 0,
            Mood::Working => 1,
            Mood::Waiting => 2,
            Mood::Away => 3,
        };
        let current = [self.mix.idle, self.mix.working, self.mix.waiting, self.mix.away];
        if mood == Mood::Working && current[target] == 0.0 {
            self.turn_started = Instant::now();
        }
    }

    fn refresh_clock(&mut self) {
        let ui = self.ui();
        let (t, d, date) = self.clock.now();
        if ui.get_time().as_str() != t {
            ui.set_time(t.into());
            ui.set_day(d.into());
            ui.set_date(date.into());
            self.refresh_widgets();
        }
    }

    // -- the conversation ------------------------------------------------------------------------

    fn update_pacer(&mut self) {
        match &self.model.turn {
            Some(turn) if !turn.replied => {
                if self.pacing_turn.as_deref() != Some(turn.id.as_str()) {
                    self.pacer = Pacer::default();
                    self.pacing_turn = Some(turn.id.clone());
                }
                self.pacer.set_target(&turn.text);
            }
            _ => {
                self.pacer.finish();
            }
        }
    }

    fn blocks_for(&mut self, id: &str, text: &str) -> Vec<Block> {
        if let Some((t, b)) = self.parsed.get(id) {
            if t == text {
                return b.clone();
            }
        }
        let blocks = markdown::parse(text);
        self.parsed.insert(id.to_string(), (text.to_string(), blocks.clone()));
        blocks
    }

    /// The width text and pictures get, in logical pixels.
    fn avail(&self) -> f32 {
        let d = self.display;
        let chat = if d.layout() == "wide" { d.width - d.panel() - 1.0 - 32.0 } else { d.width - 24.0 };
        chat.max(100.0)
    }

    fn block_data(&mut self, b: &Block) -> BlockData {
        let mut out = BlockData::default();
        match b {
            Block::Para(t) => {
                out.kind = "p".into();
                out.text = styled(t);
            }
            Block::Heading(level, t) => {
                out.kind = "h".into();
                out.level = *level as i32;
                out.text = styled(&format!("**{t}**"));
            }
            Block::Item { depth, marker, text } => {
                out.kind = "li".into();
                out.level = *depth as i32;
                out.marker = marker.clone().into();
                out.text = styled(text);
            }
            Block::Quote(t) => {
                out.kind = "quote".into();
                out.text = styled(t);
            }
            Block::Code { text, .. } => {
                out.kind = "code".into();
                out.plain = text.clone().into();
            }
            Block::Rule => out.kind = "rule".into(),
            Block::Image { url, alt } => return self.picture_block(url, alt),
        }
        out
    }

    fn picture_block(&mut self, url: &str, alt: &str) -> BlockData {
        let d = self.display;
        let (mw, mh) = ((self.avail() * d.scale) as u32, ((d.height * 0.6).min(d.height - 96.0) * d.scale) as u32);
        let mut out = BlockData { kind: "img".into(), plain: alt.into(), ..Default::default() };
        if let Some((image, w, h)) = self.cache.get(url, mw) {
            out.img_width = w as f32 / d.scale;
            out.img_height = h as f32 / d.scale;
            out.image = image;
            out.loaded = true;
        } else {
            self.request(url, mw, mh.max(48), false);
        }
        out
    }

    fn request(&mut self, url: &str, w: u32, h: u32, cover: bool) {
        if self.pending.insert((url.to_string(), w)) {
            let _ = self.pictures.send(PictureRequest { url: url.to_string(), width: w, height: h, cover });
        }
    }

    pub fn picture(&mut self, url: String, width: u32, result: Result<Picture, String>) {
        self.pending.remove(&(url.clone(), width));
        match result {
            Ok(p) => {
                if url == self.avatar_for {
                    let img = image_of(&p);
                    let ui = self.ui();
                    ui.set_avatar(img.clone());
                    ui.set_has_avatar(true);
                    self.avatar = Some(img);
                } else {
                    let bytes = p.rgba.len();
                    self.cache.put(&url, width, (image_of(&p), p.width, p.height), bytes);
                    self.refresh_messages();
                }
            }
            Err(e) => link::log::info(&format!("picture {url}: {e}")),
        }
    }

    fn message_data(&mut self, m: &crate::model::Message, live: bool) -> (String, Vec<BlockData>, MessageData) {
        let mut blocks: Vec<BlockData> = Vec::new();
        let text = m.text.clone();
        for b in self.blocks_for(&m.id, &text) {
            blocks.push(self.block_data(&b));
        }
        for media in &m.media {
            if media.kind == "image" {
                blocks.push(self.picture_block(&media.url, &media.name));
            } else {
                let kind = if media.kind == "audio" { "Audio" } else { "File" };
                let size = size_text(media.size);
                blocks.push(BlockData {
                    kind: "file".into(),
                    plain: media.name.clone().into(),
                    detail: if size.is_empty() { kind.into() } else { format!("{kind}, {size}").into() },
                    ..Default::default()
                });
            }
        }
        let error = m.error.clone().unwrap_or_default();
        let role = if !error.is_empty() && m.text.trim().is_empty() {
            "error"
        } else if m.command.is_some() {
            "command"
        } else {
            m.role.as_str()
        };
        let data = MessageData {
            id: m.id.clone().into(),
            role: role.into(),
            blocks: ModelRc::default(),
            time: if m.role == "assistant" && !live && !m.interim { time_of(m.ts).into() } else { "".into() },
            interim: m.interim,
            live,
            error: error.into(),
        };
        (m.id.clone(), blocks, data)
    }

    pub fn refresh_messages(&mut self) {
        let mut wanted: Vec<(String, Vec<BlockData>, MessageData)> = Vec::new();
        let messages = self.model.view.messages.clone();
        // The small screen keeps the last few exchanges; history is a scroll away on the large one.
        let keep = if self.display.layout() == "mini" { 12 } else { 40 };
        let start = messages.len().saturating_sub(keep);
        for m in &messages[start..] {
            if m.text.trim().is_empty() && m.media.is_empty() && m.error.is_none() {
                continue;
            }
            wanted.push(self.message_data(m, false));
        }
        if let Some(turn) = self.model.turn.clone() {
            if !turn.replied {
                let live = crate::model::Message {
                    id: format!("live-{}", turn.id),
                    role: "assistant".into(),
                    text: self.pacer.text(),
                    ..Default::default()
                };
                wanted.push(self.message_data(&live, true));
            }
        }
        // Change only the rows and blocks that differ, so only they are redrawn.
        let count = wanted.len();
        for (i, (id, blocks, mut data)) in wanted.into_iter().enumerate() {
            if i < self.rows.len() && self.rows[i].id == id {
                let row = &mut self.rows[i];
                sync(&row.blocks, blocks);
                data.blocks = ModelRc::from(row.blocks.clone());
                if row.data != data {
                    row.data = data.clone();
                    self.messages.set_row_data(i, data);
                }
            } else {
                while self.rows.len() > i {
                    self.rows.pop();
                    self.messages.remove(self.messages.row_count() - 1);
                }
                let model = Rc::new(VecModel::from(blocks));
                data.blocks = ModelRc::from(model.clone());
                self.rows.push(Row { id, blocks: model, data: data.clone() });
                self.messages.push(data);
            }
        }
        while self.rows.len() > count {
            self.rows.pop();
            self.messages.remove(self.messages.row_count() - 1);
        }
        let ids: HashSet<&str> = self.rows.iter().map(|r| r.id.as_str()).collect();
        self.parsed.retain(|id, _| ids.contains(id.as_str()));
    }

    // -- prompts -------------------------------------------------------------------------------

    fn context(&self) -> Option<Context> {
        if self.locked {
            return Some(Context::Lock);
        }
        match &self.model.prompt {
            Some(p) => Some(Context::Prompt {
                id: key_of(&p.id),
                answers: if p.free_text && p.choices.is_empty() { 0 } else { p.answers().len() },
            }),
            None => Some(Context::Chat),
        }
    }

    fn refresh_prompt(&mut self) {
        let ui = self.ui();
        let Some(p) = self.model.prompt.clone() else {
            self.prompt_key = None;
            ui.set_prompt(PromptData::default());
            return;
        };
        if self.prompt_key.as_deref() != Some(p.id.as_str()) {
            // A new card: focus on its first answer (Deny), and deaf for a moment.
            self.prompt_key = Some(p.id.clone());
            self.prompt_hold = 0.0;
            self.arm_later();
            if let Some(ctx) = self.context() {
                self.button.set_focus(ctx, 0);
            }
        }
        let choices: Vec<ChoiceData> = if p.free_text && p.choices.is_empty() {
            Vec::new()
        } else {
            p.answers().into_iter().map(|c| ChoiceData { id: c.id.into(), label: c.label.into() }).collect()
        };
        ui.set_prompt(PromptData {
            shown: true,
            kind: p.kind.clone().into(),
            title: if p.title.is_empty() {
                if p.kind == "approval" {
                    "Allow this command?".into()
                } else {
                    "Hermes asks".into()
                }
            } else {
                p.title.clone().into()
            },
            text: p.text.clone().into(),
            command: p.command.clone().unwrap_or_default().into(),
            choices: ModelRc::new(VecModel::from(choices)),
            focus: self.button.focus() as i32,
            hold: self.prompt_hold as f32,
            armed: self.armed(),
            free_text: p.free_text && p.choices.is_empty(),
        });
    }

    /// The card ignores answers for a moment: after it appears, and after the screen wakes.
    fn arm_later(&mut self) {
        const ARM: Duration = Duration::from_millis(300);
        self.armed_at = Instant::now() + ARM;
        let me = self.me.clone();
        Timer::single_shot(ARM + Duration::from_millis(5), move || {
            if let Some(app) = me.upgrade() {
                app.borrow_mut().refresh_prompt();
            }
        });
    }

    fn armed(&self) -> bool {
        Instant::now() >= self.armed_at
    }

    fn answer(&mut self, choice: &str) {
        let Some(p) = self.model.prompt.clone() else { return };
        if !self.armed() {
            return; // too soon after the card appeared or the screen woke
        }
        if p.kind == "approval" && choice != "once" && choice != "deny" {
            return; // rule 4: the desk allows once or denies, nothing broader
        }
        self.ops.fire("answer", json!({"id": p.id, "choice": choice}));
    }

    fn send(&mut self, text: &str) {
        let text = text.trim();
        if text.is_empty() {
            return;
        }
        if let Some(p) = &self.model.prompt {
            if p.free_text && p.choices.is_empty() {
                let id = p.id.clone();
                self.ops.fire("answer", json!({"id": id, "text": text}));
                return;
            }
        }
        if text.starts_with('/') {
            self.ops.fire("command", json!({"text": text}));
        } else {
            self.ops.fire("send", json!({"text": text}));
        }
    }

    pub fn fire(&mut self, op: &str, fields: Value) {
        self.ops.fire(op, fields);
    }

    // -- the lock screen and widgets ---------------------------------------------------------------

    pub fn set_locked(&mut self, locked: bool) {
        if self.locked == locked {
            return;
        }
        self.locked = locked;
        self.ui().set_locked(locked);
        self.ops.fire("screen", json!({"view": if locked { "lock" } else { "chat" }}));
    }

    fn refresh_widgets(&mut self) {
        let d = self.display;
        let mini = d.layout() == "mini";
        let portrait = d.height > d.width;
        let list_lines = if mini { 2 } else { 3 };
        let widgets: Vec<WidgetData> = self.model.widgets.iter().filter_map(|w| widget(w, list_lines)).collect();
        let rows = arrange(widgets, mini, portrait, d.height);
        self.ui().set_widgets(ModelRc::new(VecModel::from(rows)));
    }

    // -- sleep ------------------------------------------------------------------------------------

    fn sleep_settings(&self) -> sleep::Settings {
        let m = &self.model;
        let d = sleep::Settings::default();
        sleep::Settings {
            dim_after_s: m.setting_f64("dim_after_s", d.dim_after_s),
            off_after_s: m.setting_f64("off_after_s", d.off_after_s),
            lock_after_s: m.setting_f64("lock_after_s", d.lock_after_s),
            quiet: match (
                sleep::minutes(&m.setting_str("quiet_start", "23:00")),
                sleep::minutes(&m.setting_str("quiet_end", "07:00")),
            ) {
                (Some(a), Some(b)) => Some((a, b)),
                _ => None,
            },
            // Proposed for settings.toml's [sleep]; until the service sends it, off.
            off_during_quiet: m.setting_bool("off_during_quiet", false),
            brightness: m.setting_f64("brightness", d.brightness),
        }
    }

    /// A touch, key or press of the button. Says whether it was the waking one, to be swallowed.
    pub fn input(&mut self) -> sleep::Outcome {
        let now = self.now();
        let out = self.sleep.input(now);
        if out.swallow {
            self.apply_sleep();
            // A card that was on screen while it slept is deaf for a moment after waking too,
            // and starts again on Deny.
            if self.model.prompt.is_some() {
                if let Some(ctx) = self.context() {
                    self.button.set_focus(ctx, 0);
                }
                self.prompt_hold = 0.0;
                self.arm_later();
                self.refresh_prompt();
            }
        }
        out
    }

    /// For the tour: as if the idle time had run out (the screen goes off; no lock while a
    /// prompt waits).
    pub fn sleep_now(&mut self) {
        let s = self.sleep_settings();
        let later = self.now() + s.off_after_s.max(s.dim_after_s).max(1.0) + 1.0;
        let minute = self.minute();
        let _ = self.sleep.tick(later, minute, false, &s);
        self.apply_sleep();
    }

    pub fn asleep(&self) -> bool {
        self.sleep.screen != Screen::On
    }

    /// Someone used the screen while it was on.
    pub fn activity(&mut self) {
        let now = self.now();
        self.sleep.activity(now);
    }

    fn second(&mut self) {
        self.refresh_clock();
        let s = self.sleep_settings();
        let busy = self.model.turn.is_some() || self.model.prompt.is_some();
        let (now, minute) = (self.now(), self.minute());
        let out = self.sleep.tick(now, minute, busy, &s);
        if out.lock && !busy && self.model.connected {
            self.set_locked(true);
        }
        self.apply_sleep();
    }

    fn apply_sleep(&mut self) {
        let s = self.sleep_settings();
        let level = self.sleep.level(&s);
        let ui = self.ui();
        let screen = match self.sleep.screen {
            Screen::On => 0,
            Screen::Dim => 1,
            Screen::Off => 2,
        };
        if ui.get_sleep_level() == screen {
            return;
        }
        ui.set_sleep_level(screen);
        match &self.backlight {
            Some(bl) => {
                if let Err(e) = bl.set(level) {
                    link::log::info(&format!("backlight {}: {e}", bl.name()));
                }
                ui.set_shade(0.0);
                crate::platform::set_drawing(self.sleep.drawing());
            }
            None if self.sleep.screen != Screen::Dim && crate::platform::blank(self.sleep.screen == Screen::Off) => {
                // The framebuffer switched the panel off itself.
                ui.set_shade(0.0);
                crate::platform::set_drawing(self.sleep.drawing());
            }
            None => {
                // No backlight to switch: draw black (or a dim veil), then stop drawing.
                ui.set_shade(match self.sleep.screen {
                    Screen::On => 0.0,
                    Screen::Dim => 0.55,
                    Screen::Off => 1.0,
                });
                if self.sleep.drawing() {
                    crate::platform::set_drawing(true);
                } else {
                    Timer::single_shot(Duration::from_millis(250), || crate::platform::set_drawing(false));
                }
            }
        }
    }

    // -- the one button ---------------------------------------------------------------------------

    pub fn button_event(app: &Rc<RefCell<App>>, down: bool) {
        let mut a = app.borrow_mut();
        let now = a.now();
        let Some(ctx) = a.context() else { return };
        let actions = if down {
            a.button_down = true;
            let waking = a.input().swallow;
            a.button.press(now, ctx, waking)
        } else {
            a.button_down = false;
            a.button.release(now, ctx)
        };
        a.button_actions(actions);
        drop(a);
        App::ensure_effects(app);
    }

    fn button_actions(&mut self, actions: Vec<button::Action>) {
        for action in actions {
            match action {
                button::Action::Ok => {}
                button::Action::Unlock => self.set_locked(false),
                button::Action::TalkStart => link::log::info("push to talk: voice is not in the prototype yet"),
                button::Action::TalkEnd => {}
                button::Action::Focus(_) => self.refresh_prompt(),
                button::Action::Fill(f) => {
                    self.prompt_hold = f;
                    let ui = self.ui();
                    let mut p = ui.get_prompt();
                    if p.shown {
                        p.hold = f as f32;
                        p.focus = self.button.focus() as i32;
                        ui.set_prompt(p);
                    }
                }
                button::Action::Answer(i) => {
                    let id = self.model.prompt.as_ref().and_then(|p| p.answers().get(i).map(|c| c.id.clone()));
                    if let Some(id) = id {
                        self.answer(&id);
                    }
                }
            }
        }
    }

    // -- effects: the light, the pacer and a held button, at the panel's rate ----------------------

    pub fn ensure_effects(app: &Rc<RefCell<App>>) {
        let a = app.borrow();
        if a.effects.running() || !a.effects_needed() {
            return;
        }
        let interval = Duration::from_millis(if a.display.light_motion() { 83 } else { 33 });
        let weak = Rc::downgrade(app);
        a.effects.start(TimerMode::Repeated, interval, move || {
            if let Some(app) = weak.upgrade() {
                let keep = app.borrow_mut().effects_step();
                if !keep {
                    app.borrow().effects.stop();
                }
            }
        });
        drop(a);
        app.borrow_mut().effects_last = Instant::now();
    }

    fn effects_needed(&self) -> bool {
        let target = self.mood_index();
        let w = [self.mix.idle, self.mix.working, self.mix.waiting, self.mix.away];
        let fading = w[target] < 1.0 || w.iter().enumerate().any(|(i, v)| i != target && *v > 0.0);
        fading || self.model.mood() == Mood::Working || !self.pacer.done() || self.button_down
    }

    fn mood_index(&self) -> usize {
        match self.model.mood() {
            Mood::Idle => 0,
            Mood::Working => 1,
            Mood::Waiting => 2,
            Mood::Away => 3,
        }
    }

    fn effects_step(&mut self) -> bool {
        let dt = self.effects_last.elapsed().as_secs_f32().min(0.25);
        self.effects_last = Instant::now();
        if !self.sleep.drawing() {
            return self.effects_needed();
        }
        let target = self.mood_index();
        let moved = self.mix.toward(target, dt, 0.9);
        let breath = if target == 1 { light::breath_at(self.turn_started.elapsed().as_secs_f32()) } else { 1.0 };
        let breathing = (self.mix.breath - breath).abs() > 0.004;
        if breathing {
            self.mix.breath = breath;
        }
        if moved || breathing {
            self.draw_lights(false);
        }
        if !self.pacer.done() && self.pacer.step(dt as f64) {
            self.refresh_messages();
        }
        if self.button_down {
            let now = self.now();
            if let Some(ctx) = self.context() {
                let actions = self.button.tick(now, ctx);
                self.button_actions(actions);
            }
        }
        self.effects_needed()
    }

    /// For screenshots: whether everything has arrived and settled.
    pub fn settled(&self) -> bool {
        self.pending.is_empty() && self.pacer.done() && self.mix.settled()
    }

    pub fn cache_bytes(&self) -> usize {
        self.cache.used()
    }
}

/// Changes a model to `new`, touching only rows that differ.
fn sync<T: Clone + PartialEq + 'static>(model: &VecModel<T>, new: Vec<T>) {
    let old = model.row_count();
    for (i, item) in new.iter().enumerate() {
        if i < old {
            if model.row_data(i).as_ref() != Some(item) {
                model.set_row_data(i, item.clone());
            }
        } else {
            model.push(item.clone());
        }
    }
    for _ in new.len()..old {
        model.remove(model.row_count() - 1);
    }
}

/// About how tall a widget's card is, in logical pixels, to know how many fit.
fn card_height(w: &WidgetData, mini: bool) -> f32 {
    let (base, line) = if mini { (40.0, 19.0) } else { (58.0, 25.0) };
    let big = if w.big.is_empty() {
        0.0
    } else if mini {
        22.0
    } else {
        31.0
    };
    let lines = w.lines.row_count() as f32 * line;
    let caption = if w.line.is_empty() { 0.0 } else { line * if w.kind == "text" { 2.0 } else { 1.0 } };
    let bar = if w.kind == "progress" { 14.0 } else { 0.0 };
    base - line + big + lines + caption + bar
}

/// The lock screen's rows, as lock.css lays them out: two widgets a row (a wide one alone), or one
/// a row on the small panel's landscape. Only the rows that fit; Hermes's order is kept.
fn arrange(widgets: Vec<WidgetData>, mini: bool, portrait: bool, height: f32) -> Vec<WidgetRow> {
    let two = !mini || portrait;
    let room = match (mini, portrait) {
        (true, false) => height - 16.0,
        (false, false) => height - 32.0,
        (true, true) => height - 26.0 - 118.0 - 12.0,
        (false, true) => height - 46.0 - 150.0 - 18.0,
    };
    let gap = if mini { 6.0 } else { 10.0 };
    let mut rows: Vec<WidgetRow> = Vec::new();
    let mut waiting: Option<WidgetData> = None;
    let push = |rows: &mut Vec<WidgetRow>, a: WidgetData, b: Option<WidgetData>| {
        let pair = b.is_some();
        rows.push(WidgetRow { a, b: b.unwrap_or_default(), pair });
    };
    for w in widgets {
        if !two || w.wide {
            if let Some(a) = waiting.take() {
                push(&mut rows, a, None);
            }
            push(&mut rows, w, None);
        } else if let Some(a) = waiting.take() {
            push(&mut rows, a, Some(w));
        } else {
            waiting = Some(w);
        }
    }
    if let Some(a) = waiting {
        push(&mut rows, a, None);
    }
    let mut used = 0.0;
    let mut keep = 0;
    for r in &rows {
        let h = card_height(&r.a, mini).max(if r.pair { card_height(&r.b, mini) } else { 0.0 });
        let next = used + if keep > 0 { gap } else { 0.0 } + h;
        if next > room {
            break;
        }
        used = next;
        keep += 1;
    }
    rows.truncate(keep.max(1).min(rows.len()));
    rows
}

/// One lock-screen widget, drawn by its type (ui/src/components/Widgets.tsx).
fn widget(w: &Value, list_lines: usize) -> Option<WidgetData> {
    let kind = w.get("type").and_then(Value::as_str)?.to_string();
    let d = w.get("data").cloned().unwrap_or(Value::Null);
    let title = w.get("title").and_then(Value::as_str).unwrap_or("").to_string();
    let num = |v: &Value| -> String {
        match v {
            Value::Number(n) => n
                .as_f64()
                .map(|f| if f.fract() == 0.0 { format!("{}", f as i64) } else { format!("{f:.0}") })
                .unwrap_or_default(),
            Value::String(s) => s.clone(),
            _ => String::new(),
        }
    };
    let mut out = WidgetData {
        kind: kind.clone().into(),
        title: title.into(),
        wide: w.get("size").and_then(Value::as_str) == Some("wide"),
        ..Default::default()
    };
    match kind.as_str() {
        "clock" => {
            let zone = w.get("zone").and_then(Value::as_str).unwrap_or("UTC");
            let (time, note) = clock_in(zone);
            out.big = time.into();
            out.line = note.into();
        }
        "weather" => {
            if let Some(t) = d.get("temperature") {
                out.big = num(t).into();
                out.unit = format!("°{}", w.get("units").and_then(Value::as_str).unwrap_or("C")).into();
                let mut line = d.get("summary").and_then(Value::as_str).unwrap_or("").to_string();
                if let (Some(h), Some(l)) = (d.get("high"), d.get("low")) {
                    line.push_str(&format!(" · {}° / {}°", num(h), num(l)));
                }
                out.line = line.into();
            } else {
                out.line = "Fetching the weather".into();
            }
        }
        "stat" => {
            out.big = d.get("value").map(num).unwrap_or_else(|| "–".into()).into();
            out.unit = d.get("unit").and_then(Value::as_str).unwrap_or("").into();
            out.trend = match d.get("trend").and_then(Value::as_str) {
                Some("up") => "↗",
                Some("down") => "↘",
                Some(_) => "→",
                None => "",
            }
            .into();
            out.line = d.get("caption").and_then(Value::as_str).unwrap_or("").into();
        }
        "text" => out.line = d.get("text").and_then(Value::as_str).unwrap_or("").into(),
        "list" => {
            let items = d.get("items").and_then(Value::as_array).cloned().unwrap_or_default();
            let lines: Vec<WidgetLine> = items
                .iter()
                .take(list_lines)
                .map(|i| WidgetLine {
                    text: i.get("text").and_then(Value::as_str).unwrap_or("").into(),
                    detail: i.get("detail").and_then(Value::as_str).unwrap_or("").into(),
                })
                .collect();
            if lines.is_empty() {
                out.line = "Nothing here".into();
            }
            out.lines = ModelRc::new(VecModel::from(lines));
        }
        "progress" => {
            out.progress = d.get("value").and_then(Value::as_f64).unwrap_or(0.0) as f32;
            out.big = format!("{}%", (out.progress * 100.0).round()).into();
            out.line = d.get("caption").and_then(Value::as_str).unwrap_or("").into();
        }
        _ => return None,
    }
    if w.get("error").is_some_and(|e| !e.is_null()) {
        out.line = "Could not update".into();
    } else if w.get("stale").and_then(Value::as_bool) == Some(true) {
        out.line = "Out of date".into();
    }
    Some(out)
}

/// The time in a zone, and how far it is from here ("+9 h", "Tomorrow, +9 h").
fn clock_in(zone: &str) -> (String, String) {
    use chrono::{Offset, TimeZone, Utc};
    let Ok(tz) = tzfile::Tz::named(zone) else { return ("--:--".into(), String::new()) };
    let now = Utc::now();
    let there = (&tz).from_utc_datetime(&now.naive_utc());
    let here = chrono::Local::now();
    let diff_min = (there.offset().fix().local_minus_utc() - here.offset().fix().local_minus_utc()) / 60;
    let day = there.date_naive().cmp(&here.date_naive());
    let hours = diff_min as f64 / 60.0;
    let offset = if diff_min == 0 {
        "Same time".to_string()
    } else if diff_min % 60 == 0 {
        format!("{}{} h", if hours > 0.0 { "+" } else { "" }, hours as i64)
    } else {
        format!("{}{:.1} h", if hours > 0.0 { "+" } else { "" }, hours)
    };
    let note = match day {
        std::cmp::Ordering::Greater => format!("Tomorrow, {offset}"),
        std::cmp::Ordering::Less => format!("Yesterday, {offset}"),
        std::cmp::Ordering::Equal => offset,
    };
    (there.format("%H:%M").to_string(), note)
}

/// The picture thread: fetches and prepares pictures one at a time, off the UI thread.
pub fn picture_thread(
    endpoint: impl Fn() -> Option<Endpoint> + Send + 'static,
    depth16: bool,
    rx: std::sync::mpsc::Receiver<PictureRequest>,
    done: impl Fn(String, u32, Result<Picture, String>) + Send + 'static,
) {
    std::thread::spawn(move || {
        while let Ok(req) = rx.recv() {
            let result = match endpoint() {
                Some(ep) => media::load(&ep, &req.url, req.width, req.height, req.cover, depth16),
                None => Err("no service".into()),
            };
            done(req.url, req.width, result);
        }
    });
}
