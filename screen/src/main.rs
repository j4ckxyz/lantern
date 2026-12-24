// SPDX-License-Identifier: GPL-3.0-only
//! lantern-screen: Lantern's screen, native. One program for every panel from the 2.8 inch SPI
//! display to the Touch Display 2, as a client of the service's local API (docs/local-api.md).
//! docs/native-ui.md is the design.

slint::include_modules!();

mod backlight;
mod bind;
mod button;
mod config;
mod dither;
mod evdev;
mod fonts;
mod keys;
mod light;
mod link;
mod markdown;
mod media;
mod menu;
mod model;
mod pad;
mod parts;
mod platform;
mod program;
mod scene;
mod shots;
mod sleep;
mod speech;
mod touch;
mod voice;
mod wake;

use bind::{App, Clock, Controls, Display, PictureRequest};
use std::cell::RefCell;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::mpsc;
use std::time::Duration;

const USAGE: &str = "\
lantern-screen: Lantern's screen

  lantern-screen [--window WxH]              a desktop window (development)
  lantern-screen --fb auto                   the panel's framebuffer (fbtft), keys from /dev/input
  lantern-screen --headless WxH --shots DIR  a tour against the service, as PNGs (--fb: on the panel)

Options:
  --url URL           the service's start URL (default: the file below)
  --url-file PATH     where the start URL is (default /run/lantern/start-url, or $LANTERN_URL_FILE)
  --fb DEV|NAME|auto  the framebuffer: a device, a driver's name (fb_ili9341), or auto: settings.toml's
                      display_fb, else the first fbtft panel, else /dev/fb0 (HDMI, DSI)
  --scale S           logical pixel size in physical pixels (default: 1 headless, and on a panel what suits it)
  --turn DEG          show the picture turned clockwise by 0, 90, 180 or 270 (default: settings.toml's
                      display_turn, else a tall HDMI or DSI panel is turned to landscape)
  --depth 16|32       colour depth (headless; a framebuffer says its own)
  --fps N             frames a second at most (default 30 on 16-bit, 60 otherwise)
  --backlight NAME    a backlight in /sys/class/backlight, a path to one, or none (default:
                      settings.toml's display_backlight, else the panel's own)
  --keymap us|gb      the keyboard's layout (default: settings.toml's display_keymap, else the Pi's)
  --no-keys           read no keyboards or buttons from /dev/input
  --keys-from PATH    also read raw key reports from this file or FIFO, as a keyboard
  --button-from PATH  the same, as the one button (any key in it is the button)
  --no-touch          read no touch panel (settings.toml's display_touch = \"off\" does the same)
  --touch-from PATH   read raw touch reports from this file or FIFO instead of a panel
  --stats SECONDS     log frame times and memory this often
  --snapshot PATH     write the screen to this PNG whenever the program gets SIGUSR1
  --restart-on-update exit when this program's file changes, for systemd to start the new one
  --watch PATH        exit when this file changes too (the unit's arguments)
  --clock HH:MM       show this time (screenshots)
";

struct Args {
    url: Option<String>,
    url_file: String,
    window: Option<(u32, u32)>,
    headless: Option<(u32, u32)>,
    fb: Option<String>,
    scale: Option<f32>,
    turn: Option<String>,
    depth: u32,
    fps: Option<u32>,
    backlight: Option<String>,
    keymap: Option<String>,
    no_keys: bool,
    keys_from: Vec<PathBuf>,
    button_from: Vec<PathBuf>,
    no_touch: bool,
    touch_from: Option<PathBuf>,
    stats: Option<u64>,
    snapshot: Option<PathBuf>,
    restart_on_update: bool,
    watch: Vec<PathBuf>,
    shots: Option<PathBuf>,
    clock: Option<String>,
}

fn size(text: &str) -> Result<(u32, u32), String> {
    let (w, h) = text.split_once('x').ok_or_else(|| format!("{text}: expected WxH"))?;
    Ok((w.parse().map_err(|_| format!("{text}: width"))?, h.parse().map_err(|_| format!("{text}: height"))?))
}

fn args() -> Result<Args, String> {
    let mut a = Args {
        url: None,
        url_file: std::env::var("LANTERN_URL_FILE").unwrap_or_else(|_| "/run/lantern/start-url".into()),
        window: None,
        headless: None,
        fb: None,
        scale: None,
        turn: None,
        depth: 32,
        fps: None,
        backlight: None,
        keymap: None,
        no_keys: false,
        keys_from: Vec::new(),
        button_from: Vec::new(),
        no_touch: false,
        touch_from: None,
        stats: None,
        snapshot: None,
        restart_on_update: false,
        watch: Vec::new(),
        shots: None,
        clock: None,
    };
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        let mut value = || it.next().ok_or_else(|| format!("{arg} needs a value"));
        match arg.as_str() {
            "--url" => a.url = Some(value()?),
            "--url-file" => a.url_file = value()?,
            "--window" => a.window = Some(size(&value()?)?),
            "--headless" => a.headless = Some(size(&value()?)?),
            "--fb" => a.fb = Some(value()?),
            "--scale" => {
                let s: f32 = value()?.parse().map_err(|_| "--scale: a number")?;
                a.scale = Some(s).filter(|s| (0.5..=8.0).contains(s));
                a.scale.ok_or("--scale: from 0.5 to 8")?;
            }
            "--turn" => a.turn = Some(value()?),
            "--depth" => a.depth = value()?.parse().map_err(|_| "--depth: 16 or 32")?,
            "--fps" => a.fps = Some(value()?.parse().map_err(|_| "--fps: a number")?),
            "--backlight" => a.backlight = Some(value()?),
            "--keymap" => a.keymap = Some(value()?),
            "--no-keys" => a.no_keys = true,
            "--keys-from" => a.keys_from.push(PathBuf::from(value()?)),
            "--button-from" => a.button_from.push(PathBuf::from(value()?)),
            "--no-touch" => a.no_touch = true,
            "--touch-from" => a.touch_from = Some(PathBuf::from(value()?)),
            "--stats" => a.stats = Some(value()?.parse().map_err(|_| "--stats: seconds")?),
            "--snapshot" => a.snapshot = Some(PathBuf::from(value()?)),
            "--restart-on-update" => a.restart_on_update = true,
            "--watch" => a.watch.push(PathBuf::from(value()?)),
            "--shots" => a.shots = Some(PathBuf::from(value()?)),
            "--clock" => a.clock = Some(value()?),
            "-h" | "--help" => {
                print!("{USAGE}");
                std::process::exit(0);
            }
            other => return Err(format!("{other}: not an option (--help lists them)")),
        }
    }
    if a.depth != 16 && a.depth != 32 {
        return Err("--depth: 16 or 32".into());
    }
    if a.shots.is_some() && a.headless.is_none() && a.fb.is_none() {
        return Err("--shots needs --headless WxH or --fb".into());
    }
    Ok(a)
}

thread_local! {
    static APP: RefCell<Option<Rc<RefCell<App>>>> = const { RefCell::new(None) };
    static UI: RefCell<Option<slint::Weak<AppWindow>>> = const { RefCell::new(None) };
}

pub(crate) fn with_app(f: impl FnOnce(&Rc<RefCell<App>>)) {
    APP.with(|a| {
        if let Some(app) = a.borrow().as_ref() {
            f(app)
        }
    });
}

/// A key for the window, as if the window system had sent it (on the UI thread).
fn dispatch(event: slint::platform::WindowEvent) {
    let ui = UI.with(|u| u.borrow().as_ref().and_then(|w| w.upgrade()));
    if let Some(ui) = ui {
        ui.window().dispatch_event(event);
    }
}

fn main() {
    // A scene's program, started by the screen (program.rs): nothing else may run before it.
    if std::env::args().nth(1).as_deref() == Some("--program") {
        program::main();
    }
    let a = match args() {
        Ok(a) => a,
        Err(e) => {
            eprintln!("lantern-screen: {e}");
            std::process::exit(2);
        }
    };
    if let Err(e) = run(a) {
        eprintln!("lantern-screen: {e}");
        std::process::exit(1);
    }
}

// -- the backlight on the way out ---------------------------------------------------------------

static BACKLIGHT_POWER: std::sync::OnceLock<std::ffi::CString> = std::sync::OnceLock::new();
static SNAPSHOT: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

extern "C" fn on_usr1(_: libc::c_int) {
    SNAPSHOT.store(true, std::sync::atomic::Ordering::SeqCst);
}

/// Stopped (by systemd, or Ctrl+C): the backlight back on before going, so the panel
/// is not left dark. Only async-signal-safe calls in here.
extern "C" fn on_signal(_: libc::c_int) {
    if let Some(path) = BACKLIGHT_POWER.get() {
        // SAFETY: open, write, close and _exit are async-signal-safe; path is a valid C string.
        unsafe {
            let fd = libc::open(path.as_ptr(), libc::O_WRONLY);
            if fd >= 0 {
                libc::write(fd, b"0".as_ptr().cast(), 1);
                libc::close(fd);
            }
        }
    }
    // SAFETY: ends the process at once, as the signal asked.
    unsafe { libc::_exit(0) }
}

fn light_on_and_exit(code: i32) -> ! {
    if let Some(path) = BACKLIGHT_POWER.get() {
        let _ = std::fs::write(path.to_string_lossy().as_ref(), "0");
    }
    std::process::exit(code)
}

fn modified(path: &Path) -> Option<(std::time::SystemTime, u64)> {
    use std::os::unix::fs::MetadataExt;
    let m = std::fs::metadata(path).ok()?;
    Some((m.modified().ok()?, m.ino()))
}

fn run(a: Args) -> Result<(), String> {
    // Where the service is: a fixed URL, or the file the service writes at start (read again on
    // every reconnection, since the token changes when the service restarts).
    let fixed = a.url.clone();
    let file = a.url_file.clone();
    let endpoint = move || match &fixed {
        Some(url) => link::Endpoint::parse(url),
        None => link::Endpoint::from_file(&file),
    };
    // The panel's own settings, from settings.toml (no screen can change them).
    let settings = config::load(&config::path());

    // The platform: our own for a framebuffer or screenshots, Slint's window otherwise.
    let mut display = Display { width: 640.0, height: 360.0, scale: 1.0, depth16: false, fps: 60, turn: 0 };
    let mut light_backlight = None;
    if let Some(wanted) = &a.fb {
        let wanted = if wanted == "auto" { config::string(&settings, "display_fb") } else { wanted.clone() };
        let path = platform::find_fb(&wanted, Path::new("/sys/class/graphics"))
            .ok_or_else(|| format!("no framebuffer {wanted:?} (is the panel's dtoverlay line in config.txt?)"))?;
        let mut fb = platform::Fbdev::open(&path)?;
        let driver = std::fs::read_to_string(format!("/sys/class/graphics/{}/name", path.trim_start_matches("/dev/")))
            .unwrap_or_default()
            .trim()
            .to_string();
        let depth16 = fb.depth16();
        let fps = a.fps.unwrap_or(if fb.spi { 30 } else { 60 });
        fb.turn = match a.turn.clone().unwrap_or_else(|| config::string(&settings, "display_turn")).as_str() {
            "0" => 0,
            "90" => 90,
            "180" => 180,
            "270" => 270,
            // The desk stands landscape, and the Touch Display 2 is a tall panel. fbtft's drivers have
            // turned an SPI panel already.
            "" if !fb.spi && fb.height > fb.width => 90,
            "" => 0,
            other => return Err(format!("--turn {other}: 0, 90, 180 or 270")),
        };
        let (w, h) = if fb.turn % 180 == 0 { (fb.width, fb.height) } else { (fb.height, fb.width) };
        let scale = a.scale.unwrap_or_else(|| platform::scale_for(w, h));
        link::log::info(&format!(
            "drawing on {path} ({driver}, {}x{}, {} bits, turned {}, at scale {scale})",
            fb.width,
            fb.height,
            if depth16 { 16 } else { 32 },
            fb.turn
        ));
        display = Display { width: w as f32 / scale, height: h as f32 / scale, scale, depth16, fps, turn: fb.turn };
        let p = platform::DeskPlatform::new(w, h, scale, depth16, fps, platform::Sink::Fbdev(fb));
        slint::platform::set_platform(Box::new(p)).map_err(|e| e.to_string())?;
        let named = a.backlight.clone().unwrap_or_else(|| config::string(&settings, "display_backlight"));
        if named != "none" && named != "off" {
            light_backlight =
                backlight::Backlight::find(Some(named.as_str()), &driver, Path::new("/sys/class/backlight"));
            match &light_backlight {
                Some(bl) => {
                    link::log::info(&format!("backlight: {}", bl.name()));
                    if let Ok(c) = std::ffi::CString::new(bl.power_path().to_string_lossy().as_bytes()) {
                        let _ = BACKLIGHT_POWER.set(c);
                    }
                }
                None => link::log::info("no backlight to switch: sleep draws black"),
            }
        }
    } else if let Some((w, h)) = a.headless {
        let depth16 = a.depth == 16;
        let fps = a.fps.unwrap_or(if depth16 { 30 } else { 60 });
        let scale = a.scale.unwrap_or(1.0);
        display = Display { width: w as f32 / scale, height: h as f32 / scale, scale, depth16, fps, turn: 0 };
        let p = platform::DeskPlatform::new(w, h, scale, depth16, fps, platform::Sink::Memory);
        slint::platform::set_platform(Box::new(p)).map_err(|e| e.to_string())?;
    } else if cfg!(not(feature = "window")) {
        return Err("built without a desktop window: use --fb or --headless".into());
    }
    // SAFETY: installing a handler that only makes async-signal-safe calls.
    unsafe {
        libc::signal(libc::SIGTERM, on_signal as *const () as libc::sighandler_t);
        libc::signal(libc::SIGINT, on_signal as *const () as libc::sighandler_t);
    }

    let ui = AppWindow::new().map_err(|e| e.to_string())?;
    UI.with(|u| *u.borrow_mut() = Some(ui.as_weak()));
    ui.global::<Charts>().on_line(|points, width, height| parts::line(&points, width, height));
    if a.fb.is_none() && a.headless.is_none() {
        let (w, h) = a.window.unwrap_or((640, 360));
        ui.window().set_size(slint::LogicalSize::new(w as f32, h as f32));
        let scale = ui.window().scale_factor();
        display = Display { width: w as f32, height: h as f32, scale, depth16: false, fps: 60, turn: 0 };
    } else {
        // No window system to say so: this window is the active one, so the message box takes keys.
        ui.window().dispatch_event(slint::platform::WindowEvent::WindowActiveChanged(true));
    }

    let clock = match &a.clock {
        Some(t) => {
            let now = chrono::Local::now();
            Clock::Fixed(t.clone(), now.format("%A").to_string(), now.format("%-d %B").to_string())
        }
        None => Clock::Real,
    };

    let (ops_tx, ops_rx) = mpsc::channel();
    let (pic_tx, pic_rx) = mpsc::channel::<PictureRequest>();
    let app = App::new(&ui, display, ops_tx, pic_tx, clock, light_backlight);
    APP.with(|slot| *slot.borrow_mut() = Some(app.clone()));
    let ep = endpoint.clone();
    app.borrow_mut().fetch =
        std::sync::Arc::new(move |path| link::get(&ep().ok_or("no service")?, path, 16 * 1024 * 1024));

    // Touches and keys taken by something on screen still keep it awake.
    #[cfg(feature = "window")]
    if a.fb.is_none() && a.headless.is_none() {
        use slint::winit_030::{winit::event::WindowEvent, EventResult, WinitWindowAccessor};
        app.borrow_mut().set_controls(Controls { keyboard: true, button: false });
        ui.window().on_winit_window_event(|_, event| {
            if matches!(event, WindowEvent::MouseInput { .. } | WindowEvent::Touch(_) | WindowEvent::MouseWheel { .. })
            {
                with_app(|app| app.borrow_mut().activity());
            }
            if let WindowEvent::MouseInput { state, .. } = event {
                if !state.is_pressed() {
                    with_app(|app| app.borrow_mut().talk_up());
                }
            }
            EventResult::Propagate
        });
    }

    // A picture of the screen on request (SIGUSR1), for trying it out over SSH.
    let snapshot_timer = slint::Timer::default();
    if let Some(path) = a.snapshot.clone() {
        // SAFETY: the handler only stores to an atomic.
        unsafe {
            libc::signal(libc::SIGUSR1, on_usr1 as *const () as libc::sighandler_t);
        }
        snapshot_timer.start(slint::TimerMode::Repeated, Duration::from_millis(200), move || {
            if SNAPSHOT.swap(false, std::sync::atomic::Ordering::SeqCst) {
                let written = platform::with_frame(|f| f.write_png(&path.to_string_lossy()));
                if let Some(Err(e)) = written {
                    link::log::info(&format!("snapshot: {e}"));
                }
            }
        });
    }

    // Keyboards and buttons on the desk, through evdev (and keys from a file, anywhere).
    if (a.fb.is_some() && !a.no_keys) || !a.keys_from.is_empty() || !a.button_from.is_empty() {
        let keymap = a.keymap.clone().unwrap_or_else(|| config::string(&settings, "display_keymap"));
        let layout = evdev::layout_name(&keymap, Path::new("/etc/default/keyboard"));
        let devices = a.fb.is_some() && !a.no_keys && config::string(&settings, "display_keys") != "off";
        link::log::info(&format!("keys: typing as {layout}"));
        let extra = (a.keys_from.iter().map(|p| (p.clone(), evdev::Kind::Keyboard)))
            .chain(a.button_from.iter().map(|p| (p.clone(), evdev::Kind::Button)))
            .collect();
        let cfg = evdev::Config { layout, button: app.borrow().button_code.clone(), extra, devices };
        evdev::spawn(cfg, |event| {
            let _ = slint::invoke_from_event_loop(move || {
                use slint::platform::WindowEvent;
                match event {
                    evdev::Event::Key(evdev::Out::Press(text)) => {
                        dispatch(WindowEvent::KeyPressed { text: text.into() })
                    }
                    evdev::Event::Key(evdev::Out::Repeat(text)) => {
                        dispatch(WindowEvent::KeyPressRepeated { text: text.into() })
                    }
                    evdev::Event::Key(evdev::Out::Release(text)) => {
                        dispatch(WindowEvent::KeyReleased { text: text.into() })
                    }
                    evdev::Event::Devices(kinds) => with_app(|app| {
                        app.borrow_mut().set_controls(Controls {
                            keyboard: kinds.contains(&evdev::Kind::Keyboard),
                            button: kinds.contains(&evdev::Kind::Button),
                        })
                    }),
                }
            });
        });
    }

    // The touch panel, through evdev (or touches from a file, anywhere).
    let wanted = config::string(&settings, "display_touch");
    let source = match &a.touch_from {
        Some(path) => Some(touch::Source::File(path.clone())),
        None if a.fb.is_some() && !a.no_touch && wanted != "off" => Some(touch::Source::Device(wanted)),
        None => None,
    };
    if let Some(source) = source {
        touch::spawn(source, |event| {
            let _ = slint::invoke_from_event_loop(move || {
                // What the touch is for the window, once the app no longer needs it: the window's
                // own touch areas call back into the app.
                let mut events = Vec::new();
                with_app(|app| events = app.borrow_mut().touch(event));
                events.into_iter().for_each(dispatch);
            });
        });
    }

    // The link to the service, on its own thread.
    let ep = endpoint.clone();
    std::thread::spawn(move || {
        link::run(ep, ops_rx, |incoming| {
            let _ = slint::invoke_from_event_loop(move || with_app(|app| App::event(app, incoming)));
        })
    });

    // Pictures, fetched and scaled on another.
    bind::picture_thread(endpoint, display.depth16, pic_rx, |url, width, result| {
        let _ = slint::invoke_from_event_loop(move || with_app(|app| app.borrow_mut().picture(url, width, result)));
    });

    // Frame times and memory, now and then, for the journal.
    let stats_timer = slint::Timer::default();
    if let Some(every) = a.stats.filter(|s| *s > 0) {
        let mut last = platform::Stats::default();
        stats_timer.start(slint::TimerMode::Repeated, Duration::from_secs(every), move || {
            let (rss, hwm) = shots::memory_kb();
            if let Some(s) = platform::with_frame(|f| f.stats) {
                let frames = s.frames - last.frames;
                let mean = |total: f64, n: u64| if n > 0 { total * 1000.0 / n as f64 } else { 0.0 };
                link::log::info(&format!(
                    "stats: {frames} frames, {:.2} ms to draw on average ({:.2} ms at worst so far), {:.2} ms to copy \
                     ({:.2} ms at worst); memory {:.1} MB, at most {:.1} MB",
                    mean(s.render_s - last.render_s, frames),
                    s.max_render_s * 1000.0,
                    mean(s.present_s - last.present_s, frames),
                    s.max_present_s * 1000.0,
                    rss as f64 / 1024.0,
                    hwm as f64 / 1024.0,
                ));
                last = s;
            }
        });
    }

    // A new build copied over this one (or the unit's arguments changed): exit, and systemd starts
    // the new one.
    let watch_timer = slint::Timer::default();
    let mut watched: Vec<PathBuf> = a.watch.clone();
    if a.restart_on_update {
        if let Ok(me) = std::env::current_exe() {
            watched.push(me);
        }
    }
    if !watched.is_empty() {
        let before: Vec<_> = watched.iter().map(|p| modified(p)).collect();
        watch_timer.start(slint::TimerMode::Repeated, Duration::from_secs(2), move || {
            for (path, was) in watched.iter().zip(&before) {
                let now = modified(path);
                if now.is_some() && now != *was {
                    link::log::info(&format!("{} changed: restarting", path.display()));
                    light_on_and_exit(0);
                }
            }
        });
    }

    let tour = a.shots.as_ref().map(|out| {
        let _ = std::fs::create_dir_all(out);
        let prefix = match a.headless {
            Some((w, h)) => format!("{w}x{h}"),
            None if a.fb.is_some() => "panel".into(),
            None => "window".into(),
        };
        shots::Tour::start(app.clone(), out.clone(), prefix)
    });

    if a.shots.is_some() {
        ui.show().map_err(|e| e.to_string())?;
        slint::run_event_loop().map_err(|e| e.to_string())?;
    } else {
        ui.run().map_err(|e| e.to_string())?;
    }

    if let Some(tour) = tour {
        let tour = tour.borrow();
        for path in &tour.shots {
            println!("{path}");
        }
        let report = shots::report(&app.borrow());
        println!("{}", serde_json::to_string_pretty(&report).unwrap_or_default());
        if let Some(out) = &a.shots {
            let name = match a.headless {
                Some((w, h)) => format!("{w}x{h}"),
                None => "panel".into(),
            };
            let _ = std::fs::write(
                out.join(format!("{name}-numbers.json")),
                serde_json::to_string_pretty(&report).unwrap_or_default(),
            );
        }
        if let Some(e) = tour.failed() {
            return Err(format!("the tour stopped: {e}"));
        }
    }
    Ok(())
}
