//! Offline Tauri signature verification; never signs, installs, or uses a network.
//!
//! Follows the updater's verify_signature ordering: verify the archive and global
//! signature FIRST, then compare the authenticated trusted-comment version.
//! https://github.com/tauri-apps/plugins-workspace/blob/v2/plugins/updater/src/updater.rs

use base64::{engine::general_purpose::STANDARD, Engine};
use minisign_verify::{PublicKey, Signature};
use semver::Version;
use std::{env, fs, path::Path};

fn envelope(path: &Path) -> Result<String, String> {
    let metadata = fs::metadata(path).map_err(|_| "Cannot read signature/public-key file")?;
    if !metadata.is_file() || metadata.len() > 65536 {
        return Err("Signature/public-key file must be a small regular text file".into());
    }
    let text = fs::read_to_string(path).map_err(|_| "Invalid signature/public-key text")?;
    let bytes = STANDARD
        .decode(text.trim())
        .map_err(|_| "Invalid Tauri base64 envelope")?;
    String::from_utf8(bytes).map_err(|_| "Invalid UTF-8 in Tauri envelope".into())
}

fn signed_version(comment: &str, expected: &str) -> Result<String, String> {
    let versions: Vec<_> = comment
        .split('\t')
        .filter_map(|field| field.strip_prefix("version:"))
        .collect();
    // Stricter than the upstream first-match parser: ambiguous comments fail.
    if versions.len() != 1 {
        return Err(
            "Signature must authenticate exactly one app version; sign with --app-version".into(),
        );
    }
    let signed = Version::parse(versions[0].trim_start_matches('v'))
        .map_err(|_| "Authenticated app version is not semantic versioning")?;
    let announced = Version::parse(expected).map_err(|_| "Expected app version is invalid")?;
    if signed != announced {
        return Err("Authenticated app version does not match the release version".into());
    }
    Ok(signed.to_string())
}

fn run() -> Result<(), String> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    if args.len() != 4 {
        return Err(
            "Usage: makeproject-update-verifier ARCHIVE SIGNATURE PUBLIC_KEY VERSION".into(),
        );
    }
    let expected = args[3].to_str().ok_or("Version must be UTF-8")?;
    Version::parse(expected).map_err(|_| "Expected app version is invalid")?;
    let public_key = PublicKey::decode(&envelope(Path::new(&args[2]))?)
        .map_err(|_| "Invalid minisign public key")?;
    let signature = Signature::decode(&envelope(Path::new(&args[1]))?)
        .map_err(|_| "Invalid minisign signature")?;
    let data = fs::read(&args[0]).map_err(|_| "Cannot read archive")?;
    // Includes verification of minisign's global signature over its trusted comment.
    public_key
        .verify(&data, &signature, true)
        .map_err(|_| "Cryptographic signature verification failed")?;
    let version = signed_version(signature.trusted_comment(), expected)?;
    println!(
        "{}",
        serde_json::json!({
            "signature_cryptographically_verified": true,
            "signed_version_verified": true,
            "signed_version": version,
            "verifier": "minisign-verify 0.3.0",
        })
    );
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::signed_version;

    #[test]
    fn authenticated_version_matches_semver_including_prerelease_and_build() {
        assert_eq!(
            signed_version(
                "timestamp:1\tfile:a\tversion:v0.6.0-beta.1+build",
                "0.6.0-beta.1+build"
            )
            .unwrap(),
            "0.6.0-beta.1+build"
        );
        assert!(signed_version("version:0.6.0", "0.6.1").is_err());
        assert!(signed_version("version:0.6.0+a", "0.6.0+b").is_err());
    }

    #[test]
    fn version_must_be_explicit_unique_and_valid() {
        for comment in [
            "timestamp:1\tfile:version:0.6.0",
            "version:0.6.0\tversion:0.6.1",
            "version:",
            "version:nightly",
        ] {
            assert!(signed_version(comment, "0.6.0").is_err(), "{comment}");
        }
    }
}
