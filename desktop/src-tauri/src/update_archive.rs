//! Conservative pre-install validation, before the updater extracts any files.
use flate2::read::GzDecoder;
use std::{collections::HashSet, io::{Cursor, Read}, path::{Component, Path, PathBuf}};

pub const APP_NAME: &str = "MakeProject.app";
pub const BUNDLE_ID: &str = "com.makeproject.app";
pub const MAX_DOWNLOAD: u64 = 512 * 1024 * 1024;
const WORKER: &str = "Contents/Resources/worker/makeproject-prototype-worker";

pub fn bundle_version(bundle: &Path) -> Result<String, String> {
    let info = plist::Value::from_file(bundle.join("Contents/Info.plist"))
        .map_err(|error| format!("Cannot read the MakeProject bundle metadata: {error}"))?;
    let info = info.as_dictionary().ok_or("Invalid bundle metadata")?;
    if info.get("CFBundleIdentifier").and_then(plist::Value::as_string) != Some(BUNDLE_ID) {
        return Err("The update target is not the MakeProject app.".into());
    }
    info.get("CFBundleShortVersionString").and_then(plist::Value::as_string)
        .map(str::to_owned).ok_or_else(|| "Missing MakeProject bundle version".into())
}

pub fn installed_bundle(executable: &Path) -> Result<PathBuf, String> {
    let bundle = executable.parent().and_then(Path::parent).and_then(Path::parent)
        .ok_or("Updates require a packaged MakeProject.app")?;
    if bundle.file_name().and_then(|name| name.to_str()) != Some(APP_NAME)
        || executable.parent().and_then(Path::file_name).and_then(|name| name.to_str()) != Some("MacOS")
        || std::fs::symlink_metadata(bundle).map_err(|error| error.to_string())?.file_type().is_symlink() {
        return Err("Updates require the real, installed MakeProject.app bundle.".into());
    }
    bundle_version(bundle)?;
    Ok(bundle.to_owned())
}

fn member_path(path: &Path) -> Result<String, String> {
    let raw = path.to_str().ok_or("Archive path is not UTF-8")?;
    let value = raw.trim_end_matches('/');
    if value.contains('\\') || value.chars().any(char::is_control)
        || value.split('/').any(|part| matches!(part, "" | "." | ".."))
        || path.components().any(|part| !matches!(part, Component::Normal(_)))
        || !(value == APP_NAME || value.starts_with(&format!("{APP_NAME}/"))) {
        return Err("The update archive contains an unsafe path or another app bundle.".into());
    }
    Ok(value.to_owned())
}

fn architecture(header: &[u8]) -> Result<(), String> {
    let expected = if cfg!(target_arch = "aarch64") {0x0100000c} else {0x01000007};
    if header.len() < 8 {return Err("Truncated executable header".into());}
    let be = |offset| u32::from_be_bytes(header[offset..offset + 4].try_into().unwrap());
    let le = |offset| u32::from_le_bytes(header[offset..offset + 4].try_into().unwrap());
    let found = match &header[..4] {
        [0xcf, 0xfa, 0xed, 0xfe] => le(4) == expected,
        [0xfe, 0xed, 0xfa, 0xcf] => be(4) == expected,
        [0xca, 0xfe, 0xba, 0xbe] | [0xca, 0xfe, 0xba, 0xbf] => {
            let count = be(4) as usize;
            let width = if header[3] == 0xbf {32} else {20};
            count > 0 && count <= 16 && header.len() >= 8 + width * count
                && (0..count).any(|i| be(8 + i * width) == expected)
        }
        _ => false,
    };
    if found {Ok(())} else {Err("An update executable does not support this Mac's architecture.".into())}
}

pub fn validate(bytes: &[u8], version: &str) -> Result<(), String> {
    if bytes.len() as u64 > MAX_DOWNLOAD {return Err("Update exceeds the 512 MiB download limit.".into());}
    let mut archive = tar::Archive::new(GzDecoder::new(Cursor::new(bytes)));
    let mut paths = HashSet::new();
    let mut info = None;
    let mut executables = std::collections::HashMap::new();
    let mut total = 0_u64;
    for entry in archive.entries().map_err(|error| error.to_string())? {
        let mut entry = entry.map_err(|error| error.to_string())?;
        let path = member_path(&entry.path().map_err(|error| error.to_string())?)?;
        if !paths.insert(path.clone()) || paths.len() > 100_000 {
            return Err("The update archive contains duplicate paths or too many entries.".into());
        }
        let kind = entry.header().entry_type();
        // Current packaging has regular files/directories only. Refuse links
        // rather than relying on an extractor's platform-dependent link behavior.
        if !(kind.is_file() || kind.is_dir()) {
            return Err("MakeProject updater archives must contain regular files/directories only; links and special files are unsupported.".into());
        }
        total = total.checked_add(entry.size()).ok_or("Invalid archive size")?;
        if total > 2 * 1024 * 1024 * 1024 {return Err("Unpacked update exceeds the 2 GiB limit.".into());}
        let relative = path.strip_prefix(&format!("{APP_NAME}/")).unwrap_or("");
        if relative == "Contents/Info.plist" {
            if !kind.is_file() || entry.size() > 1024 * 1024 {return Err("Invalid update bundle metadata.".into());}
            let mut data = Vec::new();
            entry.read_to_end(&mut data).map_err(|error| error.to_string())?;
            info = Some(plist::Value::from_reader(Cursor::new(data)).map_err(|error| error.to_string())?);
        } else if relative.starts_with("Contents/MacOS/") || relative == WORKER {
            if !kind.is_file() || entry.header().mode().map_err(|error| error.to_string())? & 0o111 == 0 {
                return Err("Required update executable is not a regular executable file.".into());
            }
            let mut header = Vec::new();
            entry.take(4096).read_to_end(&mut header).map_err(|error| error.to_string())?;
            executables.insert(relative.to_owned(), header);
        }
    }
    let info = info.as_ref().and_then(plist::Value::as_dictionary).ok_or("Update has no valid Info.plist")?;
    if info.get("CFBundleIdentifier").and_then(plist::Value::as_string) != Some(BUNDLE_ID)
        || info.get("CFBundleShortVersionString").and_then(plist::Value::as_string) != Some(version) {
        return Err("Update bundle identity/version does not match the signed MakeProject release.".into());
    }
    let executable = info.get("CFBundleExecutable").and_then(plist::Value::as_string).ok_or("Missing update executable name")?;
    if executable.is_empty() || executable.contains('/') || executable.contains('\\') || matches!(executable, "." | "..") {
        return Err("Invalid update executable name".into());
    }
    for relative in [format!("Contents/MacOS/{executable}"), WORKER.to_owned()] {
        architecture(executables.get(&relative).ok_or_else(|| format!("Update is missing {relative}"))?)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unsafe_or_other_bundle_paths_are_rejected() {
        for path in ["../escape", "/tmp/escape", "MakeProject Lab.app/Contents/Info.plist", "MakeProject.app/../escape", "MakeProject.app/Contents\\escape"] {
            assert!(member_path(Path::new(path)).is_err(), "{path}");
        }
        assert!(member_path(Path::new("MakeProject.app/Contents/Info.plist")).is_ok());
    }
    #[test]
    fn required_architecture_is_checked_without_execution() {
        let mut header = vec![0xcf, 0xfa, 0xed, 0xfe];
        header.extend_from_slice(&(if cfg!(target_arch = "aarch64") {0x0100000c_u32} else {0x01000007_u32}).to_le_bytes());
        assert!(architecture(&header).is_ok());
        assert!(architecture(b"not a program").is_err());
        assert!(architecture(&header[..4]).is_err());
    }
}
