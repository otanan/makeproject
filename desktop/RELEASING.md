# MakeProject production releases

The production desktop app is MakeProject 3.x, bundle `MakeProject.app`, executable `makeproject`, identifier `com.makeproject.app`. The supported baseline remains Apple Silicon on macOS 11, matching the public PyQt 2.3.5 package. Keep Lab and the old PyQt app/library available for comparison until local acceptance is complete.

## Two updater formats in one release

The old PyQt updater requests the latest stable GitHub release and chooses a ZIP asset. Version 2.3.5 chooses the first ZIP; later PyQt source chooses `MakeProject.zip`. Every production release must therefore provide exactly one ZIP named `MakeProject.zip`, containing `MakeProject.app`.

The Tauri app uses the pinned production public key and this stable manifest:

`https://github.com/otanan/makeproject/releases/latest/download/latest.json`

The manifest references an immutable archive, for example:

`https://github.com/otanan/makeproject/releases/download/v3.0.0/MakeProject.app.tar.gz`

Upload these five assets together before exposing the release:

- `MakeProject.zip` for existing PyQt clients and manual installation.
- `MakeProject.app.tar.gz` for the signed Tauri updater.
- `MakeProject.app.tar.gz.sig` containing the Tauri minisign signature with authenticated app version.
- `latest.json`, containing notes, publication date and the Apple Silicon archive/signature.
- `SHA256SUMS`, covering the complete local candidate, including retained verification reports.

`publish-production-release.py` stages a draft, verifies downloaded bytes for all assets and then publishes it as the latest stable release. It refuses mismatched existing drafts and public releases; it never deletes or overwrites uploaded assets.

## Signing and compatibility

The current distribution is **ad-hoc Apple signed, without Developer ID notarization**, retaining the existing distribution baseline. Do not describe it as notarized. Updater cryptographic signatures are separate: the Tauri updater requires a valid pinned-key signature and an authenticated release version even when the app's Apple signature is ad-hoc.

The private updater key is outside this repository at `~/.tauri/makeproject-updater.key`, with owner-only permissions; its public companion ends in `.pub`. Preserve a secure backup of the private key for future updates. Never commit it, paste it into output, or upload it as an artifact. A different key cannot update already distributed apps unless a deliberate key-rotation migration is shipped first.

Build the worker using a Python distribution compatible with macOS 11, such as the official python.org universal2 build. A local Homebrew interpreter can embed a much newer minimum OS. `bundle_compatibility.py` checks every Mach-O file, including the Python runtime, extension modules and dependent libraries. It rejects missing arm64 slices, a minimum OS above 11, unsupported links, and incorrect app metadata. `package-app.py` runs this check before staging and signing `desktop/_AI/build/MakeProject.app`.

## Build, prepare and review

From the repository root, build using the root Makefile and the documented compatible worker interpreter. Development app builds may disable automatic Tauri updater artifact generation; the release preparation command signs the final staged app explicitly.

Build the offline signature verifier once:

```sh
cargo build --locked --release --manifest-path desktop/scripts/update-verifier/Cargo.toml
```

Create a new candidate directory; existing candidates are never replaced:

```sh
python3 desktop/scripts/prepare-production-release.py \
    --app desktop/_AI/build/MakeProject.app \
    --notes _AI/release-notes.md \
    --pub-date 2026-12-07T20:00:00Z \
    --output _AI/release-candidate-3.0.0
```

Use the intended release date/time, not the example above. The script verifies every native component and Apple signature, creates both archives, signs the Tauri archive, verifies that signature offline, creates the manifest and records the actual signing status and file hashes. Its signing output is withheld to prevent accidental key disclosure.

Run the local publication preflight with the full approved commit SHA. This default command performs no GitHub writes and does not read GitHub credentials:

```sh
python3 desktop/scripts/publish-production-release.py \
    --candidate _AI/release-candidate-3.0.0 \
    --commit FULL_COMMIT_SHA
```

The preflight re-verifies signatures, pinned key, manifest, all checksums, native compatibility and code signing. It checks that every app file in the legacy ZIP has the exact same bytes as in the authenticated Tauri archive. Review migration, save/cancel, generation shutdown, update replacement/relaunch and rollback using disposable app copies/libraries before publication.

## Publish after final checks

Commit the reviewed source and push the approved commit to `main`. The publication helper requires that exact commit to be the current remote `main`, checks existing release tags, and never publishes an existing public version again. Invoke the same command with `--publish` only after the release is approved:

```sh
python3 desktop/scripts/publish-production-release.py \
    --candidate _AI/release-candidate-3.0.0 \
    --commit FULL_COMMIT_SHA \
    --publish
```

Authentication uses the configured Git credential helper, never a token in a command argument. Download redirects strip authorization before contacting another host. If a check fails after a draft is created, it remains a draft for inspection; no incomplete update is offered to users. Rerunning resumes only a matching draft and matching immutable assets. After publication, inspect the public release and verify that the stable manifest and legacy ZIP resolve to this version.

No GitHub Actions release credentials or Apple signing identities were configured at the December 7, 2026 audit. Future CI needs the same compatible macOS toolchain and a securely stored updater signing key; add Developer ID credentials only when moving to a notarized Apple distribution.

## Data safety and rollback

MakeProject 3 imports a copy of the selected PyQt or Lab library. It does not mutate old template locations. Preserve the previous app bundle and original library until the new version has been verified. For this maintainer's migration, choose Lab because it contains the newest edits.

A local installer must check the target process has quit, retain a complete previous-bundle backup, stage the new app beside the destination, verify its signature/version, and only then exchange the bundle. Never overwrite a running app. App rollback and library rollback are separate: the previous PyQt app should continue using its untouched PyQt library; it cannot directly read Tauri metadata. No automatic merge of old and new template edits is attempted.
