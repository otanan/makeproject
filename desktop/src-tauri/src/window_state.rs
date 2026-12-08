//! Native window preferences, separate from templates and library locations.
//!
//! Geometry uses logical points. On macOS both monitor and window positions are
//! reported in physical pixels at their own scale factors, so dividing each by
//! its own scale preserves the common AppKit coordinate space on mixed-DPI Macs.
use serde::{Deserialize, Serialize};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{mpsc, Mutex};
use std::time::{Duration, Instant};
use tauri::{LogicalPosition, LogicalSize, Manager, Window, WindowEvent};

const DEBOUNCE: Duration = Duration::from_millis(500);
const MIN_WIDTH: f64 = 1000.0;
const MIN_HEIGHT: f64 = 680.0;

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Serialize)]
struct Rect {
    x: f64,
    y: f64,
    width: f64,
    height: f64,
}

impl Rect {
    fn valid(self) -> bool {
        [self.x, self.y, self.width, self.height].iter().all(|n| n.is_finite())
            && self.width > 0.0 && self.height > 0.0
            && self.x.abs() < 1_000_000.0 && self.y.abs() < 1_000_000.0
            && self.width < 100_000.0 && self.height < 100_000.0
    }

    fn overlap(self, other: Self) -> f64 {
        ((self.x + self.width).min(other.x + other.width) - self.x.max(other.x)).max(0.0)
            * ((self.y + self.height).min(other.y + other.height) - self.y.max(other.y)).max(0.0)
    }
}

#[derive(Clone, Debug)]
struct Screen {
    name: Option<String>,
    work: Rect,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Serialize)]
struct SavedWindow {
    version: u8,
    // Size is the content area; position is the outer frame's top-left corner.
    normal: Rect,
    maximized: bool,
    monitor_name: Option<String>,
    monitor_work_area: Option<Rect>,
}

impl SavedWindow {
    fn valid(&self) -> bool {
        self.version == 1 && self.normal.valid()
            && self.monitor_work_area.map(Rect::valid).unwrap_or(true)
    }
}

#[derive(Clone, Debug)]
struct Placement {
    saved: SavedWindow,
    minimum: (f64, f64),
}

fn placement(saved: &SavedWindow, screens: &[Screen], primary: usize, frame: (f64, f64)) -> Option<Placement> {
    if !saved.valid() || screens.is_empty() { return None; }
    let name_matches: Vec<usize> = screens.iter().enumerate()
        .filter_map(|(index, screen)| (saved.monitor_name.is_some() && screen.name == saved.monitor_name).then_some(index))
        .collect();
    let named = name_matches.into_iter().min_by(|a, b| {
        let distance = |index: usize| saved.monitor_work_area.map(|old| {
            let new = screens[index].work;
            (new.x - old.x).abs() + (new.y - old.y).abs() + (new.width - old.width).abs() + (new.height - old.height).abs()
        }).unwrap_or(0.0);
        distance(*a).total_cmp(&distance(*b))
    });
    let visible = screens.iter().enumerate().filter_map(|(index, screen)| {
        let area = saved.normal.overlap(screen.work);
        (area > 0.0).then_some((index, area))
    }).max_by(|a, b| a.1.total_cmp(&b.1)).map(|(index, _)| index);
    let index = named.or(visible).unwrap_or(primary.min(screens.len() - 1));
    let screen = &screens[index];
    let work = screen.work;
    let max_width = (work.width - frame.0.max(0.0)).max(1.0);
    let max_height = (work.height - frame.1.max(0.0)).max(1.0);
    let minimum = (MIN_WIDTH.min(max_width), MIN_HEIGHT.min(max_height));
    let width = saved.normal.width.clamp(minimum.0, max_width);
    let height = saved.normal.height.clamp(minimum.1, max_height);
    let (x, y) = if named.is_some() {
        saved.monitor_work_area.map(|old| (work.x + saved.normal.x - old.x, work.y + saved.normal.y - old.y))
            .unwrap_or((saved.normal.x, saved.normal.y))
    } else if visible.is_some() {
        (saved.normal.x, saved.normal.y)
    } else {
        (work.x + (max_width - width) / 2.0, work.y + (max_height - height) / 2.0)
    };
    Some(Placement {
        saved: SavedWindow {
            version: 1,
            normal: Rect {x: x.clamp(work.x, work.x + max_width - width), y: y.clamp(work.y, work.y + max_height - height), width, height},
            maximized: saved.maximized,
            monitor_name: screen.name.clone(),
            monitor_work_area: Some(work),
        },
        minimum,
    })
}

fn screen(monitor: &tauri::Monitor) -> Screen {
    let scale = monitor.scale_factor();
    let work = monitor.work_area();
    Screen {name: monitor.name().cloned(), work: Rect {
        x: work.position.x as f64 / scale,
        y: work.position.y as f64 / scale,
        width: work.size.width as f64 / scale,
        height: work.size.height as f64 / scale,
    }}
}

fn snapshot(window: &Window) -> Option<SavedWindow> {
    if window.is_minimized().ok()? || window.is_fullscreen().ok()? { return None; }
    let scale = window.scale_factor().ok()?;
    if !scale.is_finite() || scale <= 0.0 { return None; }
    let position = window.outer_position().ok()?.to_logical::<f64>(scale);
    let size = window.inner_size().ok()?.to_logical::<f64>(scale);
    let current = window.current_monitor().ok().flatten().map(|monitor| screen(&monitor));
    let saved = SavedWindow {
        version: 1,
        normal: Rect {x: position.x, y: position.y, width: size.width, height: size.height},
        maximized: window.is_maximized().ok()?,
        monitor_name: current.as_ref().and_then(|screen| screen.name.clone()),
        monitor_work_area: current.map(|screen| screen.work),
    };
    saved.valid().then_some(saved)
}

fn atomic_write(path: &Path, state: &SavedWindow) -> Result<(), String> {
    if !state.valid() { return Err("Invalid native window geometry".into()); }
    let parent = path.parent().ok_or("Window state has no parent directory")?;
    fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    let name = path.file_name().ok_or("Window state has no filename")?.to_string_lossy();
    let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_err(|error| error.to_string())?.as_nanos();
    let temporary = parent.join(format!(".{name}.{}.{nonce}.tmp", std::process::id()));
    let mut created = false;
    let result = (|| {
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let mut file = options.open(&temporary).map_err(|error| error.to_string())?;
        created = true;
        let mut data = serde_json::to_vec_pretty(state).map_err(|error| error.to_string())?;
        data.push(b'\n');
        file.write_all(&data).map_err(|error| error.to_string())?;
        file.sync_all().map_err(|error| error.to_string())?;
        fs::rename(&temporary, path).map_err(|error| error.to_string())?;
        if let Ok(directory) = fs::File::open(parent) { let _ = directory.sync_all(); }
        Ok(())
    })();
    if result.is_err() && created { let _ = fs::remove_file(temporary); }
    result
}

enum Message {
    Save(SavedWindow),
    Flush(mpsc::Sender<()>),
    Stop(mpsc::Sender<()>),
}

fn writer(path: PathBuf, receiver: mpsc::Receiver<Message>) {
    let mut pending = None;
    loop {
        let message = if pending.is_some() {
            match receiver.recv_timeout(DEBOUNCE) {
                Ok(message) => Some(message),
                Err(mpsc::RecvTimeoutError::Timeout) => None,
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
        } else { match receiver.recv() {Ok(message) => Some(message), Err(_) => break} };
        match message {
            Some(Message::Save(state)) => pending = Some(state),
            message => {
                if let Some(state) = pending.take() {
                    if let Err(error) = atomic_write(&path, &state) { eprintln!("Could not save native window preferences: {error}"); }
                }
                match message {
                    Some(Message::Flush(done)) => { let _ = done.send(()); }
                    Some(Message::Stop(done)) => { let _ = done.send(()); break; }
                    _ => {}
                }
            }
        }
    }
    if let Some(state) = pending { let _ = atomic_write(&path, &state); }
}

struct StateData {
    latest: Option<SavedWindow>,
    ignore_until: Instant,
}

pub struct WindowState {
    sender: Option<mpsc::Sender<Message>>,
    thread: Mutex<Option<std::thread::JoinHandle<()>>>,
    data: Mutex<StateData>,
    test_path: Option<PathBuf>,
}

pub fn is_test_launch() -> bool {
    std::env::var_os("MAKEPROJECT_LAB_WINDOW_TEST_STATE").is_some()
}

fn test_path(path: &Path) -> Option<PathBuf> {
    if !path.is_absolute() || path.file_name().is_none() || path.is_symlink() { return None; }
    let parent = path.parent()?.canonicalize().ok()?;
    let allowed = [std::env::temp_dir(), PathBuf::from("/private/tmp")].iter()
        .filter_map(|root| root.canonicalize().ok()).any(|root| parent.starts_with(root));
    allowed.then(|| parent.join(path.file_name().unwrap()))
}

fn state_path(app: &tauri::App) -> Option<PathBuf> {
    if let Some(path) = std::env::var_os("MAKEPROJECT_LAB_WINDOW_TEST_STATE") {
        return test_path(Path::new(&path));
    }
    if std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").is_some()
        || std::env::var_os("MAKEPROJECT_LAB_BENCH_REPORT").is_some()
        || std::env::var_os("MAKEPROJECT_LAB_DATA_DIR").is_some()
        || std::env::var_os("MAKEPROJECT_LIBRARY_DIR").is_some() {
        return None;
    }
    app.path().app_config_dir().ok().map(|directory| directory.join("window-state.json"))
}

impl WindowState {
    fn new(path: Option<PathBuf>, test: bool) -> Self {
        let saved = path.as_ref().and_then(|path| {
            if path.is_symlink() || fs::metadata(path).ok()?.len() > 16 * 1024 { return None; }
            let bytes = fs::read(path).ok()?;
            if bytes.len() > 16 * 1024 { return None; }
            let saved: SavedWindow = serde_json::from_slice(&bytes).ok()?;
            saved.valid().then_some(saved)
        });
        let (sender, thread) = if let Some(path) = path.as_ref() {
            let (sender, receiver) = mpsc::channel();
            let path = path.clone();
            (Some(sender), Some(std::thread::spawn(move || writer(path, receiver))))
        } else {(None, None)};
        Self {sender, thread: Mutex::new(thread), data: Mutex::new(StateData {latest: saved, ignore_until: Instant::now()}),
            test_path: if test {path} else {None}}
    }

    fn queue(&self, next: SavedWindow) {
        let mut data = self.data.lock().unwrap();
        if data.latest.as_ref() == Some(&next) { return; }
        data.latest = Some(next.clone());
        if let Some(sender) = &self.sender { let _ = sender.send(Message::Save(next)); }
    }

    pub fn flush(&self) {
        if let Some(sender) = &self.sender {
            let (done, receiver) = mpsc::channel();
            if sender.send(Message::Flush(done)).is_ok() { let _ = receiver.recv_timeout(Duration::from_secs(2)); }
        }
    }

    pub fn stop(&self) {
        if let Some(sender) = &self.sender {
            let (done, receiver) = mpsc::channel();
            if sender.send(Message::Stop(done)).is_ok() { let _ = receiver.recv_timeout(Duration::from_secs(2)); }
        }
        if let Some(thread) = self.thread.lock().unwrap().take() { let _ = thread.join(); }
    }

    fn capture(&self, window: &Window, force: bool) {
        if self.sender.is_none() { return; }
        if !force && Instant::now() < self.data.lock().unwrap().ignore_until { return; }
        if let Some(mut next) = snapshot(window) {
            if next.maximized {
                if let Some(previous) = self.data.lock().unwrap().latest.as_ref() {
                    next.normal = previous.normal;
                    // A maximized display may differ from the previous normal
                    // frame's display. Preserve the normal frame's association.
                    next.monitor_name = previous.monitor_name.clone();
                    next.monitor_work_area = previous.monitor_work_area;
                }
            }
            self.queue(next);
        }
        if let Some(path) = &self.test_path {
            let _ = fs::write(path.with_extension("report.json"), serde_json::to_vec_pretty(&self.report(window)).unwrap());
        }
    }

    fn report(&self, window: &Window) -> serde_json::Value {
        let state = self.data.lock().unwrap().latest.clone();
        serde_json::json!({
            "saved": state,
            "actual": snapshot(window),
            "minimized": window.is_minimized().ok(),
            "fullscreen": window.is_fullscreen().ok(),
            "monitors": window.available_monitors().ok().unwrap_or_default().iter().map(|monitor| {
                let item = screen(monitor);
                serde_json::json!({"name": item.name, "work": item.work, "scale": monitor.scale_factor()})
            }).collect::<Vec<_>>()
        })
    }

}

pub fn setup(app: &mut tauri::App) {
    let store = WindowState::new(state_path(app), is_test_launch());
    let enabled = store.sender.is_some();
    app.manage(store);
    if !enabled { return; }
    let Some(webview) = app.get_webview_window("main") else { return; };
    let view: &tauri::Webview = webview.as_ref();
    let window = view.window();
    let store = app.state::<WindowState>();
    let previous = store.data.lock().unwrap().latest.clone().or_else(|| snapshot(&window));
    if let Some(previous) = previous {
        let monitors = window.available_monitors().unwrap_or_default();
        let screens: Vec<_> = monitors.iter().map(screen).filter(|screen| screen.work.valid()).collect();
        let primary = window.primary_monitor().ok().flatten().map(|monitor| screen(&monitor))
            .and_then(|primary| screens.iter().position(|screen| screen.work == primary.work)).unwrap_or(0);
        let scale = window.scale_factor().unwrap_or(1.0);
        let inner = window.inner_size().ok().map(|size| size.to_logical::<f64>(scale));
        let outer = window.outer_size().ok().map(|size| size.to_logical::<f64>(scale));
        let frame = inner.zip(outer).map(|(inner, outer)| (outer.width - inner.width, outer.height - inner.height)).unwrap_or((0.0, 0.0));
        if let Some(plan) = placement(&previous, &screens, primary, frame) {
            store.data.lock().unwrap().ignore_until = Instant::now() + Duration::from_millis(250);
            let _ = window.set_min_size(Some(LogicalSize::new(plan.minimum.0, plan.minimum.1)));
            let _ = window.set_size(LogicalSize::new(plan.saved.normal.width, plan.saved.normal.height));
            let _ = window.set_position(LogicalPosition::new(plan.saved.normal.x, plan.saved.normal.y));
            store.queue(plan.saved.clone());
            if plan.saved.maximized { let _ = window.maximize(); }
        }
    }
    if is_test_launch() {
        let handle = app.handle().clone();
        std::thread::spawn(move || run_window_fixture(handle));
    }

}

// This one-shot controller exists only for an explicit disposable window-state
// fixture. Normal app/test/benchmark launches never create its thread or timers.
fn run_window_fixture(handle: tauri::AppHandle) {
    std::thread::sleep(Duration::from_millis(450));
    let exercise = std::env::var_os("MAKEPROJECT_LAB_WINDOW_TEST_EXERCISE").is_some();
    let actions: &[&str] = if exercise { &["normal", "maximized", "restored", "minimized", "shown"] } else { &["initial"] };
    let mut reports = Vec::new();
    for action in actions {
        if *action != "initial" {
            let callback_handle = handle.clone();
            let action = *action;
            let (send, receive) = mpsc::channel();
            if handle.run_on_main_thread(move || {
                if let Some(window) = callback_handle.get_webview_window("main") {
                    let result = match action {
                        "normal" => window.unmaximize().and_then(|_| window.set_size(LogicalSize::new(1180.0, 730.0)))
                            .and_then(|_| window.set_position(LogicalPosition::new(92.0, 96.0))),
                        "maximized" => window.maximize(),
                        "restored" => window.unmaximize(),
                        "minimized" => window.minimize(),
                        "shown" => window.unminimize(),
                        _ => Ok(()),
                    };
                    let _ = send.send(result.map_err(|error| error.to_string()));
                }
            }).is_err() { return; }
            if !matches!(receive.recv_timeout(Duration::from_secs(3)), Ok(Ok(()))) { return; }
            std::thread::sleep(Duration::from_millis(450));
        }
        let callback_handle = handle.clone();
        let (send, receive) = mpsc::channel();
        if handle.run_on_main_thread(move || {
            if let Some(webview) = callback_handle.get_webview_window("main") {
                let view: &tauri::Webview = webview.as_ref();
                let window = view.window();
                let store = callback_handle.state::<WindowState>();
                store.capture(&window, true);
                let _ = send.send(store.report(&window));
            }
        }).is_err() { return; }
        let Ok(report) = receive.recv_timeout(Duration::from_secs(3)) else { return; };
        reports.push(serde_json::json!({"step": action, "report": report}));
    }
    if exercise {
        if let Some(path) = &handle.state::<WindowState>().test_path {
            let _ = fs::write(path.with_extension("sequence.json"), serde_json::to_vec_pretty(&reports).unwrap());
        }
    }
}

pub fn event(window: &Window, event: &WindowEvent) {
    if window.label() != "main" { return; }
    let Some(store) = window.app_handle().try_state::<WindowState>() else { return; };
    if matches!(event, WindowEvent::Moved(_) | WindowEvent::Resized(_) | WindowEvent::ScaleFactorChanged {..}
        | WindowEvent::Focused(false) | WindowEvent::CloseRequested {..}) {
        store.capture(window, matches!(event, WindowEvent::CloseRequested {..}));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn screen_at(name: &str, x: f64, y: f64, width: f64, height: f64) -> Screen {
        Screen {name: Some(name.into()), work: Rect {x, y, width, height}}
    }
    fn saved(normal: Rect) -> SavedWindow {
        SavedWindow {version: 1, normal, maximized: false, monitor_name: None, monitor_work_area: None}
    }
    fn fixture() -> PathBuf {
        let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let root = std::env::temp_dir().join(format!("makeproject-window-test-{}-{nonce}", std::process::id()));
        fs::create_dir(&root).unwrap();
        root
    }

    #[test]
    fn missing_monitor_centers_and_clamps_to_primary_work_area() {
        let screens = [screen_at("Laptop", 0.0, 38.0, 1440.0, 812.0)];
        let state = saved(Rect {x: -9000.0, y: 4000.0, width: 1700.0, height: 1200.0});
        let plan = placement(&state, &screens, 0, (0.0, 28.0)).unwrap();
        assert_eq!(plan.saved.normal, Rect {x: 0.0, y: 38.0, width: 1440.0, height: 784.0});
        assert_eq!(plan.minimum, (1000.0, 680.0));
    }

    #[test]
    fn monitor_relocation_preserves_logical_offset_and_size() {
        let old = Rect {x: 1440.0, y: 20.0, width: 2560.0, height: 1400.0};
        let state = SavedWindow {monitor_name: Some("External".into()), monitor_work_area: Some(old),
            ..saved(Rect {x: 1500.0, y: 60.0, width: 1200.0, height: 800.0})};
        let screens = [screen_at("Laptop", 0.0, 38.0, 1440.0, 812.0), screen_at("External", -2560.0, 25.0, 2560.0, 1400.0)];
        let plan = placement(&state, &screens, 0, (0.0, 0.0)).unwrap();
        assert_eq!(plan.saved.normal, Rect {x: -2500.0, y: 65.0, width: 1200.0, height: 800.0});
    }

    #[test]
    fn small_displays_reduce_minimum_without_hiding_window_controls() {
        let state = saved(Rect {x: 10.0, y: -2.0, width: 1440.0, height: 960.0});
        let plan = placement(&state, &[screen_at("Small", 0.0, 24.0, 800.0, 576.0)], 0, (0.0, 28.0)).unwrap();
        assert_eq!(plan.minimum, (800.0, 548.0));
        assert_eq!(plan.saved.normal, Rect {x: 0.0, y: 24.0, width: 800.0, height: 548.0});
    }

    #[test]
    fn duplicate_monitor_names_prefer_saved_display_geometry() {
        let old = Rect {x: 1920.0, y: 20.0, width: 1920.0, height: 1040.0};
        let state = SavedWindow {monitor_name: Some("Same model".into()), monitor_work_area: Some(old),
            ..saved(Rect {x: 2100.0, y: 90.0, width: 1200.0, height: 700.0})};
        let screens = [screen_at("Same model", 0.0, 20.0, 1920.0, 1040.0), screen_at("Same model", 1920.0, 20.0, 1920.0, 1040.0)];
        assert_eq!(placement(&state, &screens, 0, (0.0, 0.0)).unwrap().saved.normal, state.normal);
    }

    #[test]
    fn invalid_geometry_and_unknown_versions_are_ignored() {
        let mut state = saved(Rect {x: 0.0, y: 0.0, width: 1000.0, height: 700.0});
        state.version = 2;
        assert!(placement(&state, &[screen_at("Main", 0.0, 20.0, 1440.0, 900.0)], 0, (0.0, 0.0)).is_none());
        state.version = 1; state.normal.width = f64::NAN;
        assert!(!state.valid());
    }

    #[test]
    fn writer_debounces_and_flushes_latest_state_atomically() {
        let root = fixture();
        let path = root.join("window-state.json");
        let store = WindowState::new(Some(path.clone()), false);
        let mut state = saved(Rect {x: 50.0, y: 60.0, width: 1100.0, height: 720.0});
        store.queue(state.clone());
        state.normal.width = 1200.0;
        state.maximized = true;
        store.queue(state.clone());
        assert!(!path.exists());
        store.flush();
        assert_eq!(serde_json::from_slice::<SavedWindow>(&fs::read(&path).unwrap()).unwrap(), state);
        assert_eq!(fs::read_dir(&root).unwrap().count(), 1);
        store.stop();
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn test_override_rejects_non_temporary_and_relative_paths() {
        assert!(test_path(Path::new("window-state.json")).is_none());
        assert!(test_path(Path::new("/Users/otanan/Library/window-state.json")).is_none());
        let root = fixture();
        assert_eq!(test_path(&root.join("window-state.json")), Some(root.canonicalize().unwrap().join("window-state.json")));
        fs::remove_dir_all(root).unwrap();
    }
}
