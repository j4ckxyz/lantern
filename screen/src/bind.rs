// SPDX-License-Identifier: GPL-3.0-only
//! The model into Slint, and the screen's actions back out as operations.
//!
//! Everything here runs on the UI thread. The link and picture threads hand their results over
//! with `slint::invoke_from_event_loop`.

use crate::applet::{self, Applet};
use crate::button::{self, Button, Context, Gestures};
use crate::evdev::Control;
use crate::home::{self, Home};
use crate::keys::{self, Act, Key, Keys, Mods};
use crate::light::{self, Lights, Mix, Rgb, Shape};
use crate::link::{self, Endpoint, Ops};
use crate::markdown::{self, Block};
use crate::media::{self, Cache, Picture};
use crate::menu::{Do as MenuDo, Menu, Opt as MenuOpt, Outcome as MenuOutcome, Row as MenuItem};
use crate::model::{Changed, Model, Mood, Pacer};
use crate::pad::{self, Field, Pad};
use crate::parts;
use crate::sleep::{self, Screen, Sleep, Wake};
use crate::speech::{self, Asked, Speech};
use crate::touch::{self, Calibration};
use crate::voice::{self, Phase, Recording};
use crate::wake::{self, Listener};
use crate::{
    backlight::Backlight, AppTile, AppWindow, BlockData, ChatRow, ChoiceData, MenuOption, MenuRow, MessageData,
    Metrics, Motion, MusicData, PadKey, Palette, PartRow, PromptData, ToolData, WidgetData, WidgetLine, WidgetRow,
    Working,
};
use serde_json::{json, Value};
use slint::{
    Color, ComponentHandle, Image, Model as _, ModelRc, SharedPixelBuffer, StyledText, Timer, TimerMode, VecModel,
};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// What the screen is, as the platform or window says.
#[derive(Debug, Clone, Copy)]
pub struct Display {
    pub width: f32,
    pub height: f32,
    pub scale: f32,
    pub depth16: bool,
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
        self.depth16 // an SPI panel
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

/// An operation waiting for its result.
enum Pending {
    VoiceStart,
    Chats,
    /// settings.describe, for the menu.
    Describe,
    /// A change chosen in the menu (and the text, when it was typed): refused, it is shown there.
    Setting(String, Option<String>),
    /// Whether anything answers at the address typed.
    Address,
    /// Signing in, with what was typed.
    SignIn,
    /// Opening a mini app, and working one of its controls.
    AppOpen,
    AppDo,
    /// Only a failure matters: it is shown, in the service's words.
    Say,
}

/// The list of chats (Ctrl+O): `None` rows while it loads.
struct ChatsList {
    rows: Option<Vec<Value>>,
    at: usize,
}

/// What the screen shows of a voice message.
#[derive(Default)]
struct VoiceUi {
    /// "listening", "transcribing", "error" or ""
    state: String,
    /// The service's id for it, once it has one
    id: String,
    error: String,
    until: Option<Instant>,
    /// Begun by the wake word: it ends by itself, when the talking stops.
    hands_free: bool,
    /// When it reached this state, for one that never leaves it.
    since: Option<Instant>,
}

/// A touch on the panel, from when it lands until it lifts.
#[derive(Default)]
struct Finger {
    /// The window was told it landed, so it must be told of the rest.
    told: bool,
    /// Where it landed and where it is, in logical pixels.
    from: (f32, f32),
    at: (f32, f32),
}

/// Holding the message box to talk.
struct Talk {
    since: Instant,
    /// It has been held long enough to be a voice message, not a tap.
    held: bool,
}

/// Holding the message box this long talks; sliding up this far (logical pixels) cancels.
/// A silence this long before Hermes's first words is counted in the header.
const SLOW: Duration = Duration::from_secs(10);
const TALK_HOLD: Duration = Duration::from_millis(250);
const TALK_CANCEL: f32 = 60.0;
/// Calibration that nobody goes on with closes by itself.
const CALIBRATE_FOR: Duration = Duration::from_secs(60);

/// What can talk to the screen besides touch: a keyboard, the one button.
#[derive(Debug, Default, Clone, Copy, PartialEq)]
pub struct Controls {
    pub keyboard: bool,
    pub button: bool,
    /// A pad with three keys and a knob.
    pub pad: bool,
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
    /// The artwork that would not load, so its track shows as words instead.
    art_failed: Option<String>,
    avatar_for: String,
    lights_key: String,
    keys: Keys,
    voice: Option<Recording>,
    voice_start: Option<String>,
    /// The voice message being recorded was begun over a reply being read out, which it stops.
    interrupting: bool,
    voice_ui: VoiceUi,
    /// The wake word: its settings (None: off), when settings.toml was last changed, the open
    /// microphone, and when to try again after it failed.
    wake_word: Option<wake::Settings>,
    wake_file: Option<std::time::SystemTime>,
    wake: Option<Listener>,
    wake_retry: Option<Instant>,
    /// Reading replies aloud: the `speaker` setting ("": silent), the reply being read, the clip
    /// being fetched, and whether the next one answers something asked here.
    speaker: String,
    speech: Option<Speech>,
    clip: Option<String>,
    asked: Asked,
    /// Fetches a path from the service, for clips.
    pub fetch: Fetch,
    waiting: HashMap<String, Pending>,
    chats: Option<ChatsList>,
    notice: Option<(String, bool, Instant)>,
    controls: Controls,
    /// A touch panel is there, what lines it up with the picture, and what is touching it.
    touchable: bool,
    touch_matrix: Option<touch::Matrix>,
    finger: Finger,
    talk: Option<Talk>,
    calibration: Option<Calibration>,
    /// The on-screen keyboard, while something is being typed on it.
    pad: Option<Pad>,
    /// The address was given here, so signing in follows by itself.
    setting_up: bool,
    /// The turn going on, and when it began by this screen's own clock.
    turn_since: Option<(String, Instant)>,
    told_size: (i32, i32, bool),
    /// What the service last heard of the widgets on show.
    told_widgets: Value,
    home: Home,
    /// The mini app that is open, how it was last laid out, and whether it changed under a finger.
    applet: Option<Applet>,
    applet_stale: bool,
    /// Where a slider is now, on its way to the service, and when the last one went.
    slide: Option<(usize, f64)>,
    slide_sent: Instant,
    /// The settings were opened as an app: closing them goes home.
    menu_alone: bool,
    /// Hermes said something while nobody was looking at it.
    news: bool,
    /// Whether to begin on the home screen, until it has.
    pub begin_home: bool,
    /// The touch now on the panel woke the screen: it may turn a page, but not open anything.
    woke: bool,
    /// The `button` setting's key, for the evdev reader.
    pub button_code: Arc<AtomicU32>,
    /// What a pad sends, for the evdev reader (the `keypad` setting), and its key that is down.
    pub pad_codes: Arc<Mutex<[u16; 6]>>,
    pad_down: Option<Control>,
    /// Nothing moves: for the screenshot tour.
    still: bool,
    /// The effects are running at the quicker rate.
    effects_quick: bool,
    /// The rows of the menu, a setting's page and the chats: changed in place, so that a move
    /// through them redraws only what differs.
    menu_model: Rc<VecModel<MenuRow>>,
    option_model: Rc<VecModel<MenuOption>>,
    chat_model: Rc<VecModel<ChatRow>>,
    page_model: Rc<VecModel<WidgetData>>,
    tile_model: Rc<VecModel<AppTile>>,
    /// Where ALSA lists the sound cards (`/proc/asound`).
    pub asound: std::path::PathBuf,
    backlight_failed: bool,
    /// The `font` setting's family, found in fonts/ beside settings.toml or on the system.
    fonts: crate::fonts::Fonts,
    /// The menu and its settings, while open.
    menu: Option<Menu>,
    /// What was typed into the menu, for the change it makes.
    menu_typed: Option<String>,
    /// A picture shown whole: the chat's pictures (address, description) and the one shown.
    viewer: Option<(Vec<(String, String)>, usize)>,
}

pub type Fetch = Arc<dyn Fn(&str) -> Result<Vec<u8>, String> + Send + Sync>;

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
            art_failed: None,
            avatar_for: String::new(),
            lights_key: String::new(),
            keys: Keys::default(),
            voice: None,
            voice_start: None,
            interrupting: false,
            voice_ui: VoiceUi::default(),
            wake_word: None,
            wake_file: None,
            wake: None,
            wake_retry: None,
            speaker: String::new(),
            speech: None,
            clip: None,
            asked: Asked::No,
            fetch: Arc::new(|_| Err("no service".into())),
            waiting: HashMap::new(),
            chats: None,
            notice: None,
            controls: Controls::default(),
            touchable: false,
            touch_matrix: None,
            finger: Finger::default(),
            talk: None,
            calibration: None,
            pad: None,
            setting_up: false,
            turn_since: None,
            told_size: (0, 0, false),
            told_widgets: Value::Null,
            home: Home::default(),
            applet: None,
            applet_stale: false,
            slide: None,
            slide_sent: Instant::now(),
            menu_alone: false,
            news: false,
            begin_home: true,
            woke: false,
            button_code: Arc::new(AtomicU32::new(0)),
            pad_codes: Arc::new(Mutex::new(crate::evdev::pad_codes(""))),
            pad_down: None,
            still: false,
            effects_quick: false,
            menu_model: Rc::default(),
            option_model: Rc::default(),
            chat_model: Rc::default(),
            page_model: Rc::default(),
            tile_model: Rc::default(),
            asound: std::path::PathBuf::from("/proc/asound"),
            backlight_failed: false,
            fonts: crate::fonts::Fonts::new(crate::config::dir().join("fonts")),
            menu: None,
            menu_typed: None,
            viewer: None,
        }));
        app.borrow_mut().me = Rc::downgrade(&app);
        App::wire(&app, ui);
        {
            let mut a = app.borrow_mut();
            ui.set_menu_rows(a.menu_model.clone().into());
            ui.set_detail_options(a.option_model.clone().into());
            ui.set_chats(a.chat_model.clone().into());
            ui.set_pages(a.page_model.clone().into());
            ui.set_apps(a.tile_model.clone().into());
            a.apply_layout();
            a.apply_theme();
            a.refresh_header();
            a.refresh_clock();
            a.draw_lights(true);
            a.refresh_hints();
            ui.set_keyboard(a.controls.keyboard); // until the reader finds one
                                                  // The backlight on, whatever an earlier run left it at.
            if let Some(bl) = &a.backlight {
                if let Err(e) = bl.writable().and_then(|_| bl.set(1.0)) {
                    link::log::info(&format!(
                        "backlight {}: {e}; sleep will draw black instead (screen/device/README.md)",
                        bl.name()
                    ));
                    a.backlight_failed = true;
                }
            }
        }
        ui.invoke_refocus();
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
                app.borrow_mut().stop();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_retry(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().link_action();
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
                app.borrow_mut().move_focus(delta);
            }
        });
        let a = Rc::downgrade(app);
        ui.on_home_tapped(move |x, y| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                if !app.woke {
                    app.home_tapped(x, y);
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_home_touched(move |x, y| {
            if let Some(app) = a.upgrade() {
                let app = app.borrow_mut();
                let at = app.app_under(x, y).filter(|_| !app.woke);
                app.ui().set_app_down(at.map_or(-1, |i| i as i32));
            }
        });
        let a = ui.as_weak();
        ui.on_home_left(move || {
            if let Some(ui) = a.upgrade() {
                ui.set_app_down(-1);
            }
        });
        let a = Rc::downgrade(app);
        ui.on_go_home(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.act(Act::Home);
            }
        });
        let a = Rc::downgrade(app);
        ui.on_applet_back(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.applet_does(applet::Does::Close);
            }
        });
        let a = Rc::downgrade(app);
        ui.global::<Working>().on_press(move |n| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                if let Some(does) = app.applet.as_mut().map(|t| t.touch(n.max(0) as usize)) {
                    app.applet_does(does);
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.global::<Working>().on_slide(move |n, along, done| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                let now = Instant::now();
                if let Some(does) = app.applet.as_mut().map(|t| t.drag(n.max(0) as usize, f64::from(along), now)) {
                    app.applet_does(does);
                }
                if done {
                    app.slide_now();
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_swiped(move |forward| {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().act(if forward { Act::PageNext } else { Act::PagePrevious });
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
        ui.on_key(move |text, ctrl, shift, alt, repeat, down| {
            let Some(app) = a.upgrade() else { return false };
            let Ok(mut app) = app.try_borrow_mut() else { return false };
            app.key(text.as_str(), Mods { ctrl, shift, alt }, repeat, down)
        });
        let a = Rc::downgrade(app);
        ui.on_talk_down(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().talk_down();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_voice_tapped(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().voice_tapped();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_pick_chat(move |i| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                if let Some(c) = app.chats.as_mut() {
                    c.at = i.max(0) as usize;
                }
                app.chats_pick();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_close_chats(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().chats_close();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_type_tapped(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.pad_message();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_pad_key(move |i| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.pad_key(i.max(0) as usize);
            }
        });
        let a = Rc::downgrade(app);
        ui.on_pad_close(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.pad_close();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_pad_reveal(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                if let Some(p) = app.pad.as_mut() {
                    p.reveal = !p.reveal;
                }
                app.refresh_pad();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_earlier(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.earlier();
            }
        });
        let a = Rc::downgrade(app);
        ui.on_menu_back(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.act(Act::MenuBack);
            }
        });
        let a = Rc::downgrade(app);
        ui.on_viewer_step(move |n| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.viewer_step(n);
            }
        });
        // A touch on the menu's dots, its rows and choices, and on pictures.
        let a = Rc::downgrade(app);
        ui.on_open_menu(move || {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                if app.menu.is_some() {
                    app.menu_close();
                } else {
                    app.menu_open();
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_menu_row(move |i| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                if let Some(o) = app.menu.as_mut().map(|m| m.pick_row(i.max(0) as usize)) {
                    app.menu_outcome(o);
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_menu_option(move |i| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                if let Some(o) = app.menu.as_mut().map(|m| m.pick_option(i.max(0) as usize)) {
                    app.menu_outcome(o);
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_edit_done(move |text| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                if let Some(o) = app.menu.as_mut().map(|m| m.typed(text.as_str())) {
                    app.menu_typed = Some(text.to_string());
                    app.menu_outcome(o);
                }
            }
        });
        let a = Rc::downgrade(app);
        ui.on_view_picture(move |url| {
            if let Some(app) = a.upgrade() {
                let mut app = app.borrow_mut();
                app.activity();
                app.viewer_open(Some(url.to_string()));
            }
        });
        let a = Rc::downgrade(app);
        ui.on_close_viewer(move || {
            if let Some(app) = a.upgrade() {
                app.borrow_mut().viewer_close();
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
                    a.result(&v);
                    drop(a);
                    App::ensure_effects(app);
                    return;
                }
                let kind = v.get("type").and_then(Value::as_str).unwrap_or("").to_string();
                if kind == "capture" {
                    // Hermes asked to see the screen. Wait a frame, so what it sees is what is shown.
                    let id = v.get("id").and_then(Value::as_str).unwrap_or("").to_string();
                    drop(a);
                    let weak = Rc::downgrade(app);
                    slint::Timer::single_shot(Duration::from_millis(120), move || {
                        if let Some(app) = weak.upgrade() {
                            app.borrow_mut().capture(&id);
                        }
                    });
                    return;
                }
                if kind.starts_with("speech.") {
                    a.speech_event(&kind, &v);
                    return;
                }
                match kind.as_str() {
                    "turn.start" => a.asked.turn_started(),
                    "turn.end" => {
                        a.asked.turn_ended(Instant::now());
                        if a.view() != "chat" {
                            a.news = true;
                            a.refresh_apps();
                        }
                    }
                    _ => {}
                }
                let c = a.model.apply(&v);
                if kind == "hello" {
                    a.tell_view();
                    if let Some(id) = a.applet.as_ref().map(|t| t.id.clone()) {
                        a.op("app.open", json!({ "id": id }), Pending::AppOpen);
                        // the service is new to it
                    }
                    if crate::platform::with_frame(|_| ()).is_some() {
                        a.ops.fire("capture.able", json!({})); // a desktop window cannot picture itself
                    }
                    a.told_size = (0, 0, false);
                    a.told_widgets = Value::Null;
                    a.tell_size();
                }
                if c.attention {
                    let (now, minute) = (a.now(), a.minute());
                    let what = if kind == "prompt" { Wake::Prompt } else { Wake::Attention };
                    let s = a.sleep_settings();
                    a.sleep.hermes(now, minute, what, &s);
                    a.apply_sleep();
                    if kind == "prompt" {
                        a.bring_hermes();
                    }
                }
                c
            }
            link::Incoming::Audio(pcm) => {
                if let Some(s) = a.speech.as_mut() {
                    s.push(&pcm);
                }
                return;
            }
            link::Incoming::Closed => {
                a.hush();
                a.asked = Asked::No;
                // Whatever was waiting for an answer will not get one.
                a.waiting.clear();
                if let Some(r) = a.voice.take() {
                    r.cancel();
                }
                a.voice_start = None;
                if a.voice_ui.state != "error" {
                    a.voice_ui = VoiceUi::default();
                }
                if a.chats.is_some() {
                    a.chats_close();
                }
                if a.pad.as_ref().is_some_and(|p| !matches!(p.field, Field::Message(_))) {
                    a.pad_drop(); // whatever it asked will not be answered
                }
                a.model.disconnected()
            }
        };
        a.changed(changed);
        // The home screen is where the desk begins, once it is set up.
        if a.begin_home && a.model.connected && !matches!(a.model.state.as_str(), "" | "setup" | "signin") {
            a.begin_home = false;
            if a.model.prompt.is_none() && a.pad.is_none() {
                a.ui().set_begun(false);
                a.set_locked(true);
                let ui = a.ui().as_weak();
                slint::Timer::single_shot(Duration::from_millis(300), move || {
                    if let Some(ui) = ui.upgrade() {
                        ui.set_begun(true);
                    }
                });
            }
        }
        drop(a);
        App::ensure_effects(app);
    }

    fn changed(&mut self, c: Changed) {
        if c.settings || c.theme {
            self.apply_layout();
            self.apply_theme();
            self.apply_font();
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
        if c.widgets || c.music || c.settings || c.theme || c.apps {
            self.refresh_widgets();
        }
        if c.applet || ((c.settings || c.theme) && self.applet.is_some()) {
            self.applet_changed(c.applet);
        }
        if c.settings {
            let saved = touch::matrix(self.model.settings.get("touch_calibration"));
            if saved.is_some() {
                self.touch_matrix = saved;
            }
            if !self.model.setting_bool("read_aloud", false) {
                self.hush(); // switched off part way through a reply
            }
            let code = crate::evdev::button_code(&self.model.setting_str("button", "")).unwrap_or(0);
            self.button_code.store(code as u32, Ordering::Relaxed);
            *self.pad_codes.lock().unwrap() = crate::evdev::pad_codes(&self.model.setting_str("keypad", ""));
            self.tell_size();
            if self.chats.is_some() {
                self.refresh_chats(); // its hint follows the button's gestures
            }
        }
        if c.voice {
            self.voice_event();
        }
        if let Some(off) = c.lock {
            self.hermes_lock(off);
        }
        if c.prompt && self.model.prompt.is_some() {
            // A question or an approval needs the person: it comes before the menu, a picture, the
            // list of chats or what is being typed (which stays in the message box).
            self.overlays_close();
            if self.chats.is_some() {
                self.chats_close();
            }
        }
        if let Some(Field::Message(Some(id))) = self.pad.as_ref().map(|p| &p.field) {
            if self.model.prompt.as_ref().map(|p| &p.id) != Some(id) {
                self.pad_drop(); // that question has gone
            }
        }
        if self.setting_up {
            match self.model.state.as_str() {
                "signin" if self.pad.is_none() => {
                    self.setting_up = false;
                    self.pad_open(Field::Username, String::new());
                }
                "ready" => self.setting_up = false,
                _ => {}
            }
        }
        if self.menu.is_some() {
            if c.settings || c.theme {
                // Hermes, a file or another screen changed something: show it as it is now.
                self.op("settings.describe", json!({}), Pending::Describe);
            }
            if c.messages || c.header || c.turn {
                let actions = self.menu_actions();
                if let Some(m) = self.menu.as_mut() {
                    m.set_actions(actions);
                }
                self.refresh_menu();
            }
        }
        if c.notice {
            if let Some((text, warn, ttl)) = self.model.notice.take() {
                self.say(&text, warn, ttl);
            }
        }
        if c.messages || c.header || c.link || c.voice || c.settings || c.turn {
            self.refresh_hints();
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
        // Sizes: body, line, code, meta, small, name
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
        let moves = if self.still || self.model.setting_str("motion", "full") == "reduced" { 0.0 } else { 1.0 };
        motion.set_local(moves);
        motion.set_screen(moves);
        motion.set_tick(if light { 33 } else { 16 });
        self.tell_size();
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
        } else if let Some((accent, fill)) = accent_setting(&self.model.setting_str("accent", ""), dark) {
            // A look with no accent: the accent setting.
            p.set_accent(accent);
            p.set_accent_fill(fill);
            p.set_accent_soft(accent.with_alpha(0.16));
            p.set_on_accent(if luminance(fill) > 0.45 { c(0x000000) } else { c(0xffffff) });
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

    /// The `font` setting's family, or the screen's own: as it changes, with no restart.
    fn apply_font(&mut self) {
        let family = self.fonts.family(&self.model.setting_str("font", "")).unwrap_or_else(|| "Inter".into());
        let ui = self.ui();
        if ui.get_font_family() != family.as_str() {
            ui.set_font_family(family.into());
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

    /// Draws the state light (and the home screen's) if anything about it changed.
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

    /// How long Hermes has said nothing for, once that is long enough to wonder about.
    fn waited(&self) -> Option<Duration> {
        let turn = self.model.turn.as_ref().filter(|t| t.text.is_empty() && self.model.prompt.is_none())?;
        let (id, since) = self.turn_since.as_ref()?;
        (*id == turn.id).then(|| since.elapsed()).filter(|t| *t >= SLOW)
    }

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
        let (mut l1, mut l2) = self.model.header_lines();
        if let Some(wait) = self.waited().filter(|_| l2.is_empty()) {
            let time = format!("{}:{:02}", wait.as_secs() / 60, wait.as_secs() % 60);
            l2 = if self.controls.keyboard { format!("{time} so far. Esc to stop") } else { format!("{time} so far") };
        }
        let writing = self.model.turn.as_ref().is_some_and(|t| t.status.is_empty() && !t.text.is_empty());
        if self.speaking() && (mood == Mood::Idle || (mood == Mood::Working && writing)) {
            l1 = "Speaking".into();
            l2 = if self.controls.keyboard { "Esc to stop" } else { "" }.into();
        }
        ui.set_speaking(self.speaking() && self.touch_ready());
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
        let here = self.touch_ready() || self.controls.keyboard;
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
                "setup" if here => ("Not set up yet".into(), false),
                "signin" if here => ("Not signed in to Hermes".into(), false),
                "setup" | "signin" => ("Set this desk up first: lantern setup, over SSH".into(), true),
                _ => match &self.notice {
                    Some((text, warn, until)) if Instant::now() < *until => (text.clone(), *warn),
                    _ => (String::new(), false),
                },
            }
        };
        ui.set_link_action(
            match self.model.state.as_str() {
                _ if !self.model.connected => "",
                "offline" => "Retry",
                "setup" if here => "Set up",
                "signin" if here => "Sign in",
                _ => "",
            }
            .into(),
        );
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

    /// The height of the conversation's part of the screen, in logical pixels.
    fn chat_height(&self) -> f32 {
        let ui = self.ui();
        let m = ui.global::<Metrics>();
        let header = if self.display.layout() == "wide" { 0.0 } else { m.get_bar() };
        (self.display.height - header - m.get_hit() - 14.0).max(60.0)
    }

    /// A picture in a message: as wide as the chat at most, its own shape kept, and never taller
    /// than most of the chat's height, so a tall one leaves the words around it in view. A touch,
    /// or Enter with a keyboard, shows it whole.
    fn picture_block(&mut self, url: &str, alt: &str) -> BlockData {
        let d = self.display;
        let (mw, mh) = ((self.avail() * d.scale) as u32, ((self.chat_height() * 0.72).max(64.0) * d.scale) as u32);
        let mut out = BlockData { kind: "img".into(), plain: alt.into(), source: url.into(), ..Default::default() };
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
                let cover = self.model.music.as_ref().is_some_and(|m| m.art.as_deref() == Some(url.as_str()));
                if url == self.avatar_for {
                    let img = image_of(&p);
                    let ui = self.ui();
                    ui.set_avatar(img.clone());
                    ui.set_has_avatar(true);
                    self.avatar = Some(img);
                } else {
                    let bytes = p.rgba.len();
                    self.cache.put(&url, width, (image_of(&p), p.width, p.height), bytes);
                    if self.viewer.as_ref().is_some_and(|(pics, at)| pics.get(*at).is_some_and(|(u, _)| *u == url)) {
                        self.refresh_viewer();
                    }
                    if cover {
                        self.refresh_widgets();
                    } else {
                        self.refresh_messages();
                    }
                }
            }
            Err(e) => {
                link::log::info(&format!("picture {url}: {e}"));
                if self.model.music.as_ref().is_some_and(|m| m.art.as_deref() == Some(url.as_str())) {
                    self.art_failed = Some(url);
                    self.refresh_widgets();
                }
            }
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
            fresh: false,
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
                data.fresh = row.data.fresh;
                sync(&row.blocks, blocks);
                data.blocks = ModelRc::from(row.blocks.clone());
                if row.data != data {
                    row.data = data.clone();
                    self.messages.set_row_data(i, data);
                }
            } else {
                // One in place of another (a reply, once whole, for the one being written) is not new.
                data.fresh = self.rows.len() == i;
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
        // With only one button, a hold on an app opens it; it talks everywhere else, and always from a
        // pad, which has a key for each.
        let one_button = self.pad_down.is_none();
        if self.locked {
            let on_app = self.home.pointed && self.home.app().is_some_and(|i| i > 0);
            return Some(if one_button && on_app { Context::Sheet } else { Context::Lock });
        }
        if self.applet.is_some() {
            return Some(if one_button { Context::Sheet } else { Context::Lock });
        }
        if self.menu.is_some() || self.viewer.is_some() || self.chats.is_some() {
            return Some(Context::Sheet);
        }
        match &self.model.prompt {
            Some(p) => Some(Context::Prompt {
                id: key_of(&p.id),
                answers: if p.free_text && p.choices.is_empty() { 0 } else { p.answers().len() },
                approval: p.kind == "approval",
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
            confirm: self.button.confirming(),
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
            self.hush();
            self.asked = Asked::Sent;
            self.ops.fire("send", json!({"text": text}));
        }
    }

    pub fn fire(&mut self, op: &str, fields: Value) {
        self.ops.fire(op, fields);
    }

    // -- the home screen and widgets ---------------------------------------------------------------

    /// Shows the home screen over whatever is open, or takes it away.
    pub fn set_locked(&mut self, locked: bool) {
        if self.locked == locked {
            return;
        }
        self.locked = locked;
        self.ui().set_locked(locked);
        if locked {
            self.pad_drop(); // a message stays in its box; a password does not stay anywhere
            self.applet_close();
            self.menu_close();
            self.menu_alone = false;
            self.hush();
            self.show_home(); // with the app that was open in focus
        }
        self.tell_view();
    }

    /// What the screen is showing, as the service knows it.
    fn view(&self) -> &'static str {
        match (self.locked, self.applet.is_some()) {
            (true, _) => "lock",
            (_, true) => "app",
            _ => "chat",
        }
    }

    fn tell_view(&mut self) {
        let view = self.view();
        self.ops.fire("screen", json!({ "view": view }));
        if view == "chat" && self.news && !self.menu_alone {
            self.news = false;
            self.refresh_apps();
        }
    }

    /// Hermes, whatever else was open.
    fn bring_hermes(&mut self) {
        if self.menu_alone {
            self.menu_alone = false; // so that closing it does not go home
            self.menu_close();
        }
        let app = self.applet.is_some();
        self.applet_close();
        if self.locked {
            self.set_locked(false);
        } else if app {
            self.tell_view();
        }
    }

    /// Closes the menu, a picture shown whole and the on-screen keyboard.
    fn overlays_close(&mut self) {
        self.pad_drop();
        self.menu_close();
        self.viewer_close();
    }

    /// Hermes asked for the home screen (its `lock_screen` tool), and with `off` the screen off.
    /// Only a person ends it: nothing that arrives meanwhile does, though a prompt still shows.
    fn hermes_lock(&mut self, off: bool) {
        if let Some(r) = self.voice.take() {
            r.cancel();
            self.voice_start = None;
            self.voice_ui = VoiceUi::default();
            self.refresh_voice();
        }
        if self.chats.is_some() {
            self.chats_close();
        }
        self.overlays_close();
        self.set_locked(true);
        if off {
            self.sleep.hold_off();
            self.apply_sleep();
        }
        link::log::info(if off { "Hermes locked the screen and switched it off" } else { "Hermes locked the screen" });
    }

    fn refresh_widgets(&mut self) {
        let d = self.display;
        let mini = d.layout() == "mini";
        let portrait = d.height > d.width;
        let list_lines = if mini { 2 } else { 3 };
        let dark = self.dark();
        let widgets: Vec<WidgetData> = self
            .model
            .widgets
            .iter()
            .filter_map(|w| widget(w, list_lines, card_space(w, mini, portrait, d.width)))
            .map(|w| w.coloured(dark))
            .collect();
        let music = self.playing();
        let paged = self.model.setting_bool("widget_pages", false);
        self.ui().set_paged(paged);
        let side = cover_side(d.width, d.height, mini);
        self.ui().set_page_side(side);
        let apps = self.refresh_apps();
        if paged {
            let pages: Vec<WidgetData> =
                self.model.widgets.iter().filter_map(|w| page(w, mini, side)).map(|w| w.coloured(dark)).collect();
            self.ui().set_music(music);
            // Every page can be swiped to, so every widget shows.
            self.tell_widgets(&pages.iter().collect::<Vec<_>>());
            self.home.update(self.model.music.is_some(), pages.iter().map(|w| w.id.to_string()).collect(), apps);
            self.show_home();
            sync(&self.page_model, pages);
            return;
        }
        let taken = if music.shown { music_height(&music, mini) } else { 0.0 };
        self.ui().set_music(music);
        // What fits without a song playing: that is what Hermes can do something about.
        let fits = arrange(widgets.clone(), mini, portrait, d.height, 0.0);
        let on: Vec<&WidgetData> = fits.iter().flat_map(|r| [Some(&r.a), r.pair.then_some(&r.b)]).flatten().collect();
        self.tell_widgets(&on);
        let rows = arrange(widgets, mini, portrait, d.height, taken);
        self.ui().set_widgets(ModelRc::new(VecModel::from(rows)));
        // The clock and the cards are one page.
        self.home.update(false, vec![String::new()], apps);
        self.show_home();
    }

    // -- the home screen's apps -------------------------------------------------------------------

    /// The desk's own two apps and the owner's, on the home screen. How many there are.
    fn refresh_apps(&mut self) -> usize {
        let dark = self.dark();
        let own = |id: &str, label: &str, icon: &str| AppTile {
            id: id.into(),
            label: label.into(),
            icon: parts::icon_path(icon).unwrap_or("").into(),
            ..Default::default()
        };
        let mut tiles = vec![AppTile { face: true, news: self.news, ..own("hermes", &self.model.name(), "chat") }];
        for a in &self.model.apps {
            let text = |k: &str| a.get(k).and_then(Value::as_str).unwrap_or("");
            let (ink, has_ink) = ink_of(a, dark);
            tiles.push(AppTile { ink, has_ink, ..own(text("id"), text("title"), text("icon")) });
        }
        tiles.push(own("settings", "Settings", "sliders"));
        let n = tiles.len();
        sync(&self.tile_model, tiles);
        n
    }

    /// Puts the page that is up, and the app in focus, on the screen.
    fn show_home(&mut self) {
        let ui = self.ui();
        ui.set_page(self.home.at() as i32);
        ui.set_app_at(self.home.app().filter(|_| self.home.pointed).map_or(-1, |i| i as i32));
    }

    /// The app at a place on the home screen's page.
    fn app_under(&self, x: f32, y: f32) -> Option<usize> {
        let first = self.home.first_app()?;
        home::app_at(x, y, self.ui().get_page_side(), first, self.tile_model.row_count())
    }

    /// A tap: on an app, it opens. A widget goes to the app its file names, or to all of them.
    fn home_tapped(&mut self, x: f32, y: f32) {
        self.activity();
        if !self.locked {
            return;
        }
        if self.home.app().is_some() {
            if let Some(i) = self.app_under(x, y) {
                self.home.pointed = false; // a finger needs no ring
                self.open_tile(i);
            }
            return;
        }
        self.open_widget(false);
    }

    fn open_widget(&mut self, pointed: bool) {
        let app = self.home.widget().and_then(|id| {
            let w = self.model.widgets.iter().find(|w| w.get("id").and_then(Value::as_str) == Some(id))?;
            let app = w.get("app").and_then(Value::as_str)?;
            self.tile_model.iter().position(|t| t.id == app)
        });
        match app {
            Some(i) => self.open_tile(i),
            None => {
                self.home.show_apps(pointed);
                self.show_home();
            }
        }
    }

    /// What is in focus on the home screen: a knob's press, Enter.
    fn home_open(&mut self) {
        match self.home.app() {
            Some(i) if self.home.pointed => self.open_tile(i),
            Some(_) => {
                self.home.pointed = true;
                self.show_home();
            }
            None => self.open_widget(true),
        }
    }

    fn open_tile(&mut self, i: usize) {
        let Some(id) = self.tile_model.row_data(i).map(|t| t.id.to_string()) else { return };
        if self.home.app().is_some() {
            self.home.choose(i); // a knob goes on from the app that was opened, however it was
        }
        self.open_app(&id);
    }

    pub(crate) fn open_app(&mut self, id: &str) {
        if id == "hermes" || self.model.prompt.is_some() {
            return self.bring_hermes(); // what Hermes is waiting for comes first
        }
        if id == "settings" {
            self.menu_alone = true;
            self.menu_open();
            self.set_locked(false);
            return;
        }
        self.op("app.open", json!({ "id": id }), Pending::AppOpen);
    }

    /// The service opened a mini app, or could not.
    fn app_opened(&mut self, app: Option<&Value>, error: &str) {
        let Some(app) = app.filter(|a| a.is_object()) else {
            link::log::info(&format!("app: {error}"));
            if self.applet.is_some() {
                self.set_locked(true);
            }
            return;
        };
        match self.applet.as_mut() {
            Some(t) if app.get("id").and_then(Value::as_str) == Some(&t.id) => t.update(app),
            _ => self.applet = Some(Applet::new(app)),
        }
        self.refresh_applet();
        self.ui().set_applet_open(true);
        if self.locked {
            self.set_locked(false);
        } else {
            self.tell_view();
        }
    }

    pub fn applet_open(&self) -> bool {
        self.applet.is_some()
    }

    fn applet_close(&mut self) {
        if self.applet.take().is_some() {
            // It stays drawn as it was while the home screen comes down over it.
            self.slide = None;
            self.ui().set_applet_open(false);
            self.ops.fire("app.close", json!({}));
        }
    }

    /// The service sent the open app again.
    fn applet_changed(&mut self, sent: bool) {
        let Some(t) = self.applet.as_mut() else { return };
        if sent {
            match &self.model.applet {
                Some(app) if app.get("id").and_then(Value::as_str) == Some(&t.id) => t.update(app),
                Some(_) => return,
                None => return self.set_locked(true), // its file has gone
            }
        }
        if self.finger.told {
            self.applet_stale = true; // not from under a finger
        } else {
            self.refresh_applet();
        }
    }

    fn refresh_applet(&mut self) {
        self.applet_stale = false;
        let (d, dark, ui) = (self.display, self.dark(), self.ui());
        let Some(t) = self.applet.as_mut() else { return };
        let text = |k: &str| t.app.get(k).and_then(Value::as_str).unwrap_or("").to_string();
        let m = ui.global::<Metrics>();
        let (title, trouble) = (text("title"), text("error"));
        let note = if trouble.is_empty() { 0.0 } else { m.get_fs_meta() * 2.6 + 6.0 };
        let (width, room) = (d.width - 2.0 * m.get_gutter(), d.height - m.get_bar() - 12.0 - note);
        let made = t.app.get("parts").and_then(Value::as_array).cloned().unwrap_or_default();
        let mut big = width.min(room) / 218.0;
        let mut space = parts::Space { mini: d.layout() == "mini", width, big, tight: false, grow: 0.0 };
        let mut rows = parts::rows(&made, space);
        for smaller in [0.9, 0.8, 0.7] {
            if parts::height(&rows, space) <= room {
                break;
            }
            big = width.min(room) / 218.0 * smaller;
            space = parts::Space { big, tight: true, ..space };
            rows = parts::rows(&made, space);
        }
        // Room to spare goes to what is pressed: a finger on this panel likes a large target.
        let (spare, n) = (room - parts::height(&rows, space), parts::rows_of_controls(&rows));
        if spare > 0.0 && n > 0 {
            space = parts::Space { grow: (spare * 0.7 / n as f32).min(22.0 * big).floor(), ..space };
            rows = parts::rows(&made, space);
        }
        parts::trim(&mut rows, room, space);
        t.shown(&parts::controls(&rows));
        let (ink, has_ink) = ink_of(&t.app, dark);
        ui.set_applet_title(title.into());
        ui.set_applet_ink(ink);
        ui.set_applet_has_ink(has_ink);
        ui.set_applet_trouble(trouble.into());
        ui.set_applet_big(big);
        ui.set_applet_rows(ModelRc::new(VecModel::from(rows)));
        self.show_controls();
    }

    /// Which control has the focus, and a slider that is being moved.
    fn show_controls(&mut self) {
        let ui = self.ui();
        let Some(t) = &self.applet else { return };
        let g = ui.global::<Working>();
        g.set_focus(t.focus().map_or(-1, |n| n as i32));
        g.set_held(t.held);
        let moving = t.moving(Instant::now()).and_then(|(n, v)| t.reading(n, v).map(|r| (n, r)));
        if let Some((_, (along, says))) = &moving {
            g.set_moving_to(*along as f32);
            g.set_moving_says(says.into());
        }
        g.set_moving(moving.map_or(-1, |(n, _)| n as i32));
    }

    fn applet_does(&mut self, does: applet::Does) {
        match does {
            applet::Does::Nothing => {}
            applet::Does::Show => self.show_controls(),
            applet::Does::Close => self.set_locked(true),
            applet::Does::Press(n) => {
                self.slide_now(); // what a slider was put at goes first
                self.show_controls();
                self.applet_op(n, None);
            }
            applet::Does::Slide(n, v) => {
                self.show_controls();
                // While it moves, a few a second; where it ends always goes.
                const EVERY: Duration = Duration::from_millis(150);
                let waiting = self.slide.replace((n, v)).is_some();
                let since = self.slide_sent.elapsed();
                if since >= EVERY {
                    self.slide_now();
                } else if !waiting {
                    let me = self.me.clone();
                    Timer::single_shot(EVERY - since, move || {
                        if let Some(app) = me.upgrade() {
                            app.borrow_mut().slide_now();
                        }
                    });
                }
            }
        }
    }

    fn slide_now(&mut self) {
        if let Some((n, v)) = self.slide.take() {
            self.slide_sent = Instant::now();
            self.applet_op(n, Some(v));
        }
    }

    fn applet_op(&mut self, control: usize, value: Option<f64>) {
        let Some(t) = &self.applet else { return };
        let mut fields = json!({ "id": t.id, "rev": t.rev, "control": control });
        if let Some(v) = value {
            fields["value"] = json!(v);
        }
        self.op("app.do", fields, Pending::AppDo);
    }

    /// A step on or back, by a knob or a key: on the home screen, or in an app.
    fn step(&mut self, by: i32) {
        if self.applet.is_some() && !self.locked {
            if let Some(does) = self.applet.as_mut().map(|t| t.turn(by, Instant::now())) {
                self.applet_does(does);
            }
        } else if self.wake_home() {
            if !self.home.step(by) {
                self.bump(by);
            }
            self.show_home();
        }
    }

    /// Something was done to the home screen. False if it was off, and that only woke it.
    fn wake_home(&mut self) -> bool {
        let off = self.sleep.screen == Screen::Off;
        self.input();
        self.locked && !off
    }

    /// Back a step from where `step` and opening lead.
    fn leave(&mut self) {
        if !self.locked {
            if let Some(does) = self.applet.as_mut().map(Applet::back) {
                self.applet_does(does);
            }
        } else if self.home.app().is_some() {
            self.home.show_widgets();
            self.show_home();
        }
    }

    /// Turns the home screen's page, `by` 1 or -1. From off, it only wakes the screen.
    fn page_turn(&mut self, by: i32) {
        if self.locked && self.wake_home() {
            if !self.home.turn(by) {
                self.bump(by);
            }
            self.show_home();
        }
    }

    /// Every change is a cut from here on, so a picture taken at any moment is of a settled screen.
    pub fn hold_still(&mut self) {
        self.still = true;
        self.apply_layout();
    }

    /// The first or last page gives a little and comes back: there is nothing that way.
    fn bump(&mut self, by: i32) {
        self.ui().set_page_bump(by);
        let ui = self.ui.clone();
        Timer::single_shot(Duration::from_millis(90), move || {
            if let Some(ui) = ui.upgrade() {
                ui.set_page_bump(0);
            }
        });
    }

    /// Tells the service which widgets this screen can draw and which are showing, when that
    /// changes, so Hermes hears of one that does not fit: it never sees the home screen.
    fn tell_widgets(&mut self, on: &[&WidgetData]) {
        let ids = |cut: bool| on.iter().filter(|w| !cut || w.cut).map(|w| w.id.as_str()).collect::<Vec<_>>();
        let said = json!({"draws": WIDGET_TYPES, "shown": ids(false), "cut": ids(true)});
        if self.told_widgets != said {
            self.ops.fire("widgets.shown", said.clone());
            self.told_widgets = said;
        }
    }

    /// What is playing on Spotify, for the home screen: the artwork alone, as large as fits and in
    /// place of the widgets, or the words in a card when there is none or it would not load. The
    /// artwork is shown whole and unaltered but for its corners, as Spotify asks.
    fn playing(&mut self) -> MusicData {
        let Some(track) = self.model.music.clone() else {
            self.art_failed = None;
            return MusicData::default();
        };
        let d = self.display;
        let mini = d.layout() == "mini";
        // Words that would run past the card's share of the screen end in "…"; most fit whole.
        let (title, by) = music_columns(mini);
        let mut out = MusicData {
            shown: true,
            title: shorten(&track.title, title * 4).into(),
            by: shorten(&track.by, by * 2).into(),
            ..Default::default()
        };
        if let Some(url) = track.art.filter(|u| self.art_failed.as_ref() != Some(u)) {
            out.has_art = true;
            out.art_size = cover_side(d.width, d.height, mini);
            let side = (out.art_size * d.scale) as u32;
            if let Some((image, _, _)) = self.cache.get(&url, side) {
                out.art = image;
                out.art_loaded = true;
            } else {
                self.request(&url, side, side, false);
            }
        }
        out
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

    /// Why Hermes may not see the screen now, or None. The service has already checked that the
    /// owner allows it, that the desk is set up and that it is not locked; the screen knows the rest.
    fn capture_refusal(&self) -> Option<&'static str> {
        if self.locked {
            Some("The desk is on its home screen, which Hermes never sees.")
        } else if self.applet.is_some() || self.menu_alone {
            Some("The desk is showing one of its owner's apps.")
        } else if self.asleep() {
            Some("The desk's screen is resting.")
        } else if self.voice_busy() {
            Some("Someone is talking to the desk.")
        } else if self.pad.is_some() || !self.ui().get_draft().is_empty() || self.menu_typed.is_some() {
            Some("Someone is typing on the desk.")
        } else {
            None
        }
    }

    /// Answers the service's `capture`: a PNG of the frame on the panel, or why not.
    pub fn capture(&mut self, id: &str) {
        let answer = match self.capture_refusal() {
            Some(why) => Err(why.to_string()),
            None => crate::platform::with_frame(|f| f.png()).unwrap_or_else(|| {
                Err("This screen is a desktop window, which cannot take a picture of itself.".into())
            }),
        };
        match answer {
            Ok(png) if png.len() <= 2 * 1024 * 1024 => {
                self.ops.fire("capture.done", json!({ "id": id, "png": base64(&png) }));
            }
            Ok(_) => {
                self.ops.fire("capture.done", json!({ "id": id, "error": "The picture was too big to send." }));
            }
            Err(why) => {
                link::log::info(&format!("Hermes asked to see the screen: {why}"));
                self.ops.fire("capture.done", json!({ "id": id, "error": why }));
            }
        }
    }

    /// Someone used the screen while it was on.
    pub fn activity(&mut self) {
        let now = self.now();
        self.sleep.activity(now);
    }

    fn second(&mut self) {
        self.refresh_clock();
        let now = Instant::now();
        if self.notice.as_ref().is_some_and(|(_, _, until)| now >= *until) {
            self.notice = None;
            self.refresh_header();
        }
        match (&self.model.turn, &self.turn_since) {
            (Some(turn), Some((id, _))) if turn.id == *id => {}
            (Some(turn), _) => self.turn_since = Some((turn.id.clone(), now)),
            (None, _) => self.turn_since = None,
        }
        if self.waited().is_some() {
            self.refresh_header(); // counting
        }
        if self.voice_ui.until.is_some_and(|until| now >= until) {
            self.voice_ui = VoiceUi::default();
            self.refresh_voice();
        }
        self.voice_check(now);
        self.wake_tick(now);
        if self.calibration.as_ref().is_some_and(|c| c.since.elapsed() >= CALIBRATE_FOR) {
            self.calibration = None;
            self.refresh_calibration();
        }
        if self.speech.as_ref().is_some_and(Speech::stuck) {
            link::log::info("reading aloud: the speaker stopped taking sound");
            self.hush();
        }
        let s = self.sleep_settings();
        let busy = self.model.turn.is_some() || self.model.prompt.is_some() || self.voice_busy() || self.speaking();
        let (now, minute) = (self.now(), self.minute());
        let out = self.sleep.tick(now, minute, busy, &s);
        if out.lock && !busy && self.model.connected {
            if self.home.app().is_some() {
                self.home.show_widgets(); // at rest, it is the widgets that show
                self.show_home();
            }
            self.set_locked(true);
        }
        if self.applet.as_mut().is_some_and(|t| t.settled(Instant::now())) {
            self.show_controls();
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
        let was = ui.get_sleep_level();
        if was == screen {
            return;
        }
        ui.set_sleep_level(screen);
        if let Some(bl) = self.backlight.as_ref().filter(|_| !self.backlight_failed) {
            // Dimmed: the backlight's own levels, or (fbtft's has none) a veil with it on.
            ui.set_shade(if self.sleep.screen == Screen::Dim && !bl.dims() { 0.55 } else { 0.0 });
            let result = if self.sleep.screen == Screen::Off {
                crate::platform::set_drawing(false);
                bl.set(0.0)
            } else {
                crate::platform::set_drawing(true);
                if was == 2 {
                    // Back from off: light it once the first frame is on the panel, not before.
                    let me = self.me.clone();
                    Timer::single_shot(Duration::from_millis(150), move || {
                        if let Some(app) = me.upgrade() {
                            let a = app.borrow();
                            if let (Some(bl), false) = (&a.backlight, a.sleep.screen == Screen::Off) {
                                let _ = bl.set(a.sleep.level(&a.sleep_settings()));
                            }
                        }
                    });
                    Ok(())
                } else {
                    bl.set(level)
                }
            };
            match result {
                Ok(()) => return,
                Err(e) => {
                    link::log::info(&format!("backlight {}: {e}; drawing black instead", bl.name()));
                    self.backlight_failed = true;
                    ui.set_sleep_level(was);
                    return self.apply_sleep();
                }
            }
        }
        if self.sleep.screen != Screen::Dim && crate::platform::blank(self.sleep.screen == Screen::Off) {
            // The framebuffer switched the panel off itself.
            ui.set_shade(0.0);
            crate::platform::set_drawing(self.sleep.drawing());
            return;
        }
        // No backlight to switch: draw black (or a dim veil), then stop drawing.
        ui.set_shade(match self.sleep.screen {
            Screen::On => 0.0,
            Screen::Dim => 0.55,
            Screen::Off => 1.0,
        });
        if self.sleep.drawing() {
            crate::platform::set_drawing(true);
        } else {
            // Once the veil has come all the way down.
            Timer::single_shot(Duration::from_millis(500), || crate::platform::set_drawing(false));
        }
    }

    // -- the one button ---------------------------------------------------------------------------

    pub fn button_event(app: &Rc<RefCell<App>>, down: bool) {
        app.borrow_mut().button(down, false);
    }

    /// What the button's gestures do, from the settings (`button_press`, `button_double`,
    /// `button_hold`).
    pub fn gestures(&self) -> Gestures {
        let m = &self.model;
        Gestures::from_settings(
            &m.setting_str("button_press", "next"),
            &m.setting_str("button_double", "none"),
            &m.setting_str("button_hold", "talk"),
        )
    }

    /// The button went down or up; `keys`: it was Space or Enter, which keep their own gestures.
    fn button(&mut self, down: bool, keys: bool) {
        let gestures = if keys { Gestures::KEYS } else { self.gestures() };
        self.press(down, keys, gestures);
    }

    // -- a pad with three keys and a knob ------------------------------------------------------------

    /// A pad's key or its knob. The keys and a press of the knob go through the button's own rules,
    /// so what an approval takes is the same: a turn moves off Deny, then a whole hold allows.
    pub fn keypad(&mut self, control: Control, down: bool) {
        match control {
            Control::TurnBack | Control::TurnOn if !down => {}
            // Pressing a knob turns it a little: that must not change what the press is for.
            Control::TurnBack | Control::TurnOn if self.button_down => {}
            Control::TurnBack => self.knob(-1),
            Control::TurnOn => self.knob(1),
            _ if down => self.keypad_press(control),
            _ if self.pad_down == Some(control) => {
                self.press(false, false, Gestures::default());
                self.pad_down = None;
            }
            _ => {}
        }
        self.kick();
    }

    fn keypad_press(&mut self, control: Control) {
        if self.button_down {
            return; // one at a time
        }
        let does = match control {
            Control::Left => self.model.setting_str("keypad_left", "back"),
            Control::Middle => self.model.setting_str("keypad_middle", "home"),
            Control::Right => self.model.setting_str("keypad_right", "talk"),
            _ => "ok".into(),
        };
        if self.asleep() {
            self.input();
            return;
        }
        self.activity();
        if self.calibration.is_some() {
            if does == "back" {
                self.calibration = None;
                self.refresh_calibration();
            }
            return;
        }
        if self.pad.is_some() && !self.locked {
            if does == "back" {
                self.pad_close();
            }
            return; // the on-screen keyboard has the screen
        }
        let chat = self.context() == Some(Context::Chat);
        self.home.pointed = true;
        match does.as_str() {
            "home" => return self.home(),
            "back" if self.voice_busy() => return self.voice_cancel(),
            "back" if chat && self.speaking() => return self.hush(),
            // Nothing to stop and nowhere to go back to: the home screen is what is behind Hermes.
            "back" if chat && self.model.turn.is_none() && self.model.going_back().is_none() => {
                return self.act(Act::Home)
            }
            _ => {}
        }
        if let Some(does) = button::Does::parse(&does) {
            self.pad_down = Some(control);
            self.press(true, false, Gestures::for_control(does));
        }
    }

    /// The widgets, from anywhere; and from the widgets, the apps.
    fn home(&mut self) {
        if self.locked {
            if self.home.app().is_some() {
                self.home.show_widgets();
            } else {
                self.home.show_apps(true);
            }
            self.show_home();
        } else if self.model.prompt.is_none() && !self.voice_busy() {
            self.home.show_widgets();
            self.show_home();
            self.act(Act::Home);
        }
    }

    /// The knob, a click: the home screen's pages, a list, a choice, or the conversation.
    fn knob(&mut self, by: i32) {
        let s = self.key_screen();
        if s.locked {
            return self.step(by);
        }
        if s.asleep {
            self.input();
            return;
        }
        self.activity();
        if s.app {
            return self.step(by);
        }
        if s.voice || s.editing || self.pad.is_some() || self.calibration.is_some() {
            return;
        }
        if s.viewer {
            self.act(Act::ViewerStep(by));
        } else if s.menu {
            self.act(Act::MenuMove(by));
        } else if s.chats.is_some() {
            self.act(Act::ChatsMove(by));
        } else if s.prompt.is_some() {
            // Stops at each end, so turning back always reaches Deny.
            self.focus_to((self.button.focus() as i32 + by).max(0) as usize);
        } else {
            self.ui().invoke_nudge(by);
        }
    }

    /// The button, Space or a pad's key went down or up, doing what `gestures` say.
    fn press(&mut self, down: bool, keys: bool, gestures: Gestures) {
        let now = self.now();
        let Some(ctx) = self.context() else { return };
        let actions = if down {
            self.button_down = true;
            let waking = self.input().swallow;
            if !waking
                && gestures.hold == button::Does::Talk
                && matches!(ctx, Context::Chat | Context::Lock)
                && !self.button.second(now, ctx, keys)
            {
                // Recording starts as the button goes down, so the first word is not clipped; a
                // tap throws it away.
                self.voice_begin();
            }
            self.button.press(now, ctx, waking, gestures, keys)
        } else {
            self.button_down = false;
            let actions = self.button.release(now, ctx);
            if !actions.contains(&button::Action::TalkEnd) {
                self.voice_drop(); // not a hold to talk after all
            }
            actions
        };
        self.button_actions(actions);
        self.kick();
    }

    fn button_actions(&mut self, actions: Vec<button::Action>) {
        for action in actions {
            let away = self.locked || self.applet.is_some();
            match action {
                button::Action::Menu if away => {
                    self.voice_drop();
                    self.open_app("settings");
                }
                button::Action::Up if away => {
                    self.voice_drop();
                    self.leave();
                }
                button::Action::Next if self.locked => {
                    self.voice_drop();
                    self.home.next();
                    self.show_home();
                }
                button::Action::Pick if self.locked => {
                    self.voice_drop();
                    self.home_open();
                }
                button::Action::Next if away => {
                    if let Some(does) = self.applet.as_mut().map(|t| t.next(Instant::now())) {
                        self.applet_does(does);
                    }
                }
                button::Action::Pick if away => {
                    self.voice_drop();
                    let pad = self.pad_down.is_some();
                    if let Some(does) = self.applet.as_mut().map(|t| if pad { t.press() } else { t.choose() }) {
                        self.applet_does(does);
                    }
                }
                button::Action::Ok => {
                    self.voice_drop();
                    if self.button.keys() {
                        // Enter or Space, with nothing typed: the picture just sent, whole.
                        if self.recent_picture() {
                            self.viewer_open(None);
                        }
                    } else {
                        // The button: the menu (pictures, chats, every setting).
                        self.menu_open();
                    }
                }
                button::Action::Menu => {
                    self.voice_drop();
                    self.menu_open();
                }
                button::Action::Back => {
                    self.voice_drop();
                    if self.model.mood() == Mood::Working {
                        self.ops.fire("stop", json!({}));
                    } else if self.model.going_back().is_some() {
                        self.earlier();
                    }
                }
                button::Action::Up => {
                    if self.viewer.is_some() {
                        self.viewer_close();
                    } else if let Some(o) = self.menu.as_mut().map(Menu::back) {
                        self.menu_outcome(o);
                    } else if self.chats.is_some() {
                        self.chats_close();
                    }
                }
                button::Action::Deny => {
                    if self.model.prompt.as_ref().is_some_and(|p| p.kind == "approval") {
                        self.answer("deny");
                    }
                }
                button::Action::Confirm(_) => self.refresh_prompt(),
                button::Action::Next => {
                    if self.viewer.is_some() {
                        self.viewer_close();
                    } else if let Some(m) = self.menu.as_mut() {
                        m.next();
                        self.refresh_menu();
                    } else if let Some(c) = self.chats.as_mut() {
                        // Round the chats and "Back to the chat", once they have come.
                        if let Some(n) = c.rows.as_ref().map(Vec::len) {
                            c.at = (c.at + 1) % (n + 1);
                        }
                        self.refresh_chats();
                    }
                }
                button::Action::Pick => {
                    if self.viewer.is_some() {
                        self.viewer_close();
                    } else if let Some(o) = self.menu.as_mut().map(Menu::pick) {
                        self.menu_outcome(o);
                    } else if self.chats.is_some() {
                        self.chats_pick();
                    }
                }
                button::Action::TalkStart => {
                    self.bring_hermes();
                    self.voice_hold();
                }
                button::Action::TalkEnd => self.voice_release(),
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
        app.borrow_mut().kick();
    }

    /// Starts the effects timer if something needs it.
    fn kick(&mut self) {
        if !self.effects_needed() || (self.effects.running() && self.effects_quick == self.quick()) {
            return;
        }
        // What answers a finger (a hold filling, the voice's level) runs at the panel's rate; the
        // light breathing is slower than anyone can see it step.
        let quick = self.quick();
        let interval = Duration::from_millis(if self.display.light_motion() && !quick { 66 } else { 33 });
        self.effects_quick = quick;
        let weak = self.me.clone();
        self.effects.start(TimerMode::Repeated, interval, move || {
            if let Some(app) = weak.upgrade() {
                let keep = app.borrow_mut().effects_step();
                if !keep {
                    app.borrow().effects.stop();
                }
            }
        });
        self.effects_last = Instant::now();
    }

    fn quick(&self) -> bool {
        self.button_down || self.voice_ui.state == "listening"
    }

    fn effects_needed(&self) -> bool {
        let target = self.mood_index();
        let w = [self.mix.idle, self.mix.working, self.mix.waiting, self.mix.away];
        let fading = w[target] < 1.0 || w.iter().enumerate().any(|(i, v)| i != target && *v > 0.0);
        fading
            || self.model.mood() == Mood::Working
            || !self.pacer.done()
            || self.button_down
            || self.button.busy()
            || self.voice_ui.state == "listening"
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
        if self.button.busy() {
            let now = self.now();
            if let Some(ctx) = self.context() {
                let actions = self.button.tick(now, ctx);
                self.button_actions(actions);
            }
        }
        if self.voice.is_some() {
            self.voice_poll();
        }
        if self.voice_ui.state == "listening" {
            self.refresh_voice();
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

    // -- keys -------------------------------------------------------------------------------------

    fn key_screen(&self) -> keys::Screen {
        let prompt = self.model.prompt.as_ref();
        let free_text = prompt.is_some_and(|p| p.free_text && p.choices.is_empty());
        keys::Screen {
            asleep: self.sleep.screen != Screen::On,
            locked: self.locked,
            app: self.applet.is_some(),
            prompt: prompt.filter(|_| !free_text).map(|p| key_of(&p.id)),
            free_text,
            armed: self.armed(),
            chats: self.chats.as_ref().map(|c| c.rows.as_ref().map_or(0, Vec::len)),
            voice: self.voice_busy(),
            draft_empty: self.ui().get_draft().is_empty(),
            can_type: self.model.connected && self.model.state == "ready",
            working: self.model.turn.is_some(),
            fresh: self.model.going_back().is_some(),
            menu: self.menu.is_some(),
            editing: self.menu.as_ref().and_then(|m| m.page.as_ref()).is_some_and(|p| p.editing),
            viewer: self.viewer.is_some(),
        }
    }

    /// A key from the window (a keyboard through evdev on the desk). True if it was taken.
    pub fn key(&mut self, text: &str, mods: Mods, repeat: bool, down: bool) -> bool {
        let key = Key::from_text(text);
        if self.calibration.is_some() && !self.asleep() {
            // The targets have the screen: Esc or the button closes them, and no key does more.
            if down && matches!(key, Key::Esc | Key::Button) {
                self.calibration = None;
                self.refresh_calibration();
            }
            return true;
        }
        if self.pad.is_some() && !self.asleep() && !self.locked {
            // A real keyboard, while the one on the screen is open: it types there too.
            if down && key != Key::Modifier {
                self.activity();
                self.pad_typed(key, mods);
            }
            return true;
        }
        let screen = self.key_screen();
        if down && key == Key::Enter && !(screen.asleep || screen.locked || screen.menu) && self.sign_in_needed() {
            self.activity();
            self.link_action();
            return true;
        }
        let chat = !(screen.menu || screen.viewer || screen.voice || screen.chats.is_some() || screen.prompt.is_some());
        if down && key == Key::Esc && self.speaking() && chat && screen.draft_empty {
            self.activity();
            self.hush();
            return true;
        }
        let (acts, taken) =
            if down { self.keys.press(key, mods, repeat, &screen) } else { self.keys.release(key, &screen) };
        if down && key != Key::Modifier {
            self.activity();
        }
        for act in acts {
            self.act(act);
        }
        self.kick();
        taken
    }

    pub(crate) fn act(&mut self, act: Act) {
        match act {
            Act::Pass => {}
            Act::Wake => {
                self.input();
            }
            Act::Unlock => {
                // Whatever asks: from the home screen only, and never as it wakes the screen.
                if self.locked && !self.input().swallow {
                    self.bring_hermes();
                }
            }
            Act::Home => {
                if !self.locked && self.model.prompt.is_none() && !self.voice_busy() {
                    if self.chats.is_some() {
                        self.chats_close();
                    }
                    self.overlays_close();
                    self.set_locked(true);
                }
            }
            Act::Move(by) => self.step(by),
            Act::Open => {
                self.home.pointed |= self.home.app().is_none();
                if self.locked {
                    self.home_open();
                } else if let Some(does) = self.applet.as_mut().map(Applet::press) {
                    self.applet_does(does);
                }
            }
            Act::Leave => self.leave(),
            Act::PageNext => self.page_turn(1),
            Act::PagePrevious => self.page_turn(-1),
            Act::Stop => {
                self.ops.fire("stop", json!({}));
            }
            Act::Clear => self.ui().set_draft("".into()),
            Act::Focus(delta) => self.move_focus(delta),
            Act::FocusTo(i) => self.focus_to(i),
            Act::Answer(id) => {
                let p = self.model.prompt.as_ref().filter(|p| key_of(&p.id) == id);
                if let Some(choice) = p.and_then(|p| p.answers().get(self.button.focus()).map(|c| c.id.clone())) {
                    self.answer(&choice);
                }
            }
            Act::Deny(id) => {
                if self.model.prompt.as_ref().is_some_and(|p| key_of(&p.id) == id && p.kind == "approval") {
                    self.answer("deny");
                }
            }
            Act::ButtonDown => self.button(true, false),
            Act::ButtonUp => self.button(false, false),
            Act::SpaceDown => self.button(true, true),
            Act::SpaceUp => self.button(false, true),
            Act::Chats => self.chats_open(),
            Act::ChatsMove(d) => {
                if let Some(c) = self.chats.as_mut() {
                    // The chats, then "Back to the chat".
                    if let Some(n) = c.rows.as_ref().map(Vec::len) {
                        c.at = (c.at as i32 + d).clamp(0, n as i32) as usize;
                    }
                }
                self.refresh_chats();
            }
            Act::ChatsPick => self.chats_pick(),
            Act::ChatsClose => self.chats_close(),
            Act::NewChat => {
                self.op("chat.new", json!({"main": true}), Pending::Say);
            }
            Act::Longer => self.longer(),
            Act::Earlier => self.earlier(),
            Act::Scroll(pages) => self.ui().invoke_scroll(pages),
            Act::CancelVoice => self.voice_cancel(),
            Act::Menu => self.menu_open(),
            Act::MenuClose => self.menu_close(),
            Act::MenuMove(d) => {
                if let Some(m) = self.menu.as_mut() {
                    m.step(d);
                    self.refresh_menu();
                }
            }
            Act::MenuPick => {
                if let Some(o) = self.menu.as_mut().map(Menu::pick) {
                    self.menu_outcome(o);
                }
            }
            Act::MenuBack => {
                if let Some(o) = self.menu.as_mut().map(Menu::back) {
                    self.menu_outcome(o);
                }
            }
            Act::ViewerClose => self.viewer_close(),
            Act::ViewerStep(d) => self.viewer_step(d),
        }
    }

    fn longer(&mut self) {
        match self.model.newest_reply().map(|m| m.id.clone()) {
            Some(id) => {
                self.asked = Asked::Sent;
                self.op("expand", json!({"message_id": id}), Pending::Say);
            }
            None => self.say("There is no answer here to make longer yet.", false, 6.0),
        }
    }

    /// Stop, by touch: as Esc does, the reply being read aloud first, then Hermes.
    fn stop(&mut self) {
        self.activity();
        if self.speaking() {
            self.hush();
        } else {
            self.ops.fire("stop", json!({}));
        }
    }

    fn move_focus(&mut self, delta: i32) {
        if let Some(ctx @ Context::Prompt { answers, .. }) = self.context() {
            if answers > 0 {
                let next = (self.button.focus() as i32 + delta).rem_euclid(answers as i32) as usize;
                self.button.set_focus(ctx, next);
                self.refresh_prompt();
            }
        }
    }

    fn focus_to(&mut self, i: usize) {
        if let Some(ctx @ Context::Prompt { answers, .. }) = self.context() {
            if answers > 0 {
                self.button.set_focus(ctx, i.min(answers - 1));
                self.refresh_prompt();
            }
        }
    }

    /// What can talk to the screen, as the evdev reader finds it.
    pub fn set_controls(&mut self, controls: Controls) {
        if self.controls != controls {
            self.controls = controls;
            self.ui().set_keyboard(controls.keyboard);
            self.refresh_hints();
        }
    }

    // -- touch ------------------------------------------------------------------------------------

    /// Something happened on the touch panel. Returns what to tell the window, whose own touch
    /// areas do the rest (they call back in here, so not while the app is borrowed).
    pub fn touch(&mut self, event: touch::Event) -> Vec<slint::platform::WindowEvent> {
        use slint::platform::{PointerEventButton, WindowEvent};
        use slint::LogicalPosition;
        let button = PointerEventButton::Left;
        match event {
            touch::Event::Present(there) => {
                self.touchable = there;
                self.ui().set_touchable(there);
                self.refresh_hints();
                Vec::new()
            }
            touch::Event::Down(x, y) => {
                self.finger = Finger::default();
                // Pages stay in use while the screen rests, so the first swipe turns one.
                let resting = self.sleep.screen == Screen::Dim && self.locked;
                self.woke = self.input().swallow;
                if self.woke && !resting {
                    return Vec::new(); // it woke the screen, and does nothing else until it lifts
                }
                if let Some(c) = self.calibration.as_mut() {
                    c.sample(x, y);
                    return Vec::new();
                }
                let Some(m) = self.touch_matrix else {
                    // Nobody can say where this landed, so it can only ask for the targets.
                    if self.model.connected {
                        self.calibrate();
                    }
                    return Vec::new();
                };
                let at = self.on_screen(&m, x, y);
                self.finger = Finger { told: true, from: at, at };
                vec![WindowEvent::PointerPressed { position: LogicalPosition::new(at.0, at.1), button }]
            }
            touch::Event::Move(x, y) => {
                self.activity();
                if let Some(c) = self.calibration.as_mut() {
                    // Only a touch that landed on a target: not the one that opened the targets.
                    if c.sampling() {
                        c.sample(x, y);
                    }
                    return Vec::new();
                }
                let Some(m) = self.touch_matrix.filter(|_| self.finger.told) else { return Vec::new() };
                let at = self.on_screen(&m, x, y);
                if (at.0 - self.finger.at.0).abs() < 1.0 && (at.1 - self.finger.at.1).abs() < 1.0 {
                    return Vec::new(); // the panel's own noise
                }
                self.finger.at = at;
                if self.talk.as_ref().is_some_and(|t| t.held) && self.finger.from.1 - at.1 >= TALK_CANCEL {
                    self.talk = None;
                    self.voice_cancel();
                }
                vec![WindowEvent::PointerMoved { position: LogicalPosition::new(at.0, at.1) }]
            }
            touch::Event::Up => {
                if let Some(tap) = self.calibration.as_mut().and_then(|c| c.lifted(Instant::now())) {
                    self.calibration_tap(tap);
                }
                self.talk_up();
                let finger = std::mem::take(&mut self.finger);
                if !finger.told {
                    return Vec::new();
                }
                if self.applet_stale {
                    // What came while the finger was down, once the window has heard it lift.
                    let me = self.me.clone();
                    Timer::single_shot(Duration::from_millis(50), move || {
                        if let Some(app) = me.upgrade() {
                            app.borrow_mut().refresh_applet();
                        }
                    });
                }
                let position = LogicalPosition::new(finger.at.0, finger.at.1);
                vec![WindowEvent::PointerReleased { position, button }, WindowEvent::PointerExited]
            }
        }
    }

    /// Where a raw reading is on the screen, in logical pixels.
    fn on_screen(&self, m: &touch::Matrix, x: f64, y: f64) -> (f32, f32) {
        let (d, (x, y)) = (self.display, touch::apply(m, (x, y)));
        ((x as f32 / d.scale).clamp(0.0, d.width - 1.0), (y as f32 / d.scale).clamp(0.0, d.height - 1.0))
    }

    /// Shows the targets that line the panel up with the picture.
    fn calibrate(&mut self) {
        let d = self.display;
        let (w, h) = ((d.width * d.scale) as f64, (d.height * d.scale) as f64);
        self.calibration = Some(Calibration::new(w, h, Instant::now()));
        self.refresh_calibration();
    }

    fn calibration_tap(&mut self, tap: touch::Tap) {
        if let touch::Tap::Done(m) = tap {
            link::log::info(&format!("touch: calibrated, {m:?}"));
            self.calibration = None;
            self.touch_matrix = Some(m);
            self.op("settings.set", json!({ "changes": { "touch_calibration": m } }), Pending::Say);
            self.say("The stylus is lined up.", false, 5.0);
        }
        self.refresh_calibration();
    }

    fn refresh_calibration(&mut self) {
        let ui = self.ui();
        let scale = self.display.scale;
        if let Some(c) = &self.calibration {
            let (x, y) = c.target();
            ui.set_target_x(x as f32 / scale);
            ui.set_target_y(y as f32 / scale);
            ui.set_target_at(c.at() as i32);
            ui.set_target_again(c.again);
        }
        ui.set_calibrating(self.calibration.is_some());
        self.refresh_hints();
    }

    /// The message box was pressed with nothing typed: held, it talks.
    fn talk_down(&mut self) {
        self.activity();
        if self.talk.is_some() || self.voice_busy() || self.button_down {
            return;
        }
        let since = Instant::now();
        self.talk = Some(Talk { since, held: false });
        // Recording starts as the finger lands, so the first word is not clipped; a tap throws it
        // away.
        self.voice_begin();
        let me = self.me.clone();
        Timer::single_shot(TALK_HOLD, move || {
            let Some(app) = me.upgrade() else { return };
            let mut app = app.borrow_mut();
            if let Some(t) = app.talk.as_mut().filter(|t| t.since == since) {
                t.held = true;
                app.voice_hold();
                app.kick();
            }
        });
    }

    /// The finger lifted, wherever it was.
    pub fn talk_up(&mut self) {
        match self.talk.take() {
            Some(t) if t.held => self.voice_release(),
            Some(_) => {
                self.voice_drop();
                if self.pad_wanted() {
                    self.pad_message(); // a tap is for typing
                }
            }
            None => {}
        }
        self.kick();
    }

    /// A tap on a voice message: no voice message after all, or its error has been read.
    fn voice_tapped(&mut self) {
        self.activity();
        if self.voice_ui.state == "error" {
            self.voice_ui = VoiceUi::default();
            self.refresh_voice();
        } else if self.talk.is_none() && !self.button_down {
            self.voice_cancel();
        }
    }

    // -- typing by touch, setting up and signing in ------------------------------------------------

    /// There is a touch panel, lined up with the picture.
    fn touch_ready(&self) -> bool {
        self.touchable && self.touch_matrix.is_some()
    }

    /// Typing opens the on-screen keyboard: by touch, with no other keyboard (or always).
    fn pad_wanted(&self) -> bool {
        self.touch_ready() && (!self.controls.keyboard || self.model.setting_str("touch_keyboard", "auto") == "always")
    }

    fn pad_open(&mut self, field: Field, text: String) {
        self.pad = Some(Pad::new(field, text));
        self.refresh_pad();
    }

    /// For a message, or the answer to the question on screen, going on from what is in its box.
    fn pad_message(&mut self) {
        let prompt = self.model.prompt.as_ref();
        if self.model.state != "ready" || prompt.is_some_and(|p| !(p.free_text && p.choices.is_empty())) {
            return;
        }
        let question = prompt.map(|p| p.id.clone());
        let draft = self.ui().get_draft().to_string();
        self.pad_open(Field::Message(question), draft);
    }

    /// Gone, and what was typed with it, but for a message, which is in the message box.
    fn pad_drop(&mut self) {
        if self.pad.take().is_some() {
            self.refresh_pad();
        }
    }

    /// Closed by the person: from a setting's value, back to its page.
    fn pad_close(&mut self) {
        self.activity();
        let value = self.pad.as_ref().is_some_and(|p| p.field == Field::Value);
        self.setting_up = false;
        self.pad_drop();
        if value {
            self.act(Act::MenuBack);
        }
    }

    fn pad_key(&mut self, i: usize) {
        match self.pad.as_mut().map(|p| p.press(i)) {
            Some(pad::Pressed::Done) => self.pad_done(),
            Some(pad::Pressed::Changed) => self.pad_changed(),
            None => {}
        }
    }

    /// A key of a real keyboard, while the on-screen one is open.
    fn pad_typed(&mut self, key: Key, mods: Mods) {
        let Some(p) = self.pad.as_mut() else { return };
        match key {
            Key::Char(c) if !mods.ctrl => p.type_char(c),
            Key::Backspace => p.backspace(),
            Key::Enter if !p.busy => return self.pad_done(),
            Key::Esc | Key::Button => return self.pad_close(),
            _ => return,
        }
        self.pad_changed();
    }

    fn pad_changed(&mut self) {
        if let Some(Pad { field: Field::Message(_), text, .. }) = &self.pad {
            self.ui().set_draft(text.into());
        }
        self.refresh_pad();
    }

    /// Send, save, or the next step of signing in.
    fn pad_done(&mut self) {
        let Some(p) = self.pad.as_mut() else { return };
        let typed = p.text.trim().to_string();
        match p.field.clone() {
            Field::Message(_) => {
                if typed.is_empty() {
                    return;
                }
                if self.model.state != "ready" {
                    p.warning = "Not connected to Hermes right now.".into();
                    self.refresh_pad();
                    return;
                }
                self.pad_drop();
                self.ui().set_draft("".into());
                self.send(&typed);
            }
            Field::Value => {
                self.pad_drop();
                if let Some(o) = self.menu.as_mut().map(|m| m.typed(&typed)) {
                    self.menu_typed = Some(typed);
                    self.menu_outcome(o);
                }
            }
            Field::Address(_) => {
                if !typed.is_empty() {
                    p.busy = true;
                    p.warning.clear();
                    self.op("setup.check", json!({ "url": typed }), Pending::Address);
                    self.refresh_pad();
                }
            }
            Field::Username => {
                if !typed.is_empty() {
                    self.pad_open(Field::Password(typed), String::new());
                }
            }
            Field::Password(username) => {
                if !p.text.is_empty() {
                    p.busy = true;
                    p.warning.clear();
                    // As typed: a password may well begin or end with a space.
                    let password = p.text.clone();
                    self.op(
                        "signin",
                        json!({ "username": username, "password": password, "remember": true }),
                        Pending::SignIn,
                    );
                    self.refresh_pad();
                }
            }
        }
    }

    /// The service looked for a Hermes at the address typed.
    fn address_checked(&mut self, ok: bool, v: &Value, error: &str) {
        let Some(p) = self.pad.as_mut() else { return };
        let Field::Address(warned) = p.field.clone() else { return };
        p.busy = false;
        let url = v.get("url").and_then(Value::as_str).unwrap_or("").to_string();
        if !ok || url.is_empty() {
            p.warning = if error.is_empty() {
                "Nothing answers there. Is this desk on the same network?".into()
            } else {
                error.to_string()
            };
        } else if v.get("insecure").and_then(Value::as_bool) == Some(true) && warned.as_ref() != Some(&url) {
            p.text = url.clone();
            p.field = Field::Address(Some(url));
            p.warning = "Not encrypted, so others could read it. Next: use it anyway.".into();
        } else {
            self.setting_up = true;
            self.pad_drop();
            self.op("setup", json!({ "url": url }), Pending::Say);
            return;
        }
        self.refresh_pad();
    }

    /// The desk has no address yet, or nobody is signed in.
    fn sign_in_needed(&self) -> bool {
        self.model.connected && matches!(self.model.state.as_str(), "setup" | "signin")
    }

    /// The button beside what the connection is doing.
    fn link_action(&mut self) {
        self.activity();
        match self.model.state.as_str() {
            "setup" => self.pad_open(Field::Address(None), String::new()),
            "signin" => self.pad_open(Field::Username, String::new()),
            _ => {
                self.ops.fire("retry", json!({}));
            }
        }
    }

    fn refresh_pad(&mut self) {
        let ui = self.ui();
        let Some(p) = &self.pad else {
            ui.set_pad_open(false);
            ui.set_pad_text("".into());
            return;
        };
        let question = self.model.prompt.as_ref().map(|p| p.text.clone()).filter(|t| !t.is_empty());
        let (title, placeholder) = match &p.field {
            Field::Message(None) => (format!("Message {}", self.model.name()), "What would you like to say?"),
            Field::Message(Some(_)) => (question.unwrap_or_else(|| "Hermes asks".into()), "Your answer"),
            Field::Value => {
                let page = self.menu.as_ref().and_then(|m| m.page.as_ref());
                (page.map(|p| p.title.clone()).unwrap_or_default(), "Empty: its own")
            }
            Field::Address(_) => ("Your Hermes address".into(), "hermes.example.ts.net"),
            Field::Username => ("Sign in to Hermes".into(), "User name"),
            Field::Password(name) => (format!("Password for {name}"), "Kept here, to stay signed in"),
        };
        ui.set_pad_title(title.into());
        ui.set_pad_placeholder(placeholder.into());
        ui.set_pad_text(p.shown().into());
        ui.set_pad_warning(p.warning.clone().into());
        ui.set_pad_multi_line(matches!(p.field, Field::Message(_)));
        ui.set_pad_secret(p.secret());
        ui.set_pad_revealed(p.reveal);
        ui.set_pad_busy(p.busy);
        let keys = p.keys().into_iter().map(|k| PadKey {
            kind: match k.kind {
                pad::Kind::Char(_) => "char",
                pad::Kind::Shift => "shift",
                pad::Kind::Backspace => "back",
                pad::Kind::Letters | pad::Kind::Symbols | pad::Kind::More => "page",
                pad::Kind::Space => "space",
                pad::Kind::Done => "done",
            }
            .into(),
            lock: k.label == "⇪",
            label: k.label.into(),
            row: k.row as i32,
            x: k.x,
            w: k.w,
            on: k.on,
        });
        // The same model throughout, so a key being held is not drawn afresh under the stylus.
        let model = ui.get_pad_keys();
        match model.as_any().downcast_ref::<VecModel<PadKey>>() {
            Some(m) => sync(m, keys.collect()),
            None => ui.set_pad_keys(ModelRc::new(VecModel::from(keys.collect::<Vec<_>>()))),
        }
        ui.set_pad_open(true);
    }

    // -- operations and their results ------------------------------------------------------------

    fn op(&mut self, op: &str, fields: Value, pending: Pending) -> String {
        let req = self.ops.fire(op, fields);
        self.waiting.insert(req.clone(), pending);
        req
    }

    fn result(&mut self, v: &Value) {
        let req = v.get("req").and_then(Value::as_str).unwrap_or("");
        let ok = v.get("ok").and_then(Value::as_bool).unwrap_or(false);
        let error = v.get("error").and_then(Value::as_str).unwrap_or("").to_string();
        match self.waiting.remove(req) {
            Some(Pending::VoiceStart) => {
                self.voice_start = None;
                let id = v.get("id").and_then(Value::as_str).filter(|_| ok);
                match (self.voice.as_ref(), id) {
                    (Some(r), Some(id)) => {
                        self.voice_ui.id = id.to_string();
                        r.set_id(id);
                        if let Some(ms) = r.first_audio() {
                            link::log::info(&format!("voice: microphone open {} ms after the press", ms.as_millis()));
                        }
                    }
                    (None, Some(id)) => {
                        // Cancelled before the service answered.
                        self.ops.fire("voice.cancel", json!({ "id": id }));
                    }
                    (_, None) => {
                        if let Some(r) = self.voice.take() {
                            r.cancel();
                        }
                        self.button.cancel();
                        let why = if error.is_empty() { "Voice messages are not working right now." } else { &error };
                        self.voice_error(why);
                    }
                }
            }
            Some(Pending::Chats) => {
                let Some(c) = self.chats.as_mut() else { return }; // closed while it loaded
                if !ok {
                    self.chats_close();
                    self.say(if error.is_empty() { "The chats could not be listed." } else { &error }, true, 8.0);
                    return;
                }
                let rows: Vec<Value> = v
                    .get("sessions")
                    .and_then(Value::as_array)
                    .map(|a| a.iter().filter(|r| r.get("id").and_then(Value::as_str).is_some()).cloned().collect())
                    .unwrap_or_default();
                let open = &self.model.view.session_id;
                c.at = rows.iter().position(|r| r.get("id").and_then(Value::as_str) == Some(open)).unwrap_or(0);
                c.rows = Some(rows);
                self.refresh_chats();
            }
            Some(Pending::Describe) => {
                let Some(m) = self.menu.as_mut() else { return }; // closed while it was asked
                if ok {
                    m.describe(v);
                    self.refresh_menu();
                } else if !m.described {
                    self.say(if error.is_empty() { "The settings could not be read." } else { &error }, true, 8.0);
                }
            }
            Some(Pending::Setting(key, typed)) if !ok => {
                link::log::info(&format!("settings: {key} refused: {error}"));
                let shown = self.menu.as_mut().is_some_and(|m| m.refused(&key, &error, typed.is_some()));
                if shown {
                    self.refresh_menu();
                    if let Some(t) = typed {
                        if self.pad_wanted() {
                            self.pad_open(Field::Value, t);
                            if let Some(p) = self.pad.as_mut() {
                                p.warning = error;
                            }
                            self.refresh_pad();
                        } else {
                            self.ui().set_edit_text(t.into());
                        }
                    }
                } else {
                    self.say(&error, true, 8.0);
                }
            }
            Some(Pending::Setting(..)) => {}
            Some(Pending::Address) => self.address_checked(ok, v, &error),
            Some(Pending::SignIn) => {
                if ok {
                    self.pad_drop();
                } else if let Some(p) = self.pad.as_mut().filter(|p| p.secret()) {
                    p.busy = false;
                    p.warning = if error.is_empty() { "Hermes did not accept that.".into() } else { error };
                    self.refresh_pad();
                } else {
                    self.say(&error, true, 8.0);
                }
            }
            Some(Pending::AppOpen) => self.app_opened(v.get("app").filter(|_| ok), &error),
            Some(Pending::AppDo) => {
                if ok && v.get("open").and_then(Value::as_str) == Some("hermes") {
                    self.asked = Asked::Sent;
                    self.bring_hermes();
                } else if !ok && self.applet.is_some() {
                    self.ui().set_applet_trouble(error.into());
                }
            }
            Some(Pending::Say) | None => {
                if !ok && !req.is_empty() && !error.is_empty() {
                    self.say(&error, true, 8.0);
                }
            }
        }
    }

    /// A short message in the status line for a while.
    fn say(&mut self, text: &str, warn: bool, ttl: f64) {
        if text.is_empty() {
            return;
        }
        self.notice = Some((text.to_string(), warn, Instant::now() + Duration::from_secs_f64(ttl)));
        self.refresh_header();
    }

    /// How much of a reply this screen shows at once, so Hermes can fit its short answers to it.
    fn tell_size(&mut self) {
        if !self.model.connected {
            return;
        }
        let ui = self.ui();
        let m = ui.global::<Metrics>();
        let cols = (self.avail() / (m.get_fs_body() * 0.5)).floor() as i32;
        let header = if self.display.layout() == "wide" { 0.0 } else { m.get_bar() };
        let rows = ((self.display.height - header - m.get_hit() - 14.0) / m.get_lh_body()).floor() as i32;
        let size = (cols.clamp(8, 200), rows.clamp(2, 100), !self.speaker.is_empty());
        if size != self.told_size {
            self.told_size = size;
            self.ops.fire("screen.size", json!({"cols": size.0, "rows": size.1, "speaks": size.2}));
        }
    }

    // -- the menu and its settings ------------------------------------------------------------------

    /// What the menu offers to do, above the settings.
    fn menu_actions(&mut self) -> Vec<(MenuDo, String)> {
        if self.menu_alone {
            // Opened from the home screen, it is the desk's settings and nothing of Hermes's.
            let mut out = vec![(MenuDo::Back, "Home screen".to_string())];
            if self.touchable {
                out.push((MenuDo::Calibrate, "Line up the stylus".into()));
            }
            return out;
        }
        let mut out = vec![(MenuDo::Back, "Back to the chat".to_string())];
        if !self.pictures().is_empty() {
            out.push((MenuDo::Picture, "See the picture".into()));
        }
        if self.model.going_back().is_some() {
            out.push((MenuDo::Earlier, "Back to the earlier chat".into()));
        }
        if self.model.newest_reply().is_some() && self.model.turn.is_none() {
            out.push((MenuDo::Longer, "Longer answer".into()));
        }
        out.push((MenuDo::Chats, "Earlier chats".into()));
        out.push((MenuDo::NewChat, "New chat".into()));
        out.push((MenuDo::Lock, "Home screen".into()));
        if self.touchable {
            out.push((MenuDo::Calibrate, "Line up the stylus".into()));
        }
        out
    }

    /// For the screenshot tour: the menu has its settings, and the focus is on `key`'s row.
    pub(crate) fn menu_at_setting(&mut self, key: &str) -> bool {
        let found = self.menu.as_mut().is_some_and(|m| m.described && m.focus_setting(key));
        if found {
            self.refresh_menu();
        }
        found
    }

    pub(crate) fn menu_described(&self) -> bool {
        self.menu.as_ref().is_some_and(|m| m.described)
    }

    pub(crate) fn menu_page_open(&self) -> bool {
        self.menu.as_ref().is_some_and(|m| m.page.is_some())
    }

    /// A picture is shown whole, and has been drawn.
    pub(crate) fn viewer_shown(&self) -> bool {
        self.viewer.is_some() && self.ui().get_viewer_loaded()
    }

    fn menu_open(&mut self) {
        if self.model.prompt.is_some() {
            return; // a question or an approval first
        }
        if self.chats.is_some() {
            self.chats_close();
        }
        self.viewer_close();
        self.pad_drop();
        let actions = self.menu_actions();
        self.menu = Some(Menu::new(actions, self.controls.keyboard || self.pad_wanted()));
        self.op("settings.describe", json!({}), Pending::Describe);
        self.ui().set_menu_alone(self.menu_alone);
        self.refresh_menu();
    }

    fn menu_close(&mut self) {
        if self.menu.take().is_some() {
            self.refresh_menu();
            if std::mem::take(&mut self.menu_alone) {
                self.set_locked(true);
            }
        }
    }

    /// What a choice in the menu asked for.
    fn menu_outcome(&mut self, o: MenuOutcome) {
        match o {
            MenuOutcome::Nothing => {}
            MenuOutcome::Close => self.menu_close(),
            MenuOutcome::Do(d) => {
                self.menu_close();
                match d {
                    MenuDo::Back => {}
                    MenuDo::Picture => self.viewer_open(None),
                    MenuDo::Earlier => self.earlier(),
                    MenuDo::Chats => self.chats_open(),
                    MenuDo::NewChat => {
                        self.op("chat.new", json!({"main": true}), Pending::Say);
                    }
                    MenuDo::Longer => self.longer(),
                    MenuDo::Lock => self.set_locked(true),
                    MenuDo::Calibrate => self.calibrate(),
                }
            }
            MenuOutcome::Set(key, value) => {
                link::log::info(&format!("settings: {key} changed on the screen"));
                let typed = self.menu_typed.take();
                self.op("settings.set", json!({ "changes": { key.clone(): value } }), Pending::Setting(key, typed));
            }
            MenuOutcome::Reset(key) => {
                link::log::info(&format!("settings: {key} back to its default"));
                // Refused (it would leave the button stuck): its page again, saying why.
                self.op("settings.reset", json!({ "keys": [key.clone()] }), Pending::Setting(key, None));
            }
            MenuOutcome::ResetAll => {
                link::log::info("settings: every one back to its default");
                self.op("settings.reset", json!({ "all": true }), Pending::Say);
                self.say("Every setting is back as the desk came.", false, 6.0);
            }
            MenuOutcome::Type(text) if self.pad_wanted() => self.pad_open(Field::Value, text),
            MenuOutcome::Type(text) => self.ui().set_edit_text(text.into()),
        }
        self.refresh_menu();
    }

    fn refresh_menu(&mut self) {
        let ui = self.ui();
        let Some(m) = &self.menu else {
            // Its rows stay as they were while it fades away.
            ui.set_menu_open(false);
            ui.set_menu_editing(false);
            return;
        };
        let rows: Vec<MenuRow> = m
            .rows
            .iter()
            .map(|r| match r {
                MenuItem::Head(h) => MenuRow { kind: "head".into(), label: h.clone().into(), ..Default::default() },
                MenuItem::Do(_, label) => {
                    MenuRow { kind: "act".into(), label: label.clone().into(), ..Default::default() }
                }
                MenuItem::Setting(s) => {
                    let (label, value, changed, fixed) = crate::menu::row_parts(s);
                    MenuRow { kind: "setting".into(), label: label.into(), value: value.into(), changed, fixed }
                }
                MenuItem::RestoreAll => {
                    MenuRow { kind: "all".into(), label: "Restore all defaults".into(), ..Default::default() }
                }
            })
            .collect();
        sync(&self.menu_model, rows);
        ui.set_menu_at(m.at as i32);
        ui.set_menu_loading(!m.described);
        ui.set_menu_detail(m.page.is_some());
        let (keyboard, button) = (self.controls.keyboard, self.controls.button);
        let hint = match (&m.page, keyboard) {
            (Some(p), true) if p.editing => "Enter saves. Esc: back".to_string(),
            (Some(_), true) => "Esc: back".to_string(),
            (None, true) => "Esc closes".to_string(),
            _ if self.controls.pad => "Turn, then press".to_string(),
            _ if button => self.gestures().list_hint("choose"),
            _ => String::new(),
        };
        ui.set_menu_hint(hint.into());
        match &m.page {
            Some(p) => {
                ui.set_detail_title(p.title.clone().into());
                ui.set_detail_about(p.about.clone().into());
                ui.set_detail_note(p.note.clone().into());
                ui.set_detail_warning(p.warning.clone().into());
                let options: Vec<MenuOption> = p
                    .options
                    .iter()
                    .map(|(o, label, note)| MenuOption {
                        kind: match o {
                            MenuOpt::Back => "back",
                            MenuOpt::Choice(_) => "choice",
                            MenuOpt::Default => "default",
                            MenuOpt::Type => "type",
                            MenuOpt::Cancel => "cancel",
                            MenuOpt::ConfirmAll => "danger",
                        }
                        .into(),
                        label: label.clone().into(),
                        note: note.clone().into(),
                    })
                    .collect();
                sync(&self.option_model, options);
                ui.set_detail_at(p.at as i32);
                ui.set_menu_editing(p.editing);
            }
            None => ui.set_menu_editing(false),
        }
        ui.set_menu_open(true);
    }

    // -- pictures, whole ----------------------------------------------------------------------------

    /// Every picture in the open chat, oldest first: its address and its description.
    fn pictures(&mut self) -> Vec<(String, String)> {
        let messages = self.model.view.messages.clone();
        let mut out = Vec::new();
        for m in &messages {
            for b in self.blocks_for(&m.id, &m.text) {
                if let Block::Image { url, alt } = b {
                    out.push((url, alt));
                }
            }
            for media in m.media.iter().filter(|x| x.kind == "image") {
                out.push((media.url.clone(), media.name.clone()));
            }
        }
        out
    }

    /// A picture among the last few messages, which Enter shows whole.
    fn recent_picture(&mut self) -> bool {
        let messages = self.model.view.messages.clone();
        messages.iter().rev().take(3).any(|m| {
            m.media.iter().any(|x| x.kind == "image")
                || self.blocks_for(&m.id, &m.text).iter().any(|b| matches!(b, Block::Image { .. }))
        })
    }

    /// Shows `url` whole (or the newest picture), over everything but the home screen.
    pub(crate) fn viewer_open(&mut self, url: Option<String>) {
        let pictures = self.pictures();
        if pictures.is_empty() {
            return;
        }
        let at = url.and_then(|u| pictures.iter().rposition(|(p, _)| *p == u)).unwrap_or(pictures.len() - 1);
        self.menu_close();
        self.pad_drop();
        self.viewer = Some((pictures, at));
        self.refresh_viewer();
    }

    fn viewer_close(&mut self) {
        if self.viewer.take().is_some() {
            self.refresh_viewer();
        }
    }

    fn viewer_step(&mut self, delta: i32) {
        if let Some((pictures, at)) = self.viewer.as_mut() {
            *at = (*at as i32 + delta).clamp(0, pictures.len() as i32 - 1) as usize;
            self.refresh_viewer();
        }
    }

    fn refresh_viewer(&mut self) {
        let ui = self.ui();
        let Some((pictures, at)) = self.viewer.clone() else {
            ui.set_viewer_open(false);
            // The picture goes once it has faded away, unless another is up by then.
            let ui = ui.as_weak();
            Timer::single_shot(Duration::from_millis(400), move || {
                if let Some(ui) = ui.upgrade().filter(|ui| !ui.get_viewer_open()) {
                    ui.set_viewer_image(Image::default());
                }
            });
            return;
        };
        let Some((url, alt)) = pictures.get(at).cloned() else { return };
        let d = self.display;
        // The whole screen, its shape kept, at most twice its own size.
        let (w, h) = ((d.width * d.scale) as u32, (d.height * d.scale) as u32);
        match self.cache.get(&url, w) {
            Some((image, pw, ph)) => {
                ui.set_viewer_image(image);
                ui.set_viewer_width(pw as f32 / d.scale);
                ui.set_viewer_height(ph as f32 / d.scale);
                ui.set_viewer_loaded(true);
            }
            None => {
                ui.set_viewer_loaded(false);
                self.request(&url, w, h, false);
            }
        }
        ui.set_viewer_steps(self.touch_ready() && pictures.len() > 1);
        let count = if pictures.len() > 1 { format!("{} of {}", at + 1, pictures.len()) } else { String::new() };
        let keys = if self.controls.keyboard {
            if pictures.len() > 1 {
                "← → · Esc"
            } else {
                "Esc closes"
            }
        } else if self.controls.button {
            "Press to close"
        } else {
            ""
        };
        let hint = [count.as_str(), keys].iter().filter(|s| !s.is_empty()).copied().collect::<Vec<_>>().join("  ");
        ui.set_viewer_caption(alt.into());
        ui.set_viewer_hint(hint.into());
        ui.set_viewer_open(true);
    }

    // -- chats --------------------------------------------------------------------------------------

    fn chats_open(&mut self) {
        self.pad_drop();
        let profile = self.model.view.profile.clone();
        self.chats = Some(ChatsList { rows: None, at: 0 });
        let main = !self.model.setting_bool("conversations", false);
        self.op("sessions.list", json!({"profile": profile, "main": main, "limit": 20}), Pending::Chats);
        self.refresh_chats();
    }

    fn chats_pick(&mut self) {
        let Some(c) = self.chats.take() else { return };
        let Some(rows) = c.rows.as_ref() else {
            self.chats = Some(c); // still loading
            return;
        };
        let Some(row) = rows.get(c.at).cloned() else {
            self.refresh_chats(); // "Back to the chat"
            return;
        };
        let mut fields = json!({"profile": self.model.view.profile.clone()});
        if row.get("is_main").and_then(Value::as_bool) != Some(true) {
            fields["session_id"] = row.get("id").cloned().unwrap_or(Value::Null);
        }
        link::log::info("opening an earlier chat from the list");
        self.op("chat.open", fields, Pending::Say);
        self.refresh_chats();
    }

    pub fn chats_close(&mut self) {
        self.chats = None;
        self.refresh_chats();
    }

    fn refresh_chats(&mut self) {
        let ui = self.ui();
        ui.set_chats_open(self.chats.is_some());
        let Some(c) = &self.chats else {
            return;
        };
        ui.set_chats_loading(c.rows.is_none());
        let hint = if self.controls.keyboard {
            "Esc closes".to_string()
        } else if self.controls.pad {
            "Turn, then press".to_string()
        } else if self.controls.button {
            self.gestures().list_hint("open")
        } else {
            String::new()
        };
        ui.set_chats_hint(hint.into());
        let now = chrono::Utc::now().timestamp() as f64;
        let rows: Vec<ChatRow> = c
            .rows
            .iter()
            .flatten()
            .map(|r| {
                let s = |k: &str| r.get(k).and_then(Value::as_str).unwrap_or("").to_string();
                let when = r.get("last_active").and_then(Value::as_f64).map(|ts| ago(ts, now)).unwrap_or_default();
                let preview = [s("preview"), s("title")].into_iter().find(|p| !p.is_empty());
                ChatRow {
                    title: if when.is_empty() { "Not used yet".into() } else { capitalise(&when).into() },
                    preview: preview.unwrap_or_else(|| "Nothing said yet".into()).into(),
                    current: s("id") == self.model.view.session_id,
                }
            })
            .collect();
        sync(&self.chat_model, rows);
        ui.set_chats_at(c.at as i32);
    }

    fn earlier(&mut self) {
        let Some(e) = self.model.going_back() else { return };
        let fields = json!({"profile": self.model.view.profile.clone(), "session_id": e.session_id.clone()});
        link::log::info("back to the earlier chat");
        self.op("chat.open", fields, Pending::Say);
    }

    /// What the empty chat says, by what can talk to the screen.
    fn refresh_hints(&mut self) {
        self.refresh_header(); // its buttons are for a touch or a keyboard
        let ui = self.ui();
        let talk = self.model.voice_available;
        let c = self.controls;
        let (touch, pad) = (self.touch_ready(), self.pad_wanted());
        let narrow = self.display.width < 300.0;
        ui.set_tappable(pad);
        ui.set_closable(touch);
        ui.set_talkable(talk && touch);
        ui.set_message_hint(
            match (talk && touch, pad) {
                (true, true) if narrow => "Hold: talk. Tap: type",
                (true, true) => "Hold to talk, tap to type",
                (true, false) => "Type, or hold here to talk",
                (false, true) => "Tap here to type",
                _ => "Message Hermes",
            }
            .into(),
        );
        ui.set_home_hint(
            match (touch, c.pad, c.button) {
                (true, ..) => "Swipe for your apps",
                (_, true, _) => "Turn the knob for your apps",
                (_, _, true) => "Press the button for your apps",
                _ => "Your apps are to the right",
            }
            .into(),
        );
        let phrase = self.wake_word.as_ref().filter(|_| talk).map(wake::Settings::phrase);
        ui.set_wake_phrase(phrase.clone().unwrap_or_default().into());
        if let Some(e) = self.model.going_back() {
            let hint = if c.keyboard {
                "Type to start it. ← goes back to the earlier chat, and Ctrl+O lists them all.".to_string()
            } else if touch {
                "The next message starts it. Tap the earlier one to go back to it.".to_string()
            } else if c.button {
                self.gestures().chat_hint(talk, true)
            } else {
                "The next message starts it.".to_string()
            };
            let when = e.last_active.map(|ts| ago(ts, chrono::Utc::now().timestamp() as f64)).unwrap_or_default();
            let preview = if e.preview.is_empty() { e.title.clone() } else { e.preview.clone() };
            ui.set_empty_title("New chat".into());
            ui.set_empty_text(hint.into());
            ui.set_earlier_title(if when.is_empty() {
                "Earlier chat".into()
            } else {
                format!("Earlier chat, {when}").into()
            });
            ui.set_earlier_text(preview.into());
            return;
        }
        let hint = match (c.keyboard, c.button, talk) {
            (true, _, true) if phrase.is_some() => format!("Say \"{}\", or type.", phrase.unwrap_or_default()),
            _ if self.sign_in_needed() => String::new(),
            _ if phrase.is_some() => format!("Say \"{}\" to talk.", phrase.unwrap_or_default()),
            (true, _, true) => "Type, or hold Space to talk.".to_string(),
            (true, _, false) => "Type a message to Hermes.".to_string(),
            (false, true, _) => self.gestures().chat_hint(talk, false),
            _ if self.touchable && !touch => "Touch the screen to line up the stylus.".to_string(),
            _ if touch && talk => "Hold the bar below to talk, or tap it to type.".to_string(),
            _ if touch => "Tap the bar below to type.".to_string(),
            _ => "Type, or hold the button to talk.".to_string(),
        };
        ui.set_empty_title(self.model.name().into());
        ui.set_empty_text(hint.into());
        ui.set_earlier_title("".into());
        ui.set_earlier_text("".into());
    }

    // -- voice messages -------------------------------------------------------------------------------

    fn voice_busy(&self) -> bool {
        self.voice.is_some() || matches!(self.voice_ui.state.as_str(), "listening" | "transcribing")
    }

    fn mic(&self) -> Option<String> {
        voice::find(&self.model.setting_str("mic", ""), &self.asound)
    }

    /// The question from Hermes on screen, which a voice message answers. Never an approval: a
    /// voice does not say who is speaking, so those take a touch or a key (the service refuses too).
    fn question(&self) -> Option<String> {
        self.model.prompt.as_ref().filter(|p| p.kind == "clarify").map(|p| p.id.clone())
    }

    /// Why a hold cannot be a voice message now, or None.
    /// Talking over a reply being read out stops it, so one still being written is no reason.
    fn cannot_talk(&self) -> Option<String> {
        if !self.model.connected || matches!(self.model.state.as_str(), "offline" | "connecting") {
            return Some("Reconnecting to Hermes. Try again in a moment.".into());
        }
        if self.model.state != "ready" {
            return Some("Not connected to Hermes right now.".into());
        }
        if !self.model.voice_available {
            return Some(if self.model.voice_error.is_empty() {
                "Voice messages are not set up.".into()
            } else {
                self.model.voice_error.clone()
            });
        }
        if self.model.prompt.is_some() && self.question().is_none() {
            return Some("Can't approve by voice. Hold Allow once instead.".into());
        }
        if self.model.turn.is_some() && !self.interrupting && self.question().is_none() {
            return Some("Hermes is answering. Wait for it, or stop it first.".into());
        }
        if self.mic().is_none() {
            return Some("No microphone found. Is it plugged in?".into());
        }
        None
    }

    fn voice_begin(&mut self) {
        self.interrupting = self.talking_over();
        self.hush();
        if self.voice.is_some() || self.cannot_talk().is_some() {
            return;
        }
        let Some(device) = self.mic() else { return };
        let changed = || {
            let _ = slint::invoke_from_event_loop(|| crate::with_app(|app| app.borrow_mut().voice_poll()));
        };
        if let Some(listener) = &self.wake {
            // The microphone is already open.
            self.voice = Some(listener.lend(self.ops.sender(), changed));
            return;
        }
        match Recording::start(&device, self.ops.sender(), changed) {
            Ok(r) => self.voice = Some(r),
            Err(e) => self.voice_error(&e),
        }
    }

    fn voice_hold(&mut self) {
        if self.voice_ui.hands_free && self.voice_ui.state == "listening" {
            return; // the wake word began this one: letting go sends it
        }
        if let Some(why) = self.cannot_talk() {
            self.voice_drop();
            self.voice_error(&why);
            return;
        }
        self.pad_drop(); // the voice message shows where it was
        let Some(r) = &self.voice else { return };
        r.hold();
        self.voice_ui = VoiceUi { state: "listening".into(), since: Some(Instant::now()), ..Default::default() };
        let fields =
            self.question().map_or_else(|| json!({ "interrupt": self.interrupting }), |id| json!({ "answer": id }));
        self.voice_start = Some(self.op("voice.start", fields, Pending::VoiceStart));
        self.refresh_voice();
    }

    // -- reading replies aloud ----------------------------------------------------------------------

    fn talking_over(&self) -> bool {
        self.speaking() && self.model.prompt.is_none()
    }

    fn speaking(&self) -> bool {
        self.speech.is_some() || self.clip.is_some()
    }

    /// Stops reading aloud, here and in the service.
    fn hush(&mut self) {
        if self.speaking() {
            (self.speech, self.clip) = (None, None);
            self.ops.fire("speak.stop", json!({}));
            self.refresh_header();
        }
    }

    fn speech_event(&mut self, kind: &str, v: &Value) {
        let text = |k: &str| v.get(k).and_then(Value::as_str).unwrap_or("").to_string();
        let id = text("id");
        match kind {
            "speech.start" | "speech.clip" => {
                if self.speaker.is_empty() || (self.speaking() && self.clip.as_ref() == Some(&id)) {
                    return;
                }
                let asked = self.asked.take(Instant::now());
                if !asked || self.locked || self.asleep() || self.voice_busy() {
                    // Not for the room: the phone's or a routine's, or nobody is at the chat, or
                    // someone is talking.
                    if self.model.setting_bool("read_aloud", false) {
                        self.ops.fire("speak.stop", json!({}));
                    }
                    return;
                }
                if kind == "speech.start" {
                    let rate = v.get("sample_rate").and_then(Value::as_u64).unwrap_or(24_000);
                    self.speech_start(&id, rate.clamp(8_000, 48_000) as u32);
                } else {
                    let (fetch, url) = (self.fetch.clone(), text("url"));
                    self.clip = Some(id.clone());
                    std::thread::spawn(move || {
                        let sound = fetch(&url).and_then(speech::decode);
                        let _ = slint::invoke_from_event_loop(move || {
                            crate::with_app(|app| app.borrow_mut().speech_clip(&id, sound))
                        });
                    });
                }
                self.refresh_header();
            }
            "speech.end" if self.speech.as_ref().is_some_and(|s| s.id == id) => {
                if text("reason") == "done" {
                    if let Some(s) = self.speech.as_mut() {
                        s.finish();
                    }
                    return;
                }
                self.speech = None;
                self.refresh_header();
                self.say(&text("error"), true, 8.0);
            }
            _ => {}
        }
    }

    fn speech_start(&mut self, id: &str, rate: u32) {
        self.speech = None; // the last one stops before this one starts
        let volume = self.model.setting_f64("speech_volume", 0.8);
        let speed = self.model.setting_f64("speech_speed", 1.0);
        let over = id.to_string();
        let tell = move |ended| {
            let _ = slint::invoke_from_event_loop(move || {
                crate::with_app(|app| app.borrow_mut().speech_over(&over, ended))
            });
        };
        match Speech::start(&["aplay"], &self.speaker, id, rate, volume, speed, tell) {
            Ok(s) => self.speech = Some(s),
            Err(why) => self.say(&why, true, 8.0),
        }
    }

    /// A clip has come, unless it was stopped meanwhile.
    fn speech_clip(&mut self, id: &str, sound: Result<(u32, Vec<u8>), String>) {
        if self.clip.as_deref() != Some(id) {
            return;
        }
        self.clip = None;
        match sound {
            Ok((rate, pcm)) => {
                self.speech_start(id, rate);
                if let Some(s) = self.speech.as_mut() {
                    s.push(&pcm);
                    s.finish();
                }
            }
            Err(why) => {
                link::log::info(&format!("reading aloud: {why}"));
                self.say("Hermes's voice came in a form this desk can't play.", true, 8.0);
            }
        }
        self.refresh_header();
    }

    fn speech_over(&mut self, id: &str, ended: speech::Ended) {
        if self.speech.as_ref().is_none_or(|s| s.id != id) {
            return;
        }
        self.speech = None;
        self.activity(); // the clock's wait begins now
        if let Err(why) = ended {
            link::log::info(&format!("reading aloud: aplay could not play on \"{}\"", self.speaker));
            self.ops.fire("speak.stop", json!({}));
            self.say(&why, true, 8.0);
        }
        self.refresh_header();
    }

    /// Once a second: nothing about one voice message may keep the next from starting. A recording
    /// that has ended is let go (the wake word's end quietly, on the listener's thread), and one
    /// whose end never came is given up.
    fn voice_check(&mut self, now: Instant) {
        self.voice_poll();
        let after = |s: u64| self.voice_ui.since.is_some_and(|t| now.duration_since(t) > Duration::from_secs(s));
        if self.voice_ui.state == "listening" && self.voice_ui.hands_free && after(40) {
            link::log::info("voice: the microphone went quiet part way; opening it again");
            self.voice_cancel();
            self.wake = None;
            self.voice_error("The microphone stopped. Try again.");
        } else if self.voice_ui.state == "transcribing" && after(60) {
            link::log::info("voice: no answer about the last message for a minute; given up");
            self.voice_cancel();
            self.voice_error("That took too long. Try again.");
        }
    }

    // -- the wake word ----------------------------------------------------------------------------

    /// Once a second: follows `wake_word` in settings.toml (only the file has it, so nothing that
    /// speaks the local API can open the microphone), and opens or closes the microphone.
    fn wake_tick(&mut self, now: Instant) {
        let path = crate::config::path();
        let changed = std::fs::metadata(&path).and_then(|m| m.modified()).ok();
        if changed != self.wake_file {
            self.wake_file = changed;
            let file = crate::config::load(&path);
            self.speaker = crate::config::string(&file, "speaker");
            if self.speaker.is_empty() {
                self.hush();
            }
            self.tell_size();
            let settings = wake::Settings::read(&file);
            if settings != self.wake_word {
                self.wake_word = settings;
                self.wake_retry = None;
                if !self.voice_busy() {
                    self.wake = None;
                }
                self.refresh_hints();
            }
        }
        if self.voice_busy() {
            return; // it may be using the microphone
        }
        let s = self.sleep_settings();
        let kept_dark = s.off_during_quiet && sleep::in_quiet(s.quiet, self.minute());
        let device = self.mic().filter(|_| {
            // While Hermes is away too, so that the phrase still gets an answer: why it can't talk.
            let set_up = matches!(self.model.state.as_str(), "ready" | "offline" | "connecting");
            self.model.connected && set_up && self.model.voice_available && !kept_dark
        });
        let (Some(settings), Some(device)) = (&self.wake_word, device) else {
            self.wake = None;
            return;
        };
        if self.wake.is_some() || self.wake_retry.is_some_and(|at| now < at) {
            return;
        }
        let tell = |event| {
            let _ = slint::invoke_from_event_loop(move || crate::with_app(|app| app.borrow_mut().wake_event(event)));
        };
        match Listener::start(&["arecord"], settings.clone(), &device, self.ops.sender(), tell) {
            Ok(l) => self.wake = Some(l),
            Err(why) => self.wake_failed(&why),
        }
    }

    fn wake_failed(&mut self, why: &str) {
        link::log::info(&format!("wake word: {why}. Trying again in half a minute"));
        self.wake = None;
        self.wake_retry = Some(Instant::now() + Duration::from_secs(30));
    }

    fn wake_event(&mut self, event: wake::Event) {
        match event {
            wake::Event::Heard(recording) => self.wake_heard(recording),
            wake::Event::Ended(end) => {
                if self.voice_ui.hands_free && self.voice_ui.state == "listening" {
                    match end {
                        wake::End::Said => self.voice_release(),
                        wake::End::Nothing => self.voice_cancel(),
                    }
                }
            }
            wake::Event::Failed(why) => {
                if self.voice_ui.hands_free {
                    self.voice_release(); // what was heard before the microphone went
                }
                self.wake_failed(&why);
            }
        }
    }

    /// Someone said the wake word: a voice message, as if a key were held, or the answer to a
    /// question from Hermes. It opens the clock, as any key does. It never answers an approval,
    /// and whenever it can't be used the screen says why.
    fn wake_heard(&mut self, recording: Recording) {
        self.voice_poll();
        if self.voice_busy() {
            // The screen already shows what it is doing.
            link::log::info(&format!("wake word: ignored, still {} the last message", self.voice_ui.state));
            recording.cancel();
            return;
        }
        if self.speaking() && self.wake_word.as_ref().is_some_and(|w| w.said_in(&self.model.latest_reply())) {
            // The reply itself says the word, so this may be the desk's own voice.
            link::log::info("wake word: ignored, as the reply being read out says it");
            recording.cancel();
            return;
        }
        self.input();
        if self.chats.is_some() {
            self.chats_close();
        }
        self.overlays_close();
        self.bring_hermes();
        // Hermes may be a long time coming to its first words: its owner need not wait for them.
        self.interrupting = self.talking_over() || (self.model.turn.is_some() && self.model.prompt.is_none());
        self.hush();
        if let Some(why) = self.cannot_talk() {
            link::log::info(&format!("wake word: not used. {why}"));
            recording.cancel();
            self.voice_error(&why);
            self.kick();
            return;
        }
        self.voice = Some(recording);
        self.voice_hold();
        self.voice_ui.hands_free = true;
        self.refresh_voice();
        self.kick();
    }

    fn voice_release(&mut self) {
        let Some(r) = &self.voice else { return };
        if r.phase() == Phase::Holding {
            r.release();
            self.asked = Asked::Sent;
            self.voice_ui.state = "transcribing".into();
            self.voice_ui.since = Some(Instant::now());
            self.refresh_voice();
        }
    }

    /// A tap: whatever was recorded never leaves the screen. A recording already held to talk
    /// (or let go and on its way) is left to finish.
    fn voice_drop(&mut self) {
        if self.voice.as_ref().is_some_and(|r| !matches!(r.phase(), Phase::Holding | Phase::Released)) {
            if let Some(r) = self.voice.take() {
                r.drop_it();
            }
        }
    }

    /// Esc: no voice message after all.
    fn voice_cancel(&mut self) {
        match self.voice.take() {
            Some(r) => r.cancel(),
            None if !self.voice_ui.id.is_empty() => {
                self.ops.fire("voice.cancel", json!({"id": self.voice_ui.id.clone()}));
            }
            None => {}
        }
        self.button.cancel();
        self.voice_start = None;
        self.voice_ui = VoiceUi::default();
        self.refresh_voice();
    }

    fn voice_error(&mut self, text: &str) {
        self.voice_ui = VoiceUi {
            state: "error".into(),
            error: text.to_string(),
            until: Some(Instant::now() + Duration::from_secs(8)),
            ..Default::default()
        };
        self.refresh_voice();
    }

    /// The recording failed or finished.
    pub fn voice_poll(&mut self) {
        let Some(r) = &self.voice else { return };
        if let Some(why) = r.take_failure() {
            if let Some(r) = self.voice.take() {
                r.cancel();
            }
            self.button.cancel();
            self.voice_error(&why);
            return;
        }
        if r.finished() && matches!(r.phase(), Phase::Sent | Phase::Dropped | Phase::Cancelled) {
            self.voice = None;
        }
    }

    /// Where the service says a voice message is.
    fn voice_event(&mut self) {
        let Some((id, state, error)) = self.model.voice.clone() else { return };
        let ours = !self.voice_ui.state.is_empty() && (self.voice_ui.id.is_empty() || self.voice_ui.id == id);
        if !ours {
            return;
        }
        match state.as_str() {
            "transcribing" => self.voice_ui.state = "transcribing".into(),
            "cancelled" | "error" if self.asked == Asked::Sent => {
                // Nothing was asked after all. Hermes may still be on the question before.
                self.asked = if self.model.turn.is_some() { Asked::Answering } else { Asked::No };
                if state == "cancelled" {
                    self.voice_ui = VoiceUi::default();
                } else {
                    self.voice_error(if error.is_empty() { "That didn't work. Try again." } else { &error });
                }
            }
            "transcript" | "cancelled" if self.voice_ui.state != "error" => self.voice_ui = VoiceUi::default(),
            "error" => self.voice_error(if error.is_empty() { "That didn't work. Try again." } else { &error }),
            _ => {}
        }
        self.refresh_voice();
    }

    fn refresh_voice(&mut self) {
        let ui = self.ui();
        let v = &self.voice_ui;
        let keyboard = self.controls.keyboard;
        let touch = self.touch_ready();
        let narrow = self.display.width < 300.0;
        let (title, hint) = match v.state.as_str() {
            "listening" => {
                let secs = self.voice.as_ref().map(|r| r.seconds() as u32).unwrap_or(0);
                (
                    format!("Listening {}:{:02}", secs / 60, secs % 60),
                    match (v.hands_free, keyboard) {
                        (false, _) if self.talk.is_some() && narrow => "Slide up to cancel",
                        (false, _) if self.talk.is_some() => "Let go to send. Slide up to cancel",
                        (true, false) if touch && narrow => "Tap to cancel",
                        (true, false) if touch => "Sends when you stop. Tap to cancel",
                        (true, true) => "Sends when you stop. Esc to cancel",
                        (true, false) => "Sends when you stop",
                        (false, true) => "Let go to send. Esc to cancel",
                        (false, false) => "Let go to send",
                    },
                )
            }
            "transcribing" => (
                "Transcribing".to_string(),
                match (keyboard, touch) {
                    (true, _) => "Esc to cancel",
                    (false, true) => "Tap to cancel",
                    _ => "",
                },
            ),
            // One line each: what is wrong, then what to do.
            "error" => match v.error.split_once(". ") {
                Some((what, then)) => (what.to_string(), then),
                None => (v.error.clone(), ""),
            },
            _ => (String::new(), ""),
        };
        let level = if v.state == "listening" { self.voice.as_ref().map(|r| r.level()).unwrap_or(0.0) } else { 0.0 };
        if ui.get_voice_state().as_str() != v.state {
            ui.set_voice_state(v.state.clone().into());
        }
        if ui.get_voice_title().as_str() != title {
            ui.set_voice_title(title.into());
        }
        ui.set_voice_hint(hint.into());
        // Small steps only, so the dot redraws a few times a second at most on an SPI panel.
        if (ui.get_voice_level() - level).abs() > 0.06 {
            ui.set_voice_level(level);
        }
    }
}

/// How long ago, in words: "5 minutes ago", "4 hours ago", "yesterday", "3 days ago".
pub fn ago(ts: f64, now: f64) -> String {
    if ts <= 0.0 {
        return String::new();
    }
    let s = (now - ts).max(0.0);
    if s < 90.0 {
        "just now".into()
    } else if s < 3600.0 {
        format!("{} minutes ago", (s / 60.0).round())
    } else if s < 1.5 * 3600.0 {
        "an hour ago".into()
    } else if s < 86400.0 {
        format!("{} hours ago", (s / 3600.0).round())
    } else {
        let days = (s / 86400.0).round();
        if days <= 1.0 {
            "yesterday".into()
        } else {
            format!("{days} days ago")
        }
    }
}

fn capitalise(text: &str) -> String {
    let mut c = text.chars();
    c.next().map(|f| f.to_uppercase().chain(c).collect()).unwrap_or_default()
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

/// The types of widget `widget` draws, for the service to check what Hermes sends against.
const WIDGET_TYPES: &[&str] = &["clock", "weather", "stat", "text", "list", "progress", "image", "system", "custom"];

/// How wide a widget's card is inside, from lock.slint's margins.
fn card_space(w: &Value, mini: bool, portrait: bool, width: f32) -> parts::Space {
    let column = match (mini, portrait) {
        (true, false) => width - 16.0 - 8.0 - 10.0 - 132.0,
        (false, false) => width - 28.0 - 18.0 - 18.0 - 218.0,
        (true, true) => width - 20.0,
        (false, true) => width - 36.0,
    };
    let (gap, padding) = if mini { (6.0, 18.0) } else { (10.0, 26.0) };
    let whole = (mini && !portrait) || w.get("size").and_then(Value::as_str) == Some("wide");
    parts::Space {
        mini,
        width: (if whole { column } else { (column - gap) / 2.0 }) - padding,
        big: 0.0,
        tight: false,
        grow: 0.0,
    }
}

/// About how tall a widget's card is, in logical pixels, to know how many fit.
fn card_height(w: &WidgetData, mini: bool) -> f32 {
    if w.kind == "custom" {
        return custom_extra(w, mini) + w.parts_height;
    }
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

/// What a custom widget's card has besides its parts: its padding, its title and a note.
fn custom_extra(w: &WidgetData, mini: bool) -> f32 {
    let (padding, line) = if mini { (13.0, 15.0) } else { (21.0, 18.0) };
    let rows = u8::from(!w.title.is_empty()) + u8::from(!w.line.is_empty());
    padding + f32::from(rows) * line
}

/// About how many characters of the Spotify card's title, and of its artist, fit on a line.
fn music_columns(mini: bool) -> (usize, usize) {
    if mini {
        (11, 13)
    } else {
        (24, 30)
    }
}

/// The artwork's side on the home screen: what lock.slint's CoverView leaves beside the time, or
/// under it in portrait.
fn cover_side(width: f32, height: f32, mini: bool) -> f32 {
    let (pad, column, header) = if mini { (8.0, 78.0, 64.0) } else { (18.0, 150.0, 100.0) };
    if width >= height {
        (height - 2.0 * pad).min(width - 3.0 * pad - column)
    } else {
        (width - 2.0 * pad).min(height - 3.0 * pad - header)
    }
}

/// How many columns `text` takes: two for each wide letter (Chinese, Japanese, Korean, emoji).
fn columns(text: &str) -> usize {
    text.chars().map(|c| if c >= '\u{1100}' { 2 } else { 1 }).sum()
}

fn shorten(text: &str, most: usize) -> String {
    if columns(text) <= most {
        return text.into();
    }
    let mut used = 1;
    let kept: String = text
        .chars()
        .take_while(|c| {
            used += if *c >= '\u{1100}' { 2 } else { 1 };
            used <= most
        })
        .collect();
    format!("{}…", kept.trim_end())
}

/// About how tall the Spotify card is, to know how many widgets fit under it.
fn music_height(m: &MusicData, mini: bool) -> f32 {
    let (title, by) = music_columns(mini);
    let (tall, small) = if mini { (16.0, 13.5) } else { (19.0, 15.0) };
    let words = columns(&m.title).div_ceil(title) as f32 * tall + columns(&m.by).div_ceil(by) as f32 * small;
    words.max(21.0) + if mini { 16.0 } else { 24.0 }
}

/// The home screen's rows, as lock.css lays them out: two widgets a row (a wide one alone), or one
/// a row on the small panel's landscape. Only the rows that fit; Hermes's order is kept.
fn arrange(widgets: Vec<WidgetData>, mini: bool, portrait: bool, height: f32, taken: f32) -> Vec<WidgetRow> {
    let two = !mini || portrait;
    let room = match (mini, portrait) {
        (true, false) => height - 16.0,
        (false, false) => height - 32.0,
        (true, true) => height - 26.0 - 118.0 - 12.0,
        (false, true) => height - 46.0 - 150.0 - 18.0,
    };
    let gap = if mini { 6.0 } else { 10.0 };
    let room = if taken > 0.0 { room - taken - gap } else { room };
    let widgets = widgets.into_iter().map(|mut w| {
        if w.kind == "custom" && card_height(&w, mini) > room {
            let space = parts::Space { mini, width: 0.0, big: 0.0, tight: false, grow: 0.0 };
            let mut kept: Vec<PartRow> = w.parts.iter().collect();
            w.cut |= parts::trim(&mut kept, room - custom_extra(&w, mini), space);
            w.parts_height = parts::height(&kept, space);
            w.parts = ModelRc::new(VecModel::from(kept));
        }
        w
    });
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
    // At least one, however tall, unless the Spotify card is there.
    rows.truncate(if taken > 0.0 { keep } else { keep.max(1).min(rows.len()) });
    rows
}

/// One of the desk's own readings (a `system` widget): "62% of 1.9 GB", or "62%" on a narrow card.
fn reading(percent: Option<&Value>, total_gb: Option<f64>, narrow: bool) -> Option<String> {
    let percent = percent?.as_f64()?;
    Some(match total_gb.filter(|_| !narrow) {
        Some(gb) if gb >= 10.0 => format!("{percent:.0}% of {gb:.0} GB"),
        Some(gb) => format!("{percent:.0}% of {gb:.1} GB"),
        None => format!("{percent:.0}%"),
    })
}

/// One home-screen widget, drawn by its type. A type the service accepts (`TYPES` in
/// src/lantern/widgets.py) needs a case here, or it is not shown.
fn widget(w: &Value, list_lines: usize, space: parts::Space) -> Option<WidgetData> {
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
        id: w.get("id").and_then(Value::as_str).unwrap_or("").into(),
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
            out.cut = items.len() > lines.len();
            out.lines = ModelRc::new(VecModel::from(lines));
        }
        "progress" => {
            out.progress = d.get("value").and_then(Value::as_f64).unwrap_or(0.0) as f32;
            out.big = format!("{}%", (out.progress * 100.0).round()).into();
            out.line = d.get("caption").and_then(Value::as_str).unwrap_or("").into();
        }
        "image" | "custom" => {
            let rows = if kind == "image" {
                // A picture and its words are two parts.
                let mut art = d.clone();
                art["type"] = "pixels".into();
                let words = d.get("caption").and_then(Value::as_str).unwrap_or("");
                art["caption"] = "".into();
                let words = (!words.is_empty()).then(|| json!({"type": "text", "text": words, "size": "small"}));
                parts::rows(&[Some(art), words].into_iter().flatten().collect::<Vec<_>>(), space)
            } else {
                parts::rows(w.get("parts").and_then(Value::as_array).map(Vec::as_slice).unwrap_or(&[]), space)
            };
            if rows.is_empty() {
                out.line = "Nothing here".into();
            }
            out.kind = "custom".into();
            out.parts_height = parts::height(&rows, space);
            out.parts = ModelRc::new(VecModel::from(rows));
        }
        "system" => {
            let narrow = space.mini && space.width < 100.0;
            let total = |k: &str, per: f64| d.get(k).and_then(Value::as_f64).map(|n| n / per);
            let lines: Vec<WidgetLine> = [
                ("CPU", reading(d.get("cpu"), None, narrow)),
                ("Memory", reading(d.get("memory"), total("memory_total_mb", 1024.0), narrow)),
                ("Storage", reading(d.get("storage"), total("storage_total_gb", 1.0), narrow)),
            ]
            .into_iter()
            .filter_map(|(text, detail)| Some(WidgetLine { text: text.into(), detail: detail?.into() }))
            .collect();
            if lines.is_empty() {
                out.line = "Reading this machine".into();
            }
            out.lines = ModelRc::new(VecModel::from(lines));
        }
        _ => return None,
    }
    if w.get("error").is_some_and(|e| !e.is_null()) {
        out.line = "Could not update".into();
        out.dim = true;
    } else if w.get("stale").and_then(Value::as_bool) == Some(true) {
        out.line = "Out of date".into();
        out.dim = true;
    }
    // Its own colours (style), worked out and checked by the service; coloured() fits them to
    // the theme.
    let style = w.get("style");
    let colour = |k: &str| style.and_then(|s| s.get(k)).and_then(Value::as_str).map(str::to_string);
    if let Some(c) = hex(&colour("accent")) {
        out.ink = c;
        out.has_ink = true;
    }
    if let Some(c) = hex(&colour("background")) {
        out.card = c;
        out.has_card = true;
    }
    Some(out)
}

/// A widget with the screen to itself, `side` square: the same words and numbers, each type laid out
/// from the parts a `custom` widget has.
fn page(w: &Value, mini: bool, side: f32) -> Option<WidgetData> {
    let whole = page_as(w, mini, side, false)?;
    if whole.cut {
        page_as(w, mini, side, true) // shorter charts, before anything is left out
    } else {
        Some(whole)
    }
}

fn page_as(w: &Value, mini: bool, side: f32, tight: bool) -> Option<WidgetData> {
    let big = side / 218.0;
    let space = parts::Space { mini, width: side - 28.0 * big, big, tight, grow: 0.0 };
    let mut out = widget(w, 6, space)?;
    if !matches!(w.get("type").and_then(Value::as_str), Some("custom" | "image")) {
        let mut made: Vec<Value> = Vec::new();
        if !out.big.is_empty() {
            made.push(json!({"type": "stat", "value": out.big.as_str(), "unit": out.unit.as_str(),
                "trend": match out.trend.as_str() { "↗" => "up", "↘" => "down", "→" => "flat", _ => "" }}));
        }
        if out.kind == "progress" {
            made.push(json!({"type": "progress", "value": out.progress}));
        }
        if out.lines.row_count() > 0 {
            let items: Vec<Value> =
                out.lines.iter().map(|l| json!({"text": l.text.as_str(), "detail": l.detail.as_str()})).collect();
            made.push(json!({"type": "list", "items": items}));
        }
        if !out.line.is_empty() && !out.dim {
            made.push(json!({"type": "text", "text": out.line.as_str(), "tone": if made.is_empty() { "normal" } else { "muted" }}));
            out.line = "".into();
        }
        out.kind = "custom".into();
        out.parts = ModelRc::new(VecModel::from(parts::rows(&made, space)));
        out.cut = false;
    }
    let notes = u8::from(!out.title.is_empty()) + u8::from(!out.line.is_empty());
    let room = side - (28.0 + f32::from(notes) * 24.0) * big;
    let mut rows: Vec<PartRow> = out.parts.iter().collect();
    out.cut |= parts::trim(&mut rows, room, space);
    out.parts_height = parts::height(&rows, space);
    out.parts = ModelRc::new(VecModel::from(rows));
    Some(out)
}

impl WidgetData {
    /// A widget's own colours for the theme:
    /// its background on the card in the dark theme and a hint of it in the light one; its accent
    /// on the title, the big number and the bar, deepened in the light theme so it still reads.
    fn coloured(mut self, dark: bool) -> Self {
        let black = Color::from_rgb_u8(0, 0, 0);
        let white = Color::from_rgb_u8(255, 255, 255);
        if self.has_card {
            if dark {
                self.edge = mix(self.card, white, 0.86);
            } else {
                let surface = white;
                let line = Color::from_rgb_u8(0x14, 0x1c, 0x5a);
                self.edge = mix(self.card, line, 0.3);
                self.card = mix(self.card, surface, 0.14);
            }
        }
        if self.has_ink && !dark {
            self.ink = mix(self.ink, black, 0.55);
        }
        self
    }
}

/// The colour an app's file gives it (`style.accent`), deepened in the light theme so it still reads.
fn ink_of(app: &Value, dark: bool) -> (Color, bool) {
    let accent = app.pointer("/style/accent").and_then(Value::as_str).map(str::to_string);
    match hex(&accent) {
        Some(c) if dark => (c, true),
        Some(c) => (mix(c, Color::from_rgb_u8(0, 0, 0), 0.55), true),
        None => (Color::default(), false),
    }
}

/// `a` and `b` mixed, `t` of `a`.
fn mix(a: Color, b: Color, t: f32) -> Color {
    let m = |x: u8, y: u8| (x as f32 * t + y as f32 * (1.0 - t)).round() as u8;
    Color::from_rgb_u8(m(a.red(), b.red()), m(a.green(), b.green()), m(a.blue(), b.blue()))
}

/// Roughly how light a colour is, 0 to 1.
fn luminance(c: Color) -> f32 {
    (0.2126 * c.red() as f32 + 0.7152 * c.green() as f32 + 0.0722 * c.blue() as f32) / 255.0
}

/// The `accent` setting (amber, green, blue, white or #rrggbb) as the accent and its fill, for a
/// look that has none, brighter on the dark theme.
fn accent_setting(name: &str, dark: bool) -> Option<(Color, Color)> {
    let rgb = |r, g, b| Color::from_rgb_u8(r, g, b);
    let (bright, deep) = match name {
        "amber" => (rgb(255, 176, 46), rgb(168, 100, 0)),
        "green" => (rgb(112, 208, 136), rgb(22, 122, 58)),
        "blue" => (rgb(120, 160, 255), rgb(38, 84, 200)),
        "white" => (rgb(255, 255, 255), rgb(18, 18, 18)),
        other => {
            let c = hex(&Some(other.to_string()))?;
            (c, c)
        }
    };
    Some(if dark { (bright, bright) } else { (deep, deep) })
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

/// Standard base64 with padding, for the PNG `capture.done` carries.
fn base64(bytes: &[u8]) -> String {
    const ABC: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n =
            (chunk[0] as u32) << 16 | (*chunk.get(1).unwrap_or(&0) as u32) << 8 | *chunk.get(2).unwrap_or(&0) as u32;
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(ABC[(n >> (18 - 6 * i) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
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

#[cfg(test)]
mod tests {
    use serde_json::json;
    use slint::Model;

    /// A widget's card on the small panel.
    fn space(w: &serde_json::Value, portrait: bool) -> crate::parts::Space {
        super::card_space(w, true, portrait, if portrait { 240.0 } else { 320.0 })
    }

    /// Hermes cannot see the home screen, so what does not fit at 320x240 has to be said.
    #[test]
    fn what_does_not_fit_the_small_panel_is_known() {
        let stat = |id: &str| json!({"id": id, "type": "stat", "title": id, "data": {"value": 4, "caption": "x"}});
        let items: Vec<_> = (0..6).map(|i| json!({"text": format!("{i}")})).collect();
        let list = json!({"type": "list", "items": items});
        let tall = json!({"id": "tall", "type": "custom", "title": "T", "parts": [list.clone(), list]});
        let shown = |widgets: &[serde_json::Value]| -> Vec<(String, bool)> {
            let cards = widgets.iter().filter_map(|w| super::widget(w, 2, space(w, false))).collect();
            super::arrange(cards, true, false, 240.0, 0.0).iter().map(|r| (r.a.id.to_string(), r.a.cut)).collect()
        };
        let four = shown(&[stat("a"), stat("b"), stat("c"), stat("d")]);
        assert!(four.len() < 4 && four.iter().all(|(_, cut)| !cut), "{four:?}");
        assert_eq!(shown(&[tall, stat("a")]), [("tall".to_string(), true)]);
    }

    #[test]
    fn every_widget_type_has_a_page_that_fits() {
        for name in super::WIDGET_TYPES {
            let w = json!({"id": "a", "type": name, "title": "A", "zone": "UTC", "error": "x",
                           "data": {"value": 1284, "caption": "x", "text": "y", "temperature": 4, "cpu": 3}});
            assert!(super::page(&w, true, 218.0).is_some(), "no page for a {name} widget");
        }
        let parts = json!([{"type": "stat", "value": "1,284", "caption": "+6 today"},
                           {"type": "chart", "points": [0, 0.4, 1], "caption": "Last 30 days"}]);
        let w = super::page(&json!({"id": "b", "type": "custom", "title": "Followers", "parts": parts}), true, 218.0);
        let w = w.unwrap();
        assert!(!w.cut && w.parts.row_count() == 2);
        let stat = w.parts.row_data(0).unwrap().cells.row_data(0).unwrap().parts.row_data(0).unwrap();
        assert_eq!(stat.size, 54.0);
        // A little too much: the chart gives way before anything is left out.
        let words = "Some words that say what this is about, on two lines";
        let parts = json!([{"type": "stat", "value": "1,284", "unit": "people", "trend": "up", "caption": "since Monday"},
                           {"type": "text", "text": words}, {"type": "chart", "points": [0, 1]}]);
        let w = super::page(&json!({"id": "b", "type": "custom", "title": "T", "parts": parts}), true, 218.0).unwrap();
        assert!(!w.cut && w.parts.row_count() == 3);
    }

    /// Each line of a widget, as "text detail".
    fn lines(w: &super::WidgetData) -> Vec<String> {
        w.lines.iter().map(|l| format!("{} {}", l.text, l.detail)).collect()
    }

    #[test]
    fn every_widget_type_the_service_takes_is_drawn() {
        let source = include_str!("../../src/lantern/widgets.py");
        let types = source.lines().find(|l| l.starts_with("TYPES = (")).expect("TYPES in widgets.py");
        let names: Vec<&str> = types.split('"').skip(1).step_by(2).collect();
        assert!(names.contains(&"system"), "{names:?}");
        assert_eq!(names, super::WIDGET_TYPES); // what the service is told, for Hermes
        for name in names {
            let w = json!({"id": "a", "type": name, "title": "A", "zone": "UTC", "data": {}});
            assert!(super::widget(&w, 2, space(&w, false)).is_some(), "no drawing for a {name} widget");
        }
    }

    #[test]
    fn the_desks_own_readings_are_three_lines() {
        let data = json!({"cpu": 7, "memory": 62, "memory_used_mb": 1180, "memory_total_mb": 1896,
                          "storage": 23, "storage_used_gb": 6.6, "storage_total_gb": 28.9});
        let w = json!({"id": "pi", "type": "system", "title": "Lantern", "size": "small", "data": data});
        let shown = super::widget(&w, 2, space(&w, false)).unwrap();
        assert_eq!(lines(&shown), ["CPU 7%", "Memory 62% of 1.9 GB", "Storage 23% of 29 GB"]);
        let narrow = super::widget(&w, 2, space(&w, true)).unwrap();
        assert_eq!(lines(&narrow), ["CPU 7%", "Memory 62%", "Storage 23%"]);
        let waiting = super::widget(&json!({"type": "system", "data": {}}), 2, space(&w, false)).unwrap();
        assert_eq!(waiting.line, "Reading this machine");
    }

    #[test]
    fn long_titles_are_shortened_and_the_rest_left_alone() {
        // The artwork fits beside the time, or under it, at each size the screen is drawn at.
        assert_eq!(super::cover_side(320.0, 240.0, true), 218.0);
        assert_eq!(super::cover_side(240.0, 320.0, true), 224.0);
        assert_eq!(super::cover_side(640.0, 360.0, false), 324.0);
        assert_eq!(super::shorten("Clair de lune", 45), "Clair de lune");
        let long = super::shorten("The Rise and Fall of a Very Long Song Title (Remastered 2012)", 45);
        assert!(long.ends_with('…') && super::columns(&long) <= 45, "{long}");
        assert_eq!(super::shorten("月の光月の光", 7), "月の光…");
    }

    #[test]
    fn base64_matches_the_standard() {
        for (bytes, text) in [
            (&b""[..], ""),
            (b"f", "Zg=="),
            (b"fo", "Zm8="),
            (b"foo", "Zm9v"),
            (b"foob", "Zm9vYg=="),
            (b"\xff\xfe\x00", "//4A"),
        ] {
            assert_eq!(super::base64(bytes), text);
        }
    }
}
