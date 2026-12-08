use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{Emitter, Manager};
use tauri_plugin_dialog::DialogExt;

mod menus;
mod update_archive;
mod updater;
mod window_state;

struct BenchmarkClock(Instant);

// Startup diagnostics are opt-in and may only use an unrouted temporary
// library. They never display a window or write ordinary app preferences.
struct StartupProfile {
    report: Option<PathBuf>,
    setup_started_us: AtomicU64,
    setup_complete_us: AtomicU64,
}

struct StartupWindow {
    normal_launch: bool,
    reveal_pending: AtomicBool,
    readiness_requested_us: AtomicU64,
}

impl StartupWindow {
    fn begin_reveal(&self, profiling: bool, closing: bool) -> bool {
        !profiling && !closing && self.reveal_pending.swap(false, Ordering::SeqCst)
    }

    fn can_close_before_ready(&self) -> bool {
        self.normal_launch && self.readiness_requested_us.load(Ordering::SeqCst) == 0
    }
}

fn startup_background(appearance: &str) -> Result<tauri::window::Color, String> {
    match appearance {
        "dark" => Ok(tauri::window::Color(0x20, 0x21, 0x24, 255)),
        "light" => Ok(tauri::window::Color(255, 255, 255, 255)),
        _ => Err("The startup appearance must resolve to light or dark.".into()),
    }
}

fn validate_startup_profile(data_root: &Path, report: &Path) -> Result<PathBuf, String> {
    let temporary: Vec<PathBuf> = [std::env::temp_dir(), PathBuf::from("/private/tmp")].iter()
        .filter_map(|path| path.canonicalize().ok()).collect();
    let inside_temporary = |path: &Path| temporary.iter().any(|root| path.starts_with(root) && path != root);
    if !data_root.is_absolute() || data_root.is_symlink() || !data_root.is_dir() {
        return Err("Startup profiling requires an existing isolated temporary data directory.".into());
    }
    let data_root = data_root.canonicalize().map_err(|error| error.to_string())?;
    if !inside_temporary(&data_root) {
        return Err("Startup profiling cannot use the normal application library.".into());
    }
    for name in ["library-location.json", ".location-change.json"] {
        if std::fs::symlink_metadata(data_root.join(name)).is_ok() {
            return Err("Startup fixtures must not route to another library.".into());
        }
    }
    if !report.is_absolute() || report.file_name().is_none() || std::fs::symlink_metadata(report).is_ok() {
        return Err("Choose a new absolute path for the startup report.".into());
    }
    let parent = report.parent().ok_or("Startup report has no parent directory.")?
        .canonicalize().map_err(|error| error.to_string())?;
    if !inside_temporary(&parent) {
        return Err("Startup reports must be inside a temporary directory.".into());
    }
    Ok(parent.join(report.file_name().unwrap()))
}

fn startup_profile_path() -> Result<Option<PathBuf>, String> {
    let Some(report) = std::env::var_os("MAKEPROJECT_LAB_STARTUP_REPORT") else {return Ok(None);};
    let data_root = std::env::var_os("MAKEPROJECT_LAB_DATA_DIR")
        .ok_or("Startup profiling requires MAKEPROJECT_LAB_DATA_DIR.")?;
    if ["MAKEPROJECT_LAB_BENCH_REPORT", "MAKEPROJECT_LAB_TEST_REPORT", "MAKEPROJECT_LAB_WINDOW_TEST_STATE"]
        .iter().any(|name| std::env::var_os(name).is_some()) {
        return Err("Startup profiling must run separately from interactive native tests.".into());
    }
    validate_startup_profile(Path::new(&data_root), Path::new(&report)).map(Some)
}

// This uses the ordinary hidden-window readiness path, but only with explicit
// native diagnostics and three validated disposable library roots.
fn first_run_test_enabled() -> bool {
    std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").is_some()
        && std::env::var("MAKEPROJECT_MIGRATION_ENABLED").as_deref() == Ok("1")
        && std::env::var_os("MAKEPROJECT_PYQT_SOURCE_DIR").is_some()
        && std::env::var_os("MAKEPROJECT_LAB_SOURCE_DIR").is_some()
}

fn validate_first_run_test() -> Result<bool, String> {
    if !first_run_test_enabled() {return Ok(false);}
    let report = std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").unwrap();
    let target = std::env::var_os("MAKEPROJECT_LIBRARY_DIR")
        .or_else(|| std::env::var_os("MAKEPROJECT_LAB_DATA_DIR"))
        .ok_or("First-run tests require an explicit temporary destination.")?;
    for path in [target, std::env::var_os("MAKEPROJECT_PYQT_SOURCE_DIR").unwrap(),
            std::env::var_os("MAKEPROJECT_LAB_SOURCE_DIR").unwrap()] {
        validate_startup_profile(Path::new(&path), Path::new(&report))?;
    }
    Ok(true)
}

const PREVIEW_TIMEOUT: Duration = Duration::from_secs(2);
const MAX_REQUEST_BYTES: usize = 16 * 1024 * 1024;

struct Worker {
    child: Child,
    input: Option<ChildStdin>,
    durable: bool,
    stopped: bool,
    replies: mpsc::Receiver<Result<Value, String>>,
}

impl Worker {
    fn launch(resources: &Path, service_root: Option<&Path>) -> Result<Self, String> {
        Self::launch_with_root(resources, service_root, None)
    }

    fn launch_with_root(resources: &Path, service_root: Option<&Path>, preview_root: Option<&Path>) -> Result<Self, String> {
        let executable = if cfg!(windows) {
            "makeproject-prototype-worker.exe"
        } else {
            "makeproject-prototype-worker"
        };
        let packaged = resources.join("worker").join(executable);
        let mut command = if packaged.is_file() && std::env::var("MAKEPROJECT_PROTOTYPE_SOURCE").as_deref() != Ok("1") {
            Command::new(packaged)
        } else {
            let script = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../backend/worker.py");
            if !script.is_file() {
                return Err("The Python worker is missing from this app bundle.".into());
            }
            let interpreter = std::env::var_os("MAKEPROJECT_PROTOTYPE_PYTHON")
                .map(PathBuf::from)
                .unwrap_or_else(|| {
                    let homebrew = PathBuf::from("/opt/homebrew/bin/python3.14");
                    if homebrew.is_file() { homebrew } else { PathBuf::from("python3") }
                });
            let mut command = Command::new(interpreter);
            command.arg("-u").arg(script);
            command
        };
        if let Some(root) = service_root {
            command.arg("--service").env("MAKEPROJECT_LAB_DATA_DIR", root);
            // Existing production users get a reviewed, copy-only migration.
            // Diagnostics and explicit test roots must never scan live sources.
            let migration = std::env::var("MAKEPROJECT_MIGRATION_ENABLED").unwrap_or_else(|_| {
                let isolated = ["MAKEPROJECT_LIBRARY_DIR", "MAKEPROJECT_LAB_DATA_DIR",
                    "MAKEPROJECT_LAB_STARTUP_REPORT", "MAKEPROJECT_LAB_TEST_REPORT",
                    "MAKEPROJECT_LAB_BENCH_REPORT", "MAKEPROJECT_LAB_WINDOW_TEST_STATE"]
                    .iter().any(|key| std::env::var_os(key).is_some());
                if isolated { "0".into() } else { "1".into() }
            });
            command.env("MAKEPROJECT_MIGRATION_ENABLED", migration);
        } else if let Some(root) = preview_root {
            command.env("MAKEPROJECT_LAB_DATA_DIR", root);
        }
        command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::inherit());
        command.env("PYTHONUNBUFFERED", "1");
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            command.process_group(0);
        }
        let mut child = command.spawn().map_err(|error| format!("Could not start Python: {error}"))?;
        let input = child.stdin.take().ok_or("Python stdin was not available")?;
        let output = child.stdout.take().ok_or("Python stdout was not available")?;
        let (sender, replies) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(output).lines() {
                let result = line
                    .map_err(|error| error.to_string())
                    .and_then(|text| serde_json::from_str(&text).map_err(|error| error.to_string()));
                if sender.send(result).is_err() { break; }
            }
        });
        Ok(Self { child, input: Some(input), replies, durable: service_root.is_some(), stopped: false })
    }

    fn terminate(&mut self) {
        if self.stopped { return; }
        #[cfg(unix)]
        unsafe {
            // The worker has its own process group. Stop subprocesses spawned by
            // a timed-out snippet as well as its interpreter.
            libc::kill(-(self.child.id() as i32), libc::SIGKILL);
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        self.stopped = true;
    }

    fn finish(&mut self) {
        if self.stopped { return; }
        // EOF is processed after the active request. Durable writes are never
        // aborted by dropping a supervisor or by an orderly app shutdown.
        self.input.take();
        let _ = self.child.wait();
        self.stopped = true;
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        if self.durable { self.finish(); } else { self.terminate(); }
    }
}

#[derive(Clone, Default)]
struct PreviewSupervisor {
    worker: Arc<Mutex<Option<Worker>>>,
    sequence: Arc<AtomicU64>,
    paused: Arc<AtomicBool>,
}

fn failure(request: &Value, message: &str, started: Instant) -> Value {
    json!({
        "revision": request.get("revision").and_then(Value::as_u64).unwrap_or(0),
        "tree": [],
        "elapsed_ms": started.elapsed().as_secs_f64() * 1000.0,
        "error": {"message": message},
    })
}

impl PreviewSupervisor {
    fn execute(&self, request: Value, token: u64, resources: PathBuf, data_root: PathBuf) -> Value {
        let started = Instant::now();
        let mut slot = match self.worker.lock() {
            Ok(slot) => slot,
            Err(_) => return failure(&request, "The preview worker could not be accessed.", started),
        };
        if self.paused.load(Ordering::SeqCst) {
            return failure(&request, "Previews are paused while the update installs.", started);
        }
        if self.sequence.load(Ordering::SeqCst) != token {
            return failure(&request, "Preview superseded by a newer edit.", started);
        }
        let mut payload = match serde_json::to_vec(&request) {
            Ok(payload) => payload,
            Err(error) => return failure(&request, &error.to_string(), started),
        };
        if payload.len() > MAX_REQUEST_BYTES {
            return failure(&request, "Preview snapshot exceeds the 16 MB prototype limit.", started);
        }
        payload.push(b'\n');
        if slot.is_none() {
            match Worker::launch_with_root(&resources, None, Some(&data_root)) {
                Ok(worker) => *slot = Some(worker),
                Err(error) => return failure(&request, &error, started),
            }
        }
        let worker = slot.as_mut().expect("Worker was initialized");
        if let Err(error) = worker.input.as_mut().expect("Worker stdin is open").write_all(&payload)
            .and_then(|_| worker.input.as_mut().unwrap().flush()) {
            *slot = None;
            return failure(&request, &format!("The Python worker stopped: {error}"), started);
        }
        loop {
            if self.sequence.load(Ordering::SeqCst) != token {
                *slot = None;
                return failure(&request, "Preview superseded by a newer edit.", started);
            }
            if started.elapsed() >= PREVIEW_TIMEOUT {
                *slot = None;
                return failure(&request, "Python preview exceeded 2 seconds and was stopped. Edit the snippet to try again.", started);
            }
            match slot.as_ref().unwrap().replies.recv_timeout(Duration::from_millis(10)) {
                Ok(Ok(result)) => return result,
                Ok(Err(error)) => {
                    *slot = None;
                    return failure(&request, &format!("Invalid Python response: {error}"), started);
                }
                Err(mpsc::RecvTimeoutError::Timeout) => {},
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    *slot = None;
                    return failure(&request, "The Python worker exited. The next edit will restart it.", started);
                }
            }
        }
    }

    fn stop(&self) {
        self.sequence.fetch_add(1, Ordering::SeqCst);
        if let Ok(mut slot) = self.worker.lock() { *slot = None; }
    }

    fn pause(&self) {self.paused.store(true, Ordering::SeqCst); self.stop();}
    fn resume(&self) {self.paused.store(false, Ordering::SeqCst);}
}

#[derive(Clone, Default)]
struct LibrarySupervisor {
    worker: Arc<Mutex<Option<Worker>>>,
    closing: Arc<AtomicBool>,
}

struct LibraryLocation(PathBuf);

#[derive(Default)]
struct ClosePolicy {
    approved: AtomicBool,
    closing: AtomicBool,
}

impl LibrarySupervisor {
    fn execute(&self, request: Value, resources: PathBuf, data_root: PathBuf) -> Result<Value, String> {
        if self.closing.load(Ordering::SeqCst) { return Err("The library is closing.".into()); }
        if request.get("version").and_then(Value::as_u64) != Some(1)
            || request.get("action").and_then(Value::as_str).is_none() {
            return Err("Invalid library protocol request.".into());
        }
        let mut payload = serde_json::to_vec(&request).map_err(|error| error.to_string())?;
        if payload.len() > MAX_REQUEST_BYTES { return Err("Library request exceeds the 16 MB limit.".into()); }
        payload.push(b'\n');
        // This lock serializes full transactions. It is unrelated to preview
        // cancellation, which owns a different worker and sequence counter.
        let mut slot = self.worker.lock().map_err(|_| "The library service is unavailable.")?;
        if self.closing.load(Ordering::SeqCst) { return Err("The library is closing.".into()); }
        Self::exchange(&mut slot, &payload, &resources, &data_root)
    }

    fn exchange(slot: &mut Option<Worker>, payload: &[u8], resources: &Path, data_root: &Path) -> Result<Value, String> {
        if slot.is_none() { *slot = Some(Worker::launch(resources, Some(data_root))?); }
        let worker = slot.as_mut().expect("Library worker initialized");
        let write = worker.input.as_mut().ok_or("Library stdin is closed")?
            .write_all(&payload).and_then(|_| worker.input.as_mut().unwrap().flush());
        if let Err(error) = write {
            *slot = None;
            return Err(format!("The library connection closed: {error}. Reload before retrying a save."));
        }
        // Durable operations have no preview timeout and are not retried: after
        // a lost response the caller must reload to discover any committed save.
        match worker.replies.recv() {
            Ok(Ok(response)) if response.get("ok").and_then(Value::as_bool).is_some() => Ok(response),
            Ok(Ok(_)) | Ok(Err(_)) => {
                *slot = None;
                Err("Invalid library response. Reload before retrying a save.".into())
            }
            Err(_) => {
                *slot = None;
                Err("The library service stopped. Reload before retrying a save.".into())
            }
        }
    }

    fn quiesce_for_update(&self, resources: PathBuf, data_root: PathBuf) -> Result<(), String> {
        // Hold the same transaction lock through the readiness check and EOF.
        // A command queued before the frontend froze cannot sneak in afterward.
        let mut slot = self.worker.lock().map_err(|_| "The library service is unavailable.")?;
        if self.closing.swap(true, Ordering::SeqCst) {return Err("The library is already closing.".into());}
        let result = (|| {
            let location = Self::exchange(&mut slot, b"{\"version\":1,\"action\":\"get_location\"}\n", &resources, &data_root)?;
            let token = location.get("data").and_then(|value| value.get("token")).and_then(Value::as_str)
                .ok_or("Cannot identify the active library before installing.")?;
            let mut payload = serde_json::to_vec(&json!({"version": 1, "action": "prepare_update", "expectedLocation": token}))
                .map_err(|error| error.to_string())?;
            payload.push(b'\n');
            let response = Self::exchange(&mut slot, &payload, &resources, &data_root)?;
            if response.get("ok").and_then(Value::as_bool) != Some(true)
                || response.get("data").and_then(|data| data.get("ready")).and_then(Value::as_bool) != Some(true) {
                return Err(response.get("error").and_then(|error| error.get("message")).and_then(Value::as_str)
                    .unwrap_or("The library is not ready to install an update.").to_owned());
            }
            *slot = None;
            Ok(())
        })();
        if result.is_err() {self.closing.store(false, Ordering::SeqCst);}
        result
    }

    fn resume_after_update(&self) {self.closing.store(false, Ordering::SeqCst);}

    fn with_quiesced_update<T>(&self, preview: &PreviewSupervisor, resources: PathBuf, data_root: PathBuf,
        operation: impl FnOnce() -> Result<T, String>) -> Result<T, String> {
        self.quiesce_for_update(resources, data_root)?;
        preview.pause();
        struct ResumeOnFailure<'a> {service: &'a LibrarySupervisor, preview: &'a PreviewSupervisor, committed: bool}
        impl Drop for ResumeOnFailure<'_> {
            fn drop(&mut self) {if !self.committed {self.service.resume_after_update(); self.preview.resume();}}
        }
        let mut guard = ResumeOnFailure {service: self, preview, committed: false};
        let result = operation();
        guard.committed = result.is_ok();
        result
    }

    fn close(&self) {
        self.closing.store(true, Ordering::SeqCst);
        // Wait for a running transaction, then close stdin and reap the worker.
        if let Ok(mut slot) = self.worker.lock() { *slot = None; }
    }
}

#[tauri::command]
async fn library_request(
    request: Value,
    app: tauri::AppHandle,
    service: tauri::State<'_, LibrarySupervisor>,
    location: tauri::State<'_, LibraryLocation>,
) -> Result<Value, String> {
    let resources = app.path().resource_dir().map_err(|error| error.to_string())?;
    let data_root = location.0.clone();
    let service = service.inner().clone();
    tauri::async_runtime::spawn_blocking(move || service.execute(request, resources, data_root))
        .await.map_err(|error| error.to_string())?
}

#[tauri::command]
async fn choose_directory(app: tauri::AppHandle, title: Option<String>) -> Result<Option<String>, String> {
    let (sender, receiver) = tauri::async_runtime::channel(1);
    app.dialog().file().set_title(title.as_deref().unwrap_or("Choose an output folder")).pick_folder(move |folder| {
        let result = folder.map(|path| path.into_path().map(|path| path.to_string_lossy().into_owned())
            .map_err(|error| error.to_string())).transpose();
        let _ = sender.try_send(result);
    });
    let mut receiver = receiver;
    receiver.recv().await.ok_or_else(|| "The folder dialog closed unexpectedly.".to_owned())?
}

fn interpreter_selection(path: PathBuf) -> Result<String, String> {
    if !path.is_absolute() || !path.is_file() {
        return Err("Choose a Python executable file.".into());
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let metadata = std::fs::metadata(&path).map_err(|error| error.to_string())?;
        if metadata.permissions().mode() & 0o111 == 0 {
            return Err("This file is not executable. Choose your Python interpreter.".into());
        }
    }
    // Python installations commonly expose symlinks. Preserve the user's
    // chosen path so an interpreter upgrade can keep using that same link.
    Ok(path.to_string_lossy().into_owned())
}

#[tauri::command]
async fn choose_interpreter(app: tauri::AppHandle) -> Result<Option<String>, String> {
    let (sender, mut receiver) = tauri::async_runtime::channel(1);
    app.dialog().file().set_title("Choose a Python interpreter").pick_file(move |file| {
        let result = file.map(|path| path.into_path().map_err(|error| error.to_string())
            .and_then(interpreter_selection)).transpose();
        let _ = sender.try_send(result);
    });
    receiver.recv().await.ok_or_else(|| "The interpreter dialog closed unexpectedly.".to_owned())?
}

fn import_selection(paths: Option<Vec<tauri_plugin_dialog::FilePath>>) -> Result<Vec<String>, String> {
    paths.unwrap_or_default().into_iter().map(|path| path.into_path()
        .map(|path| path.to_string_lossy().into_owned())
        .map_err(|error| error.to_string())).collect()
}

#[tauri::command]
async fn choose_import_paths(kind: String, app: tauri::AppHandle) -> Result<Vec<String>, String> {
    let (sender, mut receiver) = tauri::async_runtime::channel(1);
    match kind.as_str() {
        "files" => app.dialog().file().set_title("Import files into MakeProject").pick_files(move |paths| {
            let _ = sender.try_send(import_selection(paths));
        }),
        "folder" => app.dialog().file().set_title("Import folders into MakeProject").pick_folders(move |paths| {
            let _ = sender.try_send(import_selection(paths));
        }),
        _ => return Err("Choose files or folders to import.".into()),
    }
    receiver.recv().await.ok_or_else(|| "The import dialog closed unexpectedly.".to_owned())?
}

#[cfg(test)]
fn resolve_library_path(data_root: &Path, collection: &str, path: &str) -> Result<PathBuf, String> {
    if collection != "files" && collection != "projects" {
        return Err("Unknown template library.".into());
    }
    if path.contains('\\') || path.chars().any(char::is_control)
        || (!path.is_empty() && path.split('/').any(|part| part.is_empty() || part == "." || part == "..")) {
        return Err("Choose a path inside the Lab library.".into());
    }
    let library = data_root.join("library");
    let root = library.join(collection);
    for item in [&library, &root] {
        let metadata = std::fs::symlink_metadata(item).map_err(|_| "The saved Lab library is unavailable.")?;
        if metadata.file_type().is_symlink() || !metadata.is_dir() {
            return Err("The saved Lab library is unavailable.".into());
        }
    }
    let canonical_root = root.canonicalize().map_err(|error| error.to_string())?;
    let mut target = root;
    if !path.is_empty() {
        for part in path.split('/') {
            target.push(part);
            let metadata = std::fs::symlink_metadata(&target).map_err(|_| "This item has not been saved in the Lab library.")?;
            if metadata.file_type().is_symlink() {
                return Err("Symbolic links cannot be revealed through the template library.".into());
            }
        }
    }
    let canonical = target.canonicalize().map_err(|error| error.to_string())?;
    if !canonical.starts_with(&canonical_root) {
        return Err("Choose a path inside the Lab library.".into());
    }
    Ok(canonical)
}

async fn reveal_active_library(
    collection: &str, path: &str, reveal_item: bool,
    app: tauri::AppHandle, service: LibrarySupervisor, data_root: PathBuf,
) -> Result<(), String> {
    let resources = app.path().resource_dir().map_err(|error| error.to_string())?;
    let request = json!({"version": 1, "action": "resolve_library_path", "collection": collection, "path": path});
    tauri::async_runtime::spawn_blocking(move || {
        let response = service.execute(request, resources, data_root)?;
        if response.get("ok").and_then(Value::as_bool) != Some(true) {
            return Err(response.pointer("/error/message").and_then(Value::as_str)
                .unwrap_or("The saved Lab library is unavailable.").to_owned());
        }
        let target = response.pointer("/data/path").and_then(Value::as_str)
            .ok_or("The library returned an invalid location.")?;
        if !Path::new(target).is_absolute() {return Err("The library location must be absolute.".into());}
        #[cfg(target_os = "macos")]
        {
            let mut command = Command::new("/usr/bin/open");
            if reveal_item {command.arg("-R");}
            let status = command.arg(target).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
                .status().map_err(|error| format!("Finder could not be opened: {error}"))?;
            if status.success() {Ok(())} else {Err("Finder could not open this item.".into())}
        }
        #[cfg(not(target_os = "macos"))]
        {let _ = (target, reveal_item); Err("Reveal in Finder is only available on macOS.".into())}
    }).await.map_err(|error| error.to_string())?
}

#[tauri::command]
async fn reveal_library_path(collection: String, path: String, app: tauri::AppHandle,
    service: tauri::State<'_, LibrarySupervisor>, location: tauri::State<'_, LibraryLocation>) -> Result<(), String> {
    reveal_active_library(&collection, &path, true, app, service.inner().clone(), location.0.clone()).await
}

#[cfg(test)]
fn resolve_library_root(data_root: &Path) -> Result<PathBuf, String> {
    if !data_root.is_absolute() {
        return Err("The Lab library location must be an absolute folder.".into());
    }
    let library = data_root.join("library");
    for path in [data_root, library.as_path()] {
        let metadata = std::fs::symlink_metadata(path).map_err(|_| "The saved Lab library is unavailable.")?;
        if metadata.file_type().is_symlink() || !metadata.is_dir() {
            return Err("The saved Lab library is unavailable.".into());
        }
    }
    library.canonicalize().map_err(|error| error.to_string())
}

#[tauri::command]
async fn reveal_library_root(app: tauri::AppHandle, service: tauri::State<'_, LibrarySupervisor>,
    location: tauri::State<'_, LibraryLocation>) -> Result<(), String> {
    reveal_active_library("root", "", false, app, service.inner().clone(), location.0.clone()).await
}

#[tauri::command]
async fn close_app(app: tauri::AppHandle, service: tauri::State<'_, LibrarySupervisor>) -> Result<(), String> {
    if app.state::<updater::UpdateState>().installing() {return Err("Wait for the update installation to finish before quitting.".into());}
    if app.state::<ClosePolicy>().closing.swap(true, Ordering::SeqCst) {return Ok(());}
    let service = service.inner().clone();
    if let Err(error) = tauri::async_runtime::spawn_blocking(move || service.close()).await {
        app.state::<ClosePolicy>().closing.store(false, Ordering::SeqCst);
        return Err(error.to_string());
    }
    app.state::<window_state::WindowState>().flush();
    app.state::<ClosePolicy>().approved.store(true, Ordering::SeqCst);
    app.exit(0);
    Ok(())
}

fn library_root(app: &tauri::App) -> Result<PathBuf, Box<dyn std::error::Error>> {
    if let Some(path) = std::env::var_os("MAKEPROJECT_LIBRARY_DIR").or_else(|| std::env::var_os("MAKEPROJECT_LAB_DATA_DIR")) {
        return Ok(PathBuf::from(path));
    }
    if std::env::var_os("MAKEPROJECT_LAB_BENCH_REPORT").is_some()
        || std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").is_some()
        || window_state::is_test_launch() {
        let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_nanos();
        return Ok(std::env::temp_dir().join(format!("makeproject-lab-test-{}-{nonce}", std::process::id())));
    }
    Ok(app.path().home_dir()?.join("Library/Application Support/MakeProject Library"))
}

#[tauri::command]
async fn preview(
    request: Value,
    app: tauri::AppHandle,
    supervisor: tauri::State<'_, PreviewSupervisor>,
    location: tauri::State<'_, LibraryLocation>,
) -> Result<Value, String> {
    let resources = app.path().resource_dir().map_err(|error| error.to_string())?;
    let supervisor = supervisor.inner().clone();
    let token = supervisor.sequence.fetch_add(1, Ordering::SeqCst) + 1;
    let data_root = location.0.clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.execute(request, token, resources, data_root))
        .await.map_err(|error| error.to_string())
}

#[tauri::command]
fn cancel_preview(supervisor: tauri::State<'_, PreviewSupervisor>) {
    supervisor.sequence.fetch_add(1, Ordering::SeqCst);
}

#[tauri::command]
fn runtime_info(app: tauri::AppHandle, supervisor: tauri::State<'_, PreviewSupervisor>, location: tauri::State<'_, LibraryLocation>,
    startup: tauri::State<'_, StartupProfile>, startup_window: tauri::State<'_, StartupWindow>, clock: tauri::State<'_, BenchmarkClock>) -> Value {
    let worker_pid = supervisor.worker.try_lock().ok()
        .and_then(|worker| worker.as_ref().map(|worker| worker.child.id()));
    json!({
        "host": "Tauri 2",
        "renderer": if cfg!(target_os = "macos") { "System WebKit (WKWebView)" } else { "System webview" },
        // The pinned Wry macOS backend forwards AppKit logical points. Other
        // backends report physical pixels as specified by Tauri's shared API.
        "native_drop_coordinates": if cfg!(target_os = "macos") { "logical" } else { "physical" },
        "host_pid": std::process::id(),
        "menu_commands": menus::manifest(),
        "library_data_dir": location.0,
        "worker_pid": worker_pid,
        "python_timeout_ms": PREVIEW_TIMEOUT.as_millis(),
        "startup_profile": startup.report.is_some(),
        "startup_host_elapsed_ms": clock.0.elapsed().as_secs_f64() * 1000.0,
        "startup_setup_complete_ms": startup.setup_complete_us.load(Ordering::SeqCst) as f64 / 1000.0,
        "native_test": std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").is_some(),
        "native_migration_test": first_run_test_enabled(),
        "startup_window_visible": app.get_webview_window("main").and_then(|window| window.is_visible().ok()),
        "startup_window_focused": app.get_webview_window("main").and_then(|window| window.is_focused().ok()),
        "startup_readiness_requested_us": startup_window.readiness_requested_us.load(Ordering::SeqCst),
        "native_test_output_dir": if std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").is_some() {
            std::env::var_os("MAKEPROJECT_LAB_TEST_OUTPUT_DIR").map(PathBuf::from)
        } else { None },
        "benchmark": std::env::var_os("MAKEPROJECT_LAB_BENCH_REPORT").is_some(),
        "benchmark_state": std::env::var_os("MAKEPROJECT_LAB_BENCH_FIXTURE")
            .and_then(|path| std::fs::read(path).ok())
            .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok()),
    })
}

fn reveal_startup_window(app: &tauri::AppHandle, background: Option<tauri::window::Color>, focus: bool) -> Result<(), String> {
    let state = app.state::<StartupWindow>();
    let profiling = app.state::<StartupProfile>().report.is_some();
    let closing = app.state::<ClosePolicy>().closing.load(Ordering::SeqCst);
    if profiling || closing {
        return Ok(());
    }
    let window = app.get_webview_window("main").ok_or("Main window is missing.")?;
    let background_fixture = first_run_test_enabled()
        && std::env::var("MAKEPROJECT_LAB_TEST_BACKGROUND").as_deref() == Ok("1");
    let focus = focus && !background_fixture;
    // Readiness may arrive after the recovery window became visible. Its saved
    // appearance still applies, but it must not show or focus the window again.
    if let Some(background) = background {
        window.set_background_color(Some(background)).map_err(|error| error.to_string())?;
    }
    if !state.begin_reveal(profiling, closing) {return Ok(());}
    // Set both the native and WebKit backing colors before revealing the
    // committed interface. A second readiness signal must never steal focus.
    let result = (|| {
        if background.is_none() {
            let appearance = if window.theme().ok() == Some(tauri::Theme::Dark) {"dark"} else {"light"};
            window.set_background_color(Some(startup_background(appearance)?)).map_err(|error| error.to_string())?;
        }
        if background_fixture {
            // Keep the fixture permanently nonfocusable, including readiness
            // and fallback reveals. Accessory apps may otherwise remain hidden.
            #[cfg(target_os = "macos")]
            app.show().map_err(|error| error.to_string())?;
            window.show().map_err(|error| error.to_string())?;
        } else if focus {
            window.show().map_err(|error| error.to_string())?;
        } else {
            // On macOS show() calls makeKeyAndOrderFront. Disallow becoming
            // key during that call, then restore ordinary click-to-focus.
            window.set_focusable(false).map_err(|error| error.to_string())?;
            let shown = window.show().map_err(|error| error.to_string());
            let restored = window.set_focusable(true).map_err(|error| error.to_string());
            shown?;
            restored?;
        }
        Ok::<_, String>(())
    })();
    match result {
        Ok(()) if focus => window.set_focus().map_err(|error| error.to_string()),
        Ok(()) => Ok(()),
        Err(error) => {
            state.reveal_pending.store(true, Ordering::SeqCst);
            Err(error)
        }
    }
}

fn schedule_startup_recovery(app: &tauri::AppHandle) {
    if !app.state::<StartupWindow>().normal_launch {return;}
    let remaining = Duration::from_secs(5).saturating_sub(app.state::<BenchmarkClock>().0.elapsed());
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(remaining).await;
        let callback_handle = handle.clone();
        let _ = handle.run_on_main_thread(move || {
            // One bounded fallback, no polling or timer after startup. A ready,
            // closing or test window is left alone by the shared reveal guard.
            if callback_handle.state::<StartupWindow>().reveal_pending.load(Ordering::SeqCst) {
                let _ = reveal_startup_window(&callback_handle, None, false);
            }
        });
    });
}

fn close_before_frontend_ready(app: &tauri::AppHandle) -> bool {
    if !app.state::<StartupWindow>().can_close_before_ready() {return false;}
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        // The frontend may have failed before installing its close listener.
        // Keep the same durable-operation drain and worker shutdown as Quit.
        let _ = close_app(handle.clone(), handle.state::<LibrarySupervisor>()).await;
    });
    true
}

#[tauri::command]
fn frontend_ready(appearance: String, app: tauri::AppHandle,
    state: tauri::State<'_, StartupWindow>, clock: tauri::State<'_, BenchmarkClock>) -> Result<(), String> {
    let background = startup_background(&appearance)?;
    #[cfg(target_os = "macos")]
    if app.state::<StartupProfile>().report.is_some()
        && matches!(std::env::var("MAKEPROJECT_LAB_RENDER_CHECK").as_deref(), Ok("1" | "exposed")) {
        // An accessory app may remain hidden even when NSWindow.isVisible is
        // true. Unhide without focusing; the probe window stays nonfocusable.
        app.show().map_err(|error| error.to_string())?;
        if let Some(window) = app.get_webview_window("main") {
            window.show().map_err(|error| error.to_string())?;
        }
    }
    let elapsed = (clock.0.elapsed().as_micros() as u64).max(1);
    let _ = state.readiness_requested_us.compare_exchange(0, elapsed, Ordering::SeqCst, Ordering::SeqCst);
    reveal_startup_window(&app, Some(background), true)
}

#[tauri::command]
fn startup_report(mut report: Value, app: tauri::AppHandle, startup: tauri::State<'_, StartupProfile>,
    location: tauri::State<'_, LibraryLocation>, clock: tauri::State<'_, BenchmarkClock>) -> Result<(), String> {
    let path = startup.report.as_ref().ok_or("Startup profiling is not enabled.")?;
    if !report.is_object() {return Err("Startup report must be an object.".into());}
    let window = app.get_webview_window("main").ok_or("Main window is missing.")?;
    report["host_elapsed_ms"] = json!(clock.0.elapsed().as_secs_f64() * 1000.0);
    report["setup_started_ms"] = json!(startup.setup_started_us.load(Ordering::SeqCst) as f64 / 1000.0);
    report["setup_complete_ms"] = json!(startup.setup_complete_us.load(Ordering::SeqCst) as f64 / 1000.0);
    let ready_us = app.state::<StartupWindow>().readiness_requested_us.load(Ordering::SeqCst);
    report["reveal_requested_ms"] = if ready_us == 0 {Value::Null} else {json!(ready_us as f64 / 1000.0)};
    report["window_visible"] = json!(window.is_visible().map_err(|error| error.to_string())?);
    report["window_focused"] = json!(window.is_focused().map_err(|error| error.to_string())?);
    report["rendering_window"] = json!(std::env::var("MAKEPROJECT_LAB_RENDER_CHECK").ok());
    report["host_pid"] = json!(std::process::id());
    report["library_data_dir"] = json!(location.0);
    let mut file = std::fs::OpenOptions::new().write(true).create_new(true).open(path)
        .map_err(|error| error.to_string())?;
    serde_json::to_writer_pretty(&mut file, &report).map_err(|error| error.to_string())?;
    file.write_all(b"\n").map_err(|error| error.to_string())
}

// Opt-in measurement transport. A blocked pipe has no periodic UI wakeups;
// the normal app never loads the benchmark driver or accesses this transport.
#[tauri::command]
async fn benchmark_receive() -> Result<Value, String> {
    if std::env::var_os("MAKEPROJECT_LAB_BENCH_REPORT").is_none() {
        return Err("Benchmark mode is not enabled".into());
    }
    tauri::async_runtime::spawn_blocking(|| {
        let mut line = String::new();
        std::io::stdin().read_line(&mut line).map_err(|error| error.to_string())?;
        serde_json::from_str(&line).map_err(|error| error.to_string())
    }).await.map_err(|error| error.to_string())?
}

#[tauri::command]
fn benchmark_emit(mut event: Value, clock: tauri::State<'_, BenchmarkClock>) -> Result<(), String> {
    let path = std::env::var_os("MAKEPROJECT_LAB_BENCH_REPORT")
        .ok_or("Benchmark mode is not enabled")?;
    event["host_elapsed_ms"] = json!(clock.0.elapsed().as_secs_f64() * 1000.0);
    let mut file = std::fs::OpenOptions::new().create(true).append(true).open(path)
        .map_err(|error| error.to_string())?;
    writeln!(file, "{}", event).map_err(|error| error.to_string())
}

#[tauri::command]
fn benchmark_visibility(visible: bool, app: tauri::AppHandle) -> Result<(), String> {
    if std::env::var_os("MAKEPROJECT_LAB_BENCH_REPORT").is_none() {
        return Err("Benchmark mode is not enabled".into());
    }
    let window = app.get_webview_window("main").ok_or("Main window is missing")?;
    if visible {
        #[cfg(target_os = "macos")]
        app.show().map_err(|error| error.to_string())?;
        window.show().map_err(|error| error.to_string())?;
        window.set_focus().map_err(|error| error.to_string())
    } else {
        window.hide().map_err(|error| error.to_string())
    }
}

#[tauri::command]
fn write_test_report(report: Value) -> Result<(), String> {
    let path = std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT")
        .ok_or("Native test reporting is not enabled for this launch")?;
    let text = serde_json::to_string_pretty(&report).map_err(|error| error.to_string())?;
    std::fs::write(PathBuf::from(path), text).map_err(|error| error.to_string())
}

#[tauri::command]
fn native_test_menu_action(action: String, app: tauri::AppHandle) -> Result<(), String> {
    if std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").is_none() {
        return Err("Native menu testing is not enabled for this launch.".into());
    }
    let id = format!("makeproject.{action}");
    if menus::action_for_id(&id).is_none() {
        return Err("Unknown native menu command.".into());
    }
    // Exercise the same dispatch function used by real menu activation. This
    // verifies the packaged bridge and frontend, not physical OS key delivery.
    menus::dispatch(&app, &id);
    Ok(())
}

pub fn run() {
    let started = Instant::now();
    let first_run_test = validate_first_run_test().expect("Invalid isolated first-run test configuration");
    let profile_report_path = startup_profile_path().expect("Invalid isolated startup profile configuration");
    let profiling_startup = profile_report_path.is_some();
    let rendering_mode = std::env::var("MAKEPROJECT_LAB_RENDER_CHECK").unwrap_or_default();
    let rendering_profile = profiling_startup && matches!(rendering_mode.as_str(), "1" | "exposed");
    let interactive_test = std::env::var_os("MAKEPROJECT_LAB_BENCH_REPORT").is_some()
        || std::env::var_os("MAKEPROJECT_LAB_TEST_REPORT").is_some()
        || window_state::is_test_launch();
    let background_test = interactive_test && std::env::var("MAKEPROJECT_LAB_TEST_BACKGROUND").as_deref() == Ok("1");
    let mut context = tauri::generate_context!();
    for window in &mut context.config_mut().app.windows {
        if profiling_startup {
            // Rendering probes must advance while hidden and unfocused. Keep
            // normal launches on WebKit's default background power policy.
            window.background_throttling = Some(tauri::utils::config::BackgroundThrottlingPolicy::Disabled);
        }
        if profiling_startup || interactive_test {
            // Test fixtures must never replace the user's prototype drafts.
            window.incognito = true;
        }
        if profiling_startup || (window.label == "main" && (!interactive_test || first_run_test)) {
            // WebKit would otherwise expose a blank white surface while the
            // JavaScript bundle and editors are loading.
            window.visible = false;
            window.focus = false;
        }
        if background_test {
            window.focus = false;
            window.focusable = false;
            window.always_on_bottom = true;
            window.background_throttling = Some(tauri::utils::config::BackgroundThrottlingPolicy::Disabled);
        }
        if rendering_profile {
            // Hidden WKWebViews suspend animation frames. This opt-in rendering
            // probe draws below other app windows and can never become key.
            window.visible = true;
            window.focusable = false;
            window.always_on_bottom = rendering_mode != "exposed";
        }
    }
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(LibrarySupervisor::default())
        .manage(ClosePolicy::default())
        .manage(updater::UpdateState::default())
        .manage(StartupProfile {report: profile_report_path, setup_started_us: AtomicU64::new(0), setup_complete_us: AtomicU64::new(0)})
        .manage(StartupWindow {normal_launch: !profiling_startup && (!interactive_test || first_run_test), reveal_pending: AtomicBool::new(!interactive_test || first_run_test), readiness_requested_us: AtomicU64::new(0)})
        .setup(|app| {
            let profiling_startup = app.state::<StartupProfile>().report.is_some();
            app.state::<StartupProfile>().setup_started_us.store(app.state::<BenchmarkClock>().0.elapsed().as_micros() as u64, Ordering::SeqCst);
            #[cfg(target_os = "macos")]
            if profiling_startup || std::env::var("MAKEPROJECT_LAB_TEST_BACKGROUND").as_deref() == Ok("1") {app.set_activation_policy(tauri::ActivationPolicy::Accessory);}
            app.manage(LibraryLocation(library_root(app)?));
            app.set_menu(menus::build(app.handle())?)?;
            window_state::setup(app);
            updater::setup(app.handle());
            schedule_startup_recovery(app.handle());
            app.state::<StartupProfile>().setup_complete_us.store(app.state::<BenchmarkClock>().0.elapsed().as_micros() as u64, Ordering::SeqCst);
            Ok(())
        })
        .on_menu_event(|app, event| menus::dispatch(app, event.id().as_ref()))
        .on_window_event(|window, event| {
            window_state::event(window, event);
            if let tauri::WindowEvent::CloseRequested {api, ..} = event {
                if !window.app_handle().state::<ClosePolicy>().approved.load(Ordering::SeqCst) {
                    api.prevent_close();
                    if !close_before_frontend_ready(window.app_handle()) {
                        let _ = window.emit("makeproject://close-requested", ());
                    }
                }
            }
        })
        .manage(PreviewSupervisor::default())
        .manage(BenchmarkClock(started))
        .invoke_handler(tauri::generate_handler![library_request, choose_directory, choose_interpreter, choose_import_paths, reveal_library_path, reveal_library_root, close_app, preview, cancel_preview, runtime_info, frontend_ready, startup_report, write_test_report, native_test_menu_action, benchmark_receive, benchmark_emit, benchmark_visibility, updater::updater_status, updater::updater_check, updater::updater_download, updater::updater_cancel, updater::updater_install])
        .build(context)
        .expect("Could not build MakeProject");
    app.run(|handle, event| {
        match event {
            tauri::RunEvent::ExitRequested {api, ..} => {
                if !handle.state::<ClosePolicy>().approved.load(Ordering::SeqCst) {
                    api.prevent_exit();
                    if !close_before_frontend_ready(handle) {
                        let _ = handle.emit("makeproject://close-requested", ());
                    }
                }
            }
            tauri::RunEvent::Exit => {
                handle.state::<window_state::WindowState>().stop();
                handle.state::<PreviewSupervisor>().stop();
                handle.state::<LibrarySupervisor>().close();
            }
            _ => {}
        }
    });
}

#[cfg(all(test, unix))]
mod service_tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn startup_window_reveals_once_and_respects_hidden_or_closing_launches() {
        let state = StartupWindow {normal_launch: true, reveal_pending: AtomicBool::new(true), readiness_requested_us: AtomicU64::new(0)};
        assert!(!state.begin_reveal(true, false));
        assert!(!state.begin_reveal(false, true));
        assert!(state.begin_reveal(false, false));
        assert!(!state.begin_reveal(false, false));
        let interactive = StartupWindow {normal_launch: false, reveal_pending: AtomicBool::new(false), readiness_requested_us: AtomicU64::new(0)};
        assert!(!interactive.begin_reveal(false, false));
    }

    #[test]
    fn startup_recovery_does_not_bypass_ready_or_test_close_guards() {
        let state = StartupWindow {normal_launch: true, reveal_pending: AtomicBool::new(true), readiness_requested_us: AtomicU64::new(0)};
        assert!(state.can_close_before_ready());
        // A timeout reveal is still closable if React never mounted.
        assert!(state.begin_reveal(false, false));
        assert!(state.can_close_before_ready());
        // Once the frontend reports readiness, normal Save/Discard/Cancel
        // handling owns Quit, and a late timeout cannot show it again.
        state.readiness_requested_us.store(500_000, Ordering::SeqCst);
        assert!(!state.can_close_before_ready());
        assert!(!state.begin_reveal(false, false));
        let test = StartupWindow {normal_launch: false, reveal_pending: AtomicBool::new(true), readiness_requested_us: AtomicU64::new(0)};
        assert!(!test.can_close_before_ready());
    }

    #[test]
    fn startup_background_requires_resolved_appearance() {
        let dark = startup_background("dark").unwrap();
        assert_eq!((dark.0, dark.1, dark.2, dark.3), (32, 33, 36, 255));
        let light = startup_background("light").unwrap();
        assert_eq!((light.0, light.1, light.2, light.3), (255, 255, 255, 255));
        for appearance in ["system", "", "Dark", "transparent"] {
            assert!(startup_background(appearance).is_err());
        }
    }

    struct Fixture(PathBuf);
    static FIXTURE_ID: AtomicU64 = AtomicU64::new(0);

    impl Fixture {
        fn new() -> Self {
            let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
            let sequence = FIXTURE_ID.fetch_add(1, Ordering::SeqCst);
            let root = std::env::temp_dir().join(format!("makeproject-service-test-{}-{nonce}-{sequence}", std::process::id()));
            let directory = root.join("worker");
            std::fs::create_dir_all(&directory).unwrap();
            let script = directory.join("makeproject-prototype-worker");
            std::fs::write(&script, r#"#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
root = Path(__file__).resolve().parent.parent
service = '--service' in sys.argv
for line in sys.stdin:
    request = json.loads(line)
    name = request.get('action', 'preview')
    (root / (name + '-started')).write_text('started')
    time.sleep(request.get('delay', 0))
    if service:
        (root / (name + '-committed')).write_text(os.environ['MAKEPROJECT_LAB_DATA_DIR'])
        result = {'ok': True, 'data': {'pid': os.getpid()}}
        if name == 'get_location': result['data']['token'] = 'fixture-location'
        if name == 'prepare_update':
            if (root / 'active-output').exists(): result = {'ok': False, 'error': {'message': 'An output job is still active'}}
            else: result['data']['ready'] = request.get('expectedLocation') == 'fixture-location'
    else:
        (root / 'preview-data-root').write_text(os.environ.get('MAKEPROJECT_LAB_DATA_DIR', ''))
        result = {'revision': request['revision'], 'tree': [], 'elapsed_ms': 0}
    print(json.dumps(result), flush=True)
"#).unwrap();
            std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
            Self(root)
        }

        fn wait_for(&self, name: &str) {
            let started = Instant::now();
            while !self.0.join(name).is_file() {
                assert!(started.elapsed() < Duration::from_secs(3), "Worker never started: {name}");
                std::thread::sleep(Duration::from_millis(5));
            }
        }
    }

    impl Drop for Fixture {
        fn drop(&mut self) { let _ = std::fs::remove_dir_all(&self.0); }
    }

    #[test]
    fn startup_profile_requires_an_unrouted_temporary_library_and_new_report() {
        let fixture = Fixture::new();
        let report = fixture.0.join("startup.json");
        assert_eq!(validate_startup_profile(&fixture.0, &report).unwrap(), fixture.0.canonicalize().unwrap().join("startup.json"));
        assert!(validate_startup_profile(Path::new("/Users"), &report).is_err());
        assert!(validate_startup_profile(&fixture.0, Path::new("/Users/startup.json")).is_err());
        assert!(validate_startup_profile(Path::new("relative"), &report).is_err());
        std::fs::write(fixture.0.join("library-location.json"), "{}").unwrap();
        assert!(validate_startup_profile(&fixture.0, &report).is_err());
        std::fs::remove_file(fixture.0.join("library-location.json")).unwrap();
        std::fs::write(&report, "existing report").unwrap();
        assert!(validate_startup_profile(&fixture.0, &report).is_err());
    }

    #[test]
    fn startup_profile_rejects_symlinked_data_and_report_paths() {
        use std::os::unix::fs::symlink;
        let fixture = Fixture::new();
        let alias = fixture.0.join("alias");
        symlink(&fixture.0, &alias).unwrap();
        let report = fixture.0.join("startup.json");
        assert!(validate_startup_profile(&alias, &report).is_err());
        symlink(fixture.0.join("missing"), &report).unwrap();
        assert!(validate_startup_profile(&fixture.0, &report).is_err());
    }

    #[test]
    fn finder_targets_are_limited_to_saved_collection_paths() {
        let fixture = Fixture::new();
        let files = fixture.0.join("library/files");
        std::fs::create_dir_all(files.join("nested")).unwrap();
        std::fs::write(files.join("nested/quoted ' file.typ"), "content").unwrap();
        assert_eq!(resolve_library_path(&fixture.0, "files", "").unwrap(), files.canonicalize().unwrap());
        assert_eq!(resolve_library_path(&fixture.0, "files", "nested/quoted ' file.typ").unwrap(), files.join("nested/quoted ' file.typ").canonicalize().unwrap());
        for path in ["../worker", "/etc/passwd", "nested/../file", "nested//file", "nested\\file", "nested/\nfile"] {
            assert!(resolve_library_path(&fixture.0, "files", path).is_err(), "Unsafe path accepted: {path}");
        }
        assert!(resolve_library_path(&fixture.0, "unknown", "").is_err());
        assert!(resolve_library_path(&fixture.0, "files", "unsaved.typ").is_err());
    }

    #[test]
    fn finder_targets_reject_symlink_files_and_collection_roots() {
        use std::os::unix::fs::symlink;
        let fixture = Fixture::new();
        let files = fixture.0.join("library/files");
        std::fs::create_dir_all(&files).unwrap();
        symlink(fixture.0.join("worker"), files.join("linked-folder")).unwrap();
        assert!(resolve_library_path(&fixture.0, "files", "linked-folder/makeproject-prototype-worker").is_err());
        symlink(fixture.0.join("worker"), fixture.0.join("library/projects")).unwrap();
        assert!(resolve_library_path(&fixture.0, "projects", "makeproject-prototype-worker").is_err());
    }

    #[test]
    fn settings_finder_root_is_the_saved_lab_library() {
        use std::os::unix::fs::symlink;
        let fixture = Fixture::new();
        assert!(resolve_library_root(&fixture.0).is_err());
        std::fs::create_dir(fixture.0.join("library")).unwrap();
        assert_eq!(resolve_library_root(&fixture.0).unwrap(), fixture.0.join("library").canonicalize().unwrap());
        assert!(resolve_library_root(Path::new("relative/library")).is_err());
        std::fs::remove_dir(fixture.0.join("library")).unwrap();
        symlink(fixture.0.join("worker"), fixture.0.join("library")).unwrap();
        assert!(resolve_library_root(&fixture.0).is_err());
    }

    #[test]
    fn interpreter_picker_accepts_executables_and_preserves_upgrade_symlinks() {
        use std::os::unix::fs::symlink;
        let fixture = Fixture::new();
        let executable = fixture.0.join("worker/makeproject-prototype-worker");
        assert_eq!(interpreter_selection(executable.clone()).unwrap(), executable.to_string_lossy());
        let link = fixture.0.join("python3");
        symlink(&executable, &link).unwrap();
        assert_eq!(interpreter_selection(link.clone()).unwrap(), link.to_string_lossy());
        let text = fixture.0.join("not-an-executable.txt");
        std::fs::write(&text, "example").unwrap();
        std::fs::set_permissions(&text, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert!(interpreter_selection(text).is_err());
        assert!(interpreter_selection(fixture.0.clone()).is_err());
        assert!(interpreter_selection(PathBuf::from("python3")).is_err());
    }

    #[test]
    fn service_reuses_process_and_rejects_invalid_protocol() {
        let fixture = Fixture::new();
        let service = LibrarySupervisor::default();
        let first = service.execute(json!({"version":1,"action":"first"}), fixture.0.clone(), fixture.0.join("data")).unwrap();
        let second = service.execute(json!({"version":1,"action":"second"}), fixture.0.clone(), fixture.0.join("data")).unwrap();
        assert_eq!(first["data"]["pid"], second["data"]["pid"]);
        assert!(service.execute(json!({"version":99,"action":"invalid"}), fixture.0.clone(), fixture.0.join("data")).is_err());
        assert!(!fixture.0.join("invalid-started").exists());
        service.close();
    }

    #[test]
    fn preview_cancellation_does_not_kill_durable_operation() {
        let fixture = Fixture::new();
        let service = LibrarySupervisor::default();
        let resources = fixture.0.clone();
        let save_service = service.clone();
        let save = std::thread::spawn(move || save_service.execute(
            json!({"version":1,"action":"save","delay":0.25}), resources.clone(), resources.join("data")));
        fixture.wait_for("save-started");
        let preview = PreviewSupervisor::default();
        preview.sequence.store(1, Ordering::SeqCst);
        let preview_copy = preview.clone();
        let resources = fixture.0.clone();
        let preview_root = fixture.0.join("data");
        let render = std::thread::spawn(move || preview_copy.execute(json!({"revision":1,"delay":5}), 1, resources, preview_root));
        fixture.wait_for("preview-started");
        preview.sequence.fetch_add(1, Ordering::SeqCst);
        assert!(render.join().unwrap()["error"]["message"].as_str().unwrap().contains("superseded"));
        assert_eq!(save.join().unwrap().unwrap()["ok"], true);
        assert!(fixture.0.join("save-committed").exists());
        service.close();
    }

    #[test]
    fn orderly_close_finishes_active_operation() {
        let fixture = Fixture::new();
        let service = LibrarySupervisor::default();
        let resources = fixture.0.clone();
        let save_service = service.clone();
        let save = std::thread::spawn(move || save_service.execute(
            json!({"version":1,"action":"last-save","delay":0.2}), resources.clone(), resources.join("data")));
        fixture.wait_for("last-save-started");
        service.close();
        assert_eq!(save.join().unwrap().unwrap()["ok"], true);
        assert!(fixture.0.join("last-save-committed").exists());
        assert!(service.execute(json!({"version":1,"action":"too-late"}), fixture.0.clone(), fixture.0.join("data")).is_err());
    }

    #[test]
    fn updater_quiescence_drains_writes_and_can_resume_after_failed_install() {
        let fixture = Fixture::new();
        let service = LibrarySupervisor::default();
        let resources = fixture.0.clone();
        let copy = service.clone();
        let save = std::thread::spawn(move || copy.execute(json!({"version":1,"action":"save","delay":0.2}), resources.clone(), resources.join("data")));
        fixture.wait_for("save-started");
        service.quiesce_for_update(fixture.0.clone(), fixture.0.join("data")).unwrap();
        let previous_pid = save.join().unwrap().unwrap()["data"]["pid"].clone();
        assert!(fixture.0.join("save-committed").is_file());
        assert!(service.worker.lock().unwrap().is_none());
        assert!(service.execute(json!({"version":1,"action":"blocked"}), fixture.0.clone(), fixture.0.join("data")).is_err());
        service.resume_after_update();
        let resumed = service.execute(json!({"version":1,"action":"resumed"}), fixture.0.clone(), fixture.0.join("data")).unwrap();
        assert_ne!(resumed["data"]["pid"], previous_pid);
        service.close();
    }

    #[test]
    fn updater_does_not_stop_a_worker_with_active_output() {
        let fixture = Fixture::new();
        let service = LibrarySupervisor::default();
        let before = service.execute(json!({"version":1,"action":"before"}), fixture.0.clone(), fixture.0.join("data")).unwrap();
        std::fs::write(fixture.0.join("active-output"), "running").unwrap();
        assert!(service.quiesce_for_update(fixture.0.clone(), fixture.0.join("data")).unwrap_err().contains("output job"));
        let after = service.execute(json!({"version":1,"action":"after"}), fixture.0.clone(), fixture.0.join("data")).unwrap();
        assert_eq!(before["data"]["pid"], after["data"]["pid"]);
        assert!(!service.closing.load(Ordering::SeqCst));
        service.close();
    }

    #[test]
    fn failed_install_automatically_releases_worker_and_preview_barriers() {
        let fixture = Fixture::new();
        let service = LibrarySupervisor::default();
        let preview = PreviewSupervisor::default();
        let result: Result<(), String> = service.with_quiesced_update(&preview, fixture.0.clone(), fixture.0.join("data"), || {
            assert!(service.closing.load(Ordering::SeqCst));
            assert!(preview.paused.load(Ordering::SeqCst));
            Err("simulated installation permission failure".into())
        });
        assert!(result.unwrap_err().contains("permission"));
        assert!(!service.closing.load(Ordering::SeqCst));
        assert!(!preview.paused.load(Ordering::SeqCst));
        assert!(service.execute(json!({"version":1,"action":"save-after-failure"}), fixture.0.clone(), fixture.0.join("data")).is_ok());
        service.close();
    }

    #[test]
    fn preview_pause_is_reversible_and_child_receives_trusted_library_root() {
        let fixture = Fixture::new();
        let preview = PreviewSupervisor::default();
        preview.pause();
        let token = preview.sequence.load(Ordering::SeqCst);
        let response = preview.execute(json!({"revision":1}), token, fixture.0.clone(), fixture.0.join("trusted-data"));
        assert!(response["error"]["message"].as_str().unwrap().contains("paused"));
        assert!(!fixture.0.join("preview-started").exists());
        preview.resume();
        assert_eq!(preview.execute(json!({"revision":2}), token, fixture.0.clone(), fixture.0.join("trusted-data"))["revision"], 2);
        assert_eq!(std::fs::read_to_string(fixture.0.join("preview-data-root")).unwrap(), fixture.0.join("trusted-data").to_string_lossy());
        preview.stop();
    }
}
