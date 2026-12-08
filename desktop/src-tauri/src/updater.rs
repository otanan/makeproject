//! Rust-owned signed updates. The frontend cannot bypass draft/worker quiescence
//! through plugin commands: no updater plugin permissions are exposed to it.
use base64::{engine::general_purpose::STANDARD, Engine};
use minisign_verify::PublicKey;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{fs, path::{Path, PathBuf}, process::{Command, Stdio}, sync::Mutex, time::{Duration, Instant, SystemTime, UNIX_EPOCH}};
use tauri::{Emitter, Manager};
use tauri_plugin_updater::{Update, UpdaterExt};
use tokio::sync::watch;
use url::Url;

use crate::{update_archive, ClosePolicy, LibraryLocation, LibrarySupervisor, PreviewSupervisor};

const EVENT: &str = "makeproject://updater";

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub phase: String,
    pub configured: bool,
    pub current_version: String,
    pub version: Option<String>,
    pub notes: Option<String>,
    pub published_at: Option<String>,
    pub downloaded_bytes: u64,
    pub total_bytes: Option<u64>,
    pub message: Option<String>,
    pub backup_path: Option<String>,
}

impl Default for Status {
    fn default() -> Self {
        Self {phase: "unconfigured".into(), configured: false, current_version: env!("CARGO_PKG_VERSION").into(),
            version: None, notes: None, published_at: None, downloaded_bytes: 0, total_bytes: None,
            message: None, backup_path: None}
    }
}

struct Download {
    _directory: tempfile::TempDir,
    path: PathBuf,
    digest: Vec<u8>,
}

#[derive(Default)]
struct Inner {
    status: Status,
    update: Option<Update>,
    download: Option<Download>,
    operation: u64,
    cancel: Option<watch::Sender<bool>>,
}

#[derive(Default)]
pub struct UpdateState(Mutex<Inner>);

impl UpdateState {
    pub fn installing(&self) -> bool {
        self.0.lock().map(|inner| matches!(inner.status.phase.as_str(), "installing" | "restarting")).unwrap_or(true)
    }
}

fn update_url(url: &Url, asset: bool) -> Result<(), String> {
    let path = percent_encoding::percent_decode_str(url.path()).decode_utf8()
        .map_err(|_| "Invalid update URL path")?;
    if url.scheme() != "https" || url.host_str() != Some("github.com") || url.port().is_some()
        || !url.username().is_empty() || url.password().is_some() || url.query().is_some() || url.fragment().is_some()
        || path.chars().any(|ch| ch.is_control() || ch.is_whitespace()) {
        return Err("Updates must use the official MakeProject HTTPS release channel.".into());
    }
    if !asset {
        if path != "/otanan/makeproject/releases/latest/download/latest.json" {
            return Err("The updater endpoint must be the official MakeProject latest.json manifest.".into());
        }
    } else {
        let parts: Vec<_> = path.trim_start_matches('/').split('/').collect();
        if parts.len() != 6 || parts[..4] != ["otanan", "makeproject", "releases", "download"]
            || !parts[4].starts_with('v') || semver::Version::parse(&parts[4][1..]).is_err()
            || parts[5] != "MakeProject.app.tar.gz" {
            return Err("Updates require an immutable signed MakeProject.app.tar.gz release artifact.".into());
        }
    }
    Ok(())
}

fn configured(app: &tauri::AppHandle) -> Result<bool, String> {
    if !cfg!(target_os = "macos") {return Err("This update channel currently supports macOS only.".into());}
    let value = app.config().plugins.0.get("updater").cloned().unwrap_or_default();
    let config: tauri_plugin_updater::Config = serde_json::from_value(value).map_err(|_| "Invalid embedded update configuration")?;
    if config.pubkey.trim().is_empty() && config.endpoints.is_empty() {return Ok(false);}
    if config.pubkey.trim().is_empty() || config.endpoints.is_empty() {return Err("The embedded update channel needs both an endpoint and a public key.".into());}
    if config.dangerous_insecure_transport_protocol || config.dangerous_accept_invalid_certs
        || config.dangerous_accept_invalid_hostnames || config.allow_downgrades || !config.require_signed_version {
        return Err("MakeProject updates require valid TLS, authenticated release versions and no downgrades.".into());
    }
    for endpoint in &config.endpoints {update_url(endpoint, false)?;}
    let decoded = STANDARD.decode(config.pubkey.trim()).map_err(|_| "Invalid embedded updater public key")?;
    PublicKey::decode(std::str::from_utf8(&decoded).map_err(|_| "Invalid updater key encoding")?)
        .map_err(|_| "Invalid embedded minisign public key")?;
    Ok(true)
}

pub fn setup(app: &tauri::AppHandle) {
    let state = app.state::<UpdateState>();
    let mut inner = state.0.lock().unwrap();
    match configured(app) {
        Ok(true) => {inner.status.configured = true; inner.status.phase = "idle".into();}
        Ok(false) => inner.status.message = Some("Automatic updates are not configured for this build. MakeProject releases can still be installed manually.".into()),
        Err(error) => {inner.status.phase = "error".into(); inner.status.message = Some(error);}
    }
}

fn emit(app: &tauri::AppHandle, status: &Status) {let _ = app.emit(EVENT, status);}

fn change(app: &tauri::AppHandle, operation: u64, apply: impl FnOnce(&mut Inner)) -> Option<Status> {
    let state = app.state::<UpdateState>();
    let mut inner = state.0.lock().ok()?;
    if inner.operation != operation {return None;}
    apply(&mut inner);
    let status = inner.status.clone();
    drop(inner);
    emit(app, &status);
    Some(status)
}

fn begin<T>(app: &tauri::AppHandle, phase: &str, prepare: impl FnOnce(&mut Inner) -> Result<T, String>)
    -> Result<(u64, watch::Receiver<bool>, T), String> {
    if !configured(app)? {return Err("No automatic update channel is configured in this build.".into());}
    let state = app.state::<UpdateState>();
    let mut inner = state.0.lock().map_err(|_| "Updater state unavailable")?;
    if matches!(inner.status.phase.as_str(), "checking" | "downloading" | "installing" | "restarting") {
        return Err("Another update operation is already running.".into());
    }
    let prepared = prepare(&mut inner)?;
    inner.operation += 1;
    let (cancel, receiver) = watch::channel(false);
    inner.cancel = Some(cancel);
    inner.status.phase = phase.into();
    inner.status.message = None;
    let result = (inner.operation, receiver, prepared);
    let status = inner.status.clone();
    drop(inner);
    emit(app, &status);
    Ok(result)
}

fn build_updater(app: &tauri::AppHandle) -> Result<tauri_plugin_updater::Updater, String> {
    // Validation rejects debug-only insecure settings too. TLS-only also applies
    // to redirects, including the artifact redirects used by GitHub releases.
    let executable = std::env::current_exe().map_err(|error| error.to_string())?;
    update_archive::installed_bundle(&executable)?;
    app.updater_builder().executable_path(executable)
        .timeout(Duration::from_secs(30))
        .configure_client(|client| client.https_only(true).connect_timeout(Duration::from_secs(10)))
        .version_comparator(|current, release| release.version > current)
        .build().map_err(|error| error.to_string())
}

#[tauri::command]
pub fn updater_status(state: tauri::State<'_, UpdateState>) -> Result<Status, String> {
    state.0.lock().map(|inner| inner.status.clone()).map_err(|_| "Updater state unavailable".into())
}

#[tauri::command]
pub async fn updater_check(app: tauri::AppHandle) -> Result<Status, String> {
    let updater = build_updater(&app)?;
    let (operation, mut cancel, ()) = begin(&app, "checking", |_| Ok(()))?;
    change(&app, operation, |inner| {inner.update = None; inner.download = None; inner.status.version = None;
        inner.status.notes = None; inner.status.published_at = None; inner.status.downloaded_bytes = 0; inner.status.total_bytes = None;});
    let result = tokio::select! {
        _ = cancel.changed() => return updater_status(app.state()),
        result = updater.check() => result.map_err(|error| error.to_string()),
    };
    let result = result.and_then(|update| {
        if let Some(update) = &update {update_url(&update.download_url, true)?;}
        Ok(update)
    });
    let status = change(&app, operation, |inner| {
        inner.cancel = None;
        match result {
            Ok(Some(mut update)) => {
                update.timeout = Some(Duration::from_secs(180));
                inner.status.phase = "available".into();
                inner.status.version = Some(update.version.clone());
                inner.status.notes = update.body.clone();
                inner.status.published_at = update.date.map(|date| date.to_string());
                inner.update = Some(update);
            }
            Ok(None) => {inner.status.phase = "current".into(); inner.status.message = Some("You’re using the latest release on this production channel.".into());}
            Err(error) => {inner.status.phase = "error".into(); inner.status.message = Some(format!("Could not check for updates: {error}"));}
        }
    });
    status.ok_or_else(|| "Update check was cancelled.".into())
}

#[tauri::command]
pub async fn updater_download(app: tauri::AppHandle) -> Result<Status, String> {
    let (operation, mut cancel, update) = begin(&app, "downloading", |inner| {
        let update = inner.update.clone().ok_or("Check for an update first.")?;
        update_url(&update.download_url, true)?;
        inner.download = None;
        inner.status.downloaded_bytes = 0;
        inner.status.total_bytes = None;
        Ok(update)
    })?;
    let (limit_sender, mut limit_receiver) = watch::channel(false);
    let progress_app = app.clone();
    let mut downloaded = 0_u64;
    let mut last = Instant::now() - Duration::from_secs(1);
    let download = update.download(move |count, total| {
        downloaded = downloaded.saturating_add(count as u64);
        if downloaded > update_archive::MAX_DOWNLOAD || total.is_some_and(|size| size > update_archive::MAX_DOWNLOAD) {
            change(&progress_app, operation, |inner| inner.status.message = Some("Update exceeds the 512 MiB download limit.".into()));
            let _ = limit_sender.send(true);
            return;
        }
        if last.elapsed() >= Duration::from_millis(100) {
            last = Instant::now();
            change(&progress_app, operation, |inner| {inner.status.downloaded_bytes = downloaded; inner.status.total_bytes = total;});
        }
    }, || {});
    let result = tokio::select! {
        biased;
        result = download => result.map_err(|error| error.to_string()),
        _ = cancel.changed() => Err("Download cancelled.".to_owned()),
        _ = limit_receiver.changed() => Err("Update exceeds the 512 MiB download limit.".to_owned()),
    };
    let version = update.version.clone();
    let result = match result {
        Ok(bytes) => tauri::async_runtime::spawn_blocking(move || {
            update_archive::validate(&bytes, &version)?;
            let directory = tempfile::Builder::new().prefix("makeproject-update-").tempdir().map_err(|error| error.to_string())?;
            let path = directory.path().join("update.app.tar.gz");
            fs::write(&path, &bytes).map_err(|error| error.to_string())?;
            Ok::<_, String>(Download {_directory: directory, path, digest: Sha256::digest(&bytes).to_vec()})
        }).await.map_err(|error| error.to_string()).and_then(|result| result),
        Err(error) => Err(error),
    };
    let status = change(&app, operation, |inner| {
        inner.cancel = None;
        match result {
            Ok(download) => {inner.status.phase = "ready".into(); inner.status.downloaded_bytes = fs::metadata(&download.path).map(|m| m.len()).unwrap_or(0);
                inner.status.message = Some("Download verified. Ready to save your work and install.".into()); inner.download = Some(download);}
            Err(error) => {inner.status.phase = "error".into(); if inner.status.message.is_none() {inner.status.message = Some(format!("Update download failed: {error}"));}}
        }
    });
    status.ok_or_else(|| "Update download was cancelled.".into())
}

#[tauri::command]
pub fn updater_cancel(app: tauri::AppHandle) -> Result<Status, String> {
    let state = app.state::<UpdateState>();
    let mut inner = state.0.lock().map_err(|_| "Updater state unavailable")?;
    if matches!(inner.status.phase.as_str(), "installing" | "restarting") {
        return Err("Installation has begun. Wait for it to finish before closing the app.".into());
    }
    if let Some(cancel) = inner.cancel.take() {let _ = cancel.send(true);}
    inner.operation += 1;
    inner.status.phase = if inner.update.is_some() {"available"} else if inner.status.configured {"idle"} else {"unconfigured"}.into();
    inner.download = None;
    inner.status.downloaded_bytes = 0;
    inner.status.total_bytes = None;
    inner.status.message = Some("Update operation cancelled.".into());
    let status = inner.status.clone();
    drop(inner);
    emit(&app, &status);
    Ok(status)
}

fn copy_bundle(source: &Path, destination: &Path) -> Result<(), String> {
    if destination.exists() {return Err("Backup destination already exists.".into());}
    let status = Command::new("/usr/bin/ditto").arg(source).arg(destination)
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status().map_err(|error| error.to_string())?;
    if status.success() {Ok(())} else {Err("Could not copy the app bundle. The update was not installed.".into())}
}

fn restore_backup(backup: &Path, target: &Path) -> Result<(), String> {
    let parent = target.parent().ok_or("Invalid app installation folder")?;
    let stage = tempfile::Builder::new().prefix(".makeproject-restore-").tempdir_in(parent).map_err(|error| error.to_string())?;
    let staged = stage.path().join(update_archive::APP_NAME);
    copy_bundle(backup, &staged)?;
    let displaced = stage.path().join("failed-update.app");
    if target.exists() {fs::rename(target, &displaced).map_err(|error| error.to_string())?;}
    if let Err(error) = fs::rename(&staged, target) {
        if displaced.exists() {let _ = fs::rename(&displaced, target);}
        return Err(format!("Could not restore the previous app: {error}"));
    }
    Ok(())
}

fn install(app: &tauri::AppHandle, update: &Update, download: &Download, operation: u64) -> Result<(), String> {
    let executable = std::env::current_exe().map_err(|error| error.to_string())?;
    let bundle = update_archive::installed_bundle(&executable)?;
    if update_archive::bundle_version(&bundle)? != update.current_version {return Err("The installed app changed since this update was checked. Restart it and check again.".into());}
    let bytes = fs::read(&download.path).map_err(|error| error.to_string())?;
    if Sha256::digest(&bytes).as_slice() != download.digest {return Err("The cached update changed. Download it again.".into());}
    update.verify(&bytes).map_err(|error| format!("Update signature rejected: {error}"))?;
    update_archive::validate(&bytes, &update.version)?;

    let service = app.state::<LibrarySupervisor>();
    let preview = app.state::<PreviewSupervisor>();
    let resources = app.path().resource_dir().map_err(|error| error.to_string())?;
    service.with_quiesced_update(&preview, resources, app.state::<LibraryLocation>().0.clone(), || {
        app.state::<crate::window_state::WindowState>().flush();
        let root = app.path().app_local_data_dir().map_err(|error| error.to_string())?.join("update-backups");
        fs::create_dir_all(&root).map_err(|error| error.to_string())?;
        let nonce = SystemTime::now().duration_since(UNIX_EPOCH).map_err(|error| error.to_string())?.as_nanos();
        let backup = root.join(format!("MakeProject-{}-{nonce}.app", update.current_version));
        copy_bundle(&bundle, &backup)?;
        change(app, operation, |inner| inner.status.backup_path = Some(backup.to_string_lossy().into_owned()));
        let installed = update.install(&bytes).map_err(|error| error.to_string()).and_then(|_| {
            if update_archive::bundle_version(&bundle)? == update.version {Ok(())} else {Err("Installed bundle version failed validation.".into())}
        });
        if let Err(error) = installed {
            restore_backup(&backup, &bundle).map_err(|rollback| format!("Update failed: {error}. {rollback}. Previous app retained at {}", backup.display()))?;
            return Err(format!("Update failed and the previous app was restored: {error}"));
        }
        Ok(())
    })
}

#[tauri::command]
pub async fn updater_install(app: tauri::AppHandle) -> Result<(), String> {
    let (operation, _cancel, (update, download)) = begin(&app, "installing", |inner| {
        let update = inner.update.clone().ok_or("Check for an update first.")?;
        let download = inner.download.take().ok_or("Download and verify an update before installing it.")?;
        Ok((update, download))
    })?;
    let worker_app = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        let result = install(&worker_app, &update, &download, operation);
        (result, download)
    }).await;
    let result = match result {
        Ok(result) => result,
        Err(error) => {
            app.state::<LibrarySupervisor>().resume_after_update();
            app.state::<PreviewSupervisor>().resume();
            change(&app, operation, |inner| {inner.status.phase = "error".into(); inner.cancel = None;
                inner.status.message = Some("The update was interrupted. Your editing session has been unlocked; check the app backup before retrying.".into());});
            return Err(format!("Update installation was interrupted: {error}"));
        }
    };
    match result {
        (Err(error), download) => {
            change(&app, operation, |inner| {inner.download = Some(download); inner.cancel = None; inner.status.phase = "ready".into(); inner.status.message = Some(error.clone());});
            Err(error)
        }
        (Ok(()), _) => {
            change(&app, operation, |inner| {inner.status.phase = "restarting".into(); inner.status.message = Some("Update installed. Restarting MakeProject…".into());});
            app.state::<ClosePolicy>().approved.store(true, std::sync::atomic::Ordering::SeqCst);
            app.restart();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn release_channel_is_official_https_and_separate_from_legacy_zip() {
        for value in ["http://github.com/otanan/makeproject/releases/latest/download/latest.json",
            "https://user:pass@github.com/otanan/makeproject/releases/latest/download/latest.json",
            "https://api.github.com/repos/otanan/makeproject/releases/latest",
            "https://github.com/other/makeproject/releases/latest/download/latest.json",
            "https://github.com/otanan/makeproject/releases/latest/download/latest.json?token=secret",
            "https://github.com/otanan/makeproject/releases/latest/download/latest.json#fragment"] {
            assert!(update_url(&Url::parse(value).unwrap(), false).is_err(), "{value}");
        }
        assert!(update_url(&Url::parse("https://github.com/otanan/makeproject/releases/latest/download/latest.json").unwrap(), false).is_ok());
        assert!(update_url(&Url::parse("https://github.com/otanan/makeproject/releases/download/v3.0.0/MakeProject.app.tar.gz").unwrap(), true).is_ok());
        for asset in ["https://github.com/otanan/makeproject/releases/download/v3.0.0/MakeProject.zip",
            "https://github.com/otanan/makeproject/releases/latest/download/MakeProject.app.tar.gz",
            "https://github.com/otanan/makeproject/releases/download/lab/MakeProject.app.tar.gz"] {
            assert!(update_url(&Url::parse(asset).unwrap(), true).is_err(), "{asset}");
        }
    }
    #[test]
    fn backup_restore_replaces_only_the_explicit_disposable_target() {
        let root = tempfile::tempdir().unwrap();
        let backup = root.path().join("backup.app");
        let target = root.path().join(update_archive::APP_NAME);
        fs::create_dir(&backup).unwrap(); fs::write(backup.join("old"), "saved").unwrap();
        fs::create_dir(&target).unwrap(); fs::write(target.join("new"), "bad update").unwrap();
        restore_backup(&backup, &target).unwrap();
        assert_eq!(fs::read_to_string(target.join("old")).unwrap(), "saved");
        assert!(!target.join("new").exists());
        assert!(backup.join("old").exists());
    }

    #[cfg(target_os = "macos")]
    #[tokio::test]
    #[ignore = "Run scripts/test-updater.py to create disposable signed HTTPS fixtures"]
    async fn signed_https_fixture_verifies_installs_and_rejects_tampering() {
        use serde_json::json;
        let fixture = PathBuf::from(std::env::var_os("MAKEPROJECT_SIGNED_UPDATE_FIXTURE").expect("Use scripts/test-updater.py"));
        let fixture = fixture.canonicalize().unwrap();
        assert!(fixture.starts_with(std::env::temp_dir().canonicalize().unwrap()));
        assert!(fixture.file_name().unwrap().to_string_lossy().starts_with("makeproject-updater-integration-"));
        let metadata: serde_json::Value = serde_json::from_slice(&fs::read(fixture.join("fixture.json")).unwrap()).unwrap();
        let base = Url::parse(metadata["base"].as_str().unwrap()).unwrap();
        assert_eq!(base.scheme(), "https"); assert_eq!(base.host_str(), Some("localhost"));
        let public_key = fs::read_to_string(fixture.join("fixture.key.pub")).unwrap();
        let certificate = reqwest::Certificate::from_pem(&fs::read(fixture.join("tls-cert.pem")).unwrap()).unwrap();
        let mut context = tauri::test::mock_context(tauri::test::noop_assets());
        context.config_mut().plugins.0.insert("updater".into(), json!({"pubkey": public_key.trim(), "endpoints": [], "requireSignedVersion": true}));
        let app = tauri::test::mock_builder().plugin(tauri_plugin_updater::Builder::new().build()).build(context).unwrap();
        let bundle = fixture.join("installed").join(update_archive::APP_NAME);
        fs::create_dir_all(bundle.join("Contents/MacOS")).unwrap();
        fs::write(bundle.join("Contents/MacOS/makeproject"), b"old synthetic executable").unwrap();
        let mut info = plist::Dictionary::new();
        info.insert("CFBundleIdentifier".into(), update_archive::BUNDLE_ID.into());
        info.insert("CFBundleShortVersionString".into(), "0.1.0".into());
        info.insert("CFBundleExecutable".into(), "makeproject".into());
        plist::Value::Dictionary(info).to_file_xml(bundle.join("Contents/Info.plist")).unwrap();
        let executable = bundle.join("Contents/MacOS/makeproject");
        let make_updater = |name: &str, trust_fixture: bool| {
            let certificate = certificate.clone();
            app.updater_builder().executable_path(&executable)
                .endpoints(vec![base.join(&format!("lab/{name}.json")).unwrap()]).unwrap()
                .timeout(Duration::from_secs(5)).no_proxy()
                .configure_client(move |client| {
                    let client = client.https_only(true).no_proxy();
                    if trust_fixture {client.add_root_certificate(certificate.clone())} else {client}
                }).build().unwrap()
        };
        // No global certificate store is changed. A normal client rejects this CA.
        assert!(make_updater("valid", false).check().await.is_err());
        assert!(make_updater("none", true).check().await.unwrap().is_none());
        assert!(make_updater("invalid-json", true).check().await.is_err());
        assert!(make_updater("missing", true).check().await.is_err());
        let update = make_updater("valid", true).check().await.unwrap().unwrap();
        assert_eq!(update.version, "9.0.0");
        let bytes = update.download(|_, _| {}, || {}).await.unwrap();
        update_archive::validate(&bytes, &update.version).unwrap();
        assert_eq!(update_archive::bundle_version(&bundle).unwrap(), "0.1.0");
        let mut corrupted = bytes.clone(); corrupted.push(1);
        assert!(update.install(&corrupted).is_err());
        assert_eq!(update_archive::bundle_version(&bundle).unwrap(), "0.1.0");
        for case in ["tampered", "wrong-version", "wrong-key", "unversioned"] {
            let candidate = make_updater(case, true).check().await.unwrap().unwrap();
            assert!(candidate.download(|_, _| {}, || {}).await.is_err(), "{case}");
            assert!(candidate.install(if case == "tampered" {&corrupted} else {&bytes}).is_err(), "{case}");
            assert_eq!(update_archive::bundle_version(&bundle).unwrap(), "0.1.0");
        }
        for case in ["wrong-bundle", "linked-bundle"] {
            let candidate = make_updater(case, true).check().await.unwrap().unwrap();
            let payload = candidate.download(|_, _| {}, || {}).await.unwrap();
            assert!(update_archive::validate(&payload, &candidate.version).is_err(), "{case}");
        }
        let backup = fixture.join("backup.app");
        copy_bundle(&bundle, &backup).unwrap();
        update.install(&bytes).unwrap();
        assert_eq!(update_archive::bundle_version(&bundle).unwrap(), "9.0.0");
        assert_eq!(update_archive::bundle_version(&backup).unwrap(), "0.1.0");
        restore_backup(&backup, &bundle).unwrap();
        assert_eq!(update_archive::bundle_version(&bundle).unwrap(), "0.1.0");
        fs::write(fixture.join("result.json"), serde_json::to_vec_pretty(&json!({
            "passed": true, "transport": "temporary loopback HTTPS", "system_trust_changed": false,
            "real_plugin_check_download_verify_install": true, "rollback_verified": true,
            "rejected": ["untrusted TLS", "invalid JSON", "HTTP 404", "tampered archive", "wrong signed version", "wrong key", "missing signed version", "wrong bundle", "archive link"],
            "installed_application_touched": false, "gui_launched": false
        })).unwrap()).unwrap();
    }
}
