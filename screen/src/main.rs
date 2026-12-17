//! lantern-screen: Lantern's screen, native. One program for every panel from the 2.8 inch SPI
//! display to the Touch Display 2, as a client of the service's local API (docs/local-api.md).
//! docs/native-ui.md is the design.

slint::include_modules!();

mod backlight;
mod bind;
mod button;
mod dither;
mod light;
mod link;
mod markdown;
mod media;
mod model;
mod platform;
mod shots;
mod sleep;

use bind::{App, Clock, Display, PictureRequest};
use std::cell::RefCell;
use std::path::PathBuf;
use std::rc::Rc;
use std::sync::mpsc;

const USAGE: &str = "\
lantern-screen: Lantern's screen

  lantern-screen [--window WxH]              a desktop window (development)
  lantern-screen --fb /dev/fb1               a Linux framebuffer (fbtft)
  lantern-screen --headless WxH --shots DIR  a tour against the service, as PNGs

Options:
  --url URL           the service's start URL (default: the file below)
  --url-file PATH     where the start URL is (default /run/lantern/start-url, or $LANTERN_URL_FILE)
  --scale S           logical pixel size in physical pixels (headless and framebuffer; default 1)
  --depth 16|32       colour depth (headless; a framebuffer says its own)
  --fps N             frames a second at most (default 30 on 16-bit, 60 otherwise)
  --backlight NAME    a backlight in /sys/class/backlight, a path to one, or none
  --clock HH:MM       show this time (screenshots)
";

struct Args {
    url: Option<String>,
    url_file: String,
    window: Option<(u32, u32)>,
    headless: Option<(u32, u32)>,
    fb: Option<String>,
    scale: f32,
    depth: u32,
    fps: Option<u32>,
    backlight: Option<String>,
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
        scale: 1.0,
        depth: 32,
        fps: None,
        backlight: None,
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
            "--scale" => a.scale = value()?.parse().map_err(|_| "--scale: a number")?,
            "--depth" => a.depth = value()?.parse().map_err(|_| "--depth: 16 or 32")?,
            "--fps" => a.fps = Some(value()?.parse().map_err(|_| "--fps: a number")?),
            "--backlight" => a.backlight = Some(value()?),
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
    if a.shots.is_some() && a.headless.is_none() {
        return Err("--shots needs --headless WxH".into());
    }
    Ok(a)
}

thread_local! {
    static APP: RefCell<Option<Rc<RefCell<App>>>> = const { RefCell::new(None) };
}

fn with_app(f: impl FnOnce(&Rc<RefCell<App>>)) {
    APP.with(|a| {
        if let Some(app) = a.borrow().as_ref() {
            f(app)
        }
    });
}

fn main() {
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

fn run(a: Args) -> Result<(), String> {
    // Where the service is: a fixed URL, or the file the service writes at start (read again on
    // every reconnection, since the token changes when the service restarts).
    let fixed = a.url.clone();
    let file = a.url_file.clone();
    let endpoint = move || match &fixed {
        Some(url) => link::Endpoint::parse(url),
        None => link::Endpoint::from_file(&file),
    };

    // The platform: our own for a framebuffer or screenshots, Slint's window otherwise.
    let mut display = Display { width: 640.0, height: 360.0, scale: 1.0, depth16: false, fps: 60 };
    let mut light_backlight = None;
    if let Some(path) = &a.fb {
        let fb = platform::Fbdev::open(path)?;
        let depth16 = fb.depth16();
        let fps = a.fps.unwrap_or(if depth16 { 30 } else { 60 });
        display = Display {
            width: fb.width as f32 / a.scale,
            height: fb.height as f32 / a.scale,
            scale: a.scale,
            depth16,
            fps,
        };
        let (w, h) = (fb.width, fb.height);
        let p = platform::DeskPlatform::new(w, h, a.scale, depth16, fps, platform::Sink::Fbdev(fb));
        slint::platform::set_platform(Box::new(p)).map_err(|e| e.to_string())?;
        if a.backlight.as_deref() != Some("none") {
            light_backlight = backlight::Backlight::find(a.backlight.as_deref());
        }
    } else if let Some((w, h)) = a.headless {
        let depth16 = a.depth == 16;
        let fps = a.fps.unwrap_or(if depth16 { 30 } else { 60 });
        display = Display { width: w as f32 / a.scale, height: h as f32 / a.scale, scale: a.scale, depth16, fps };
        let p = platform::DeskPlatform::new(w, h, a.scale, depth16, fps, platform::Sink::Memory);
        slint::platform::set_platform(Box::new(p)).map_err(|e| e.to_string())?;
    } else if cfg!(not(feature = "window")) {
        return Err("built without a desktop window: use --fb or --headless".into());
    }

    let ui = AppWindow::new().map_err(|e| e.to_string())?;
    if a.fb.is_none() && a.headless.is_none() {
        let (w, h) = a.window.unwrap_or((640, 360));
        ui.window().set_size(slint::LogicalSize::new(w as f32, h as f32));
        display =
            Display { width: w as f32, height: h as f32, scale: ui.window().scale_factor(), depth16: false, fps: 60 };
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

    // Touches and keys taken by something on screen still keep it awake.
    #[cfg(feature = "window")]
    if a.fb.is_none() && a.headless.is_none() {
        use slint::winit_030::{winit::event::WindowEvent, EventResult, WinitWindowAccessor};
        ui.window().on_winit_window_event(|_, event| {
            if matches!(event, WindowEvent::MouseInput { .. } | WindowEvent::Touch(_) | WindowEvent::MouseWheel { .. })
            {
                with_app(|app| app.borrow_mut().activity());
            }
            EventResult::Propagate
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

    let tour = a.shots.as_ref().map(|out| {
        let _ = std::fs::create_dir_all(out);
        let prefix = match a.headless {
            Some((w, h)) => format!("{w}x{h}"),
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
            if let Some((w, h)) = a.headless {
                let _ = std::fs::write(
                    out.join(format!("{w}x{h}-numbers.json")),
                    serde_json::to_string_pretty(&report).unwrap_or_default(),
                );
            }
        }
        if let Some(e) = tour.failed() {
            return Err(format!("the tour stopped: {e}"));
        }
    }
    Ok(())
}
