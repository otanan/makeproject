# MakeProject desktop

The production MakeProject 3 app uses Tauri/Rust for the Mac shell and file/update operations, React/TypeScript with Monaco for the interface, and a bundled Python worker for generation and library storage. No Python installation is required by users.

## Source map

- `src/`: workspace, editors, settings, library controls, public release history.
- `src-tauri/`: native window/menu/drop support, worker supervision, authenticated updater.
- `backend/`: durable library service, first-run migration, generation, assets, and regression tests.
- `backend/vendor/makeproject/`: deliberate Qt-free engine snapshot. `preview.py` is extracted from the legacy GUI; do not replace it with the root PyQt module. Review and port engine changes explicitly while retaining parity tests.
- `tests/`: browser scenarios and release/archive verification tests.
- `scripts/`: isolated preview bridge, build, packaging, signing, and publication helpers.
- `LAB-CHANGELOG.md`: historical prototype development record, not the public release history.

The root legacy Python GUI remains for comparison. Main production versions come from `package.json` and the matching Cargo/Tauri configurations.

## Local development

Use Node, a current stable Rust toolchain (3.0 was built with Rust 1.100.1), Xcode command-line tools, and Python 3.10+ with PyYAML for source development. Native release builds additionally require PyInstaller and a Python distribution whose binaries support the target macOS version.

```sh
npm ci
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-build.txt
MAKEPROJECT_LIBRARY_DIR=/private/tmp/makeproject-development npm run tauri -- dev
```

The development worker can use `MAKEPROJECT_PROTOTYPE_PYTHON` to select an interpreter. This environment name is retained for existing test harnesses. Browser previews default to a separate `MakeProject Browser` library.

## Isolated verification

```sh
PYTHONPATH=backend:backend/vendor .venv/bin/python -m unittest discover -s backend -p 'test_*.py'
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
cd src-tauri && cargo test --lib
```

Run the browser test server in one terminal and the tests in another:

```sh
MAKEPROJECT_LAB_DATA_DIR=/private/tmp/makeproject-browser-tests \
MAKEPROJECT_LAB_TEST_MODE=1 MAKEPROJECT_MIGRATION_ENABLED=0 npm run dev
npm test
```

For another port, pass `-- --port PORT` and set `MAKEPROJECT_PREVIEW_PORT=PORT` on the server and `MAKEPROJECT_LAB_TEST_URL=http://127.0.0.1:PORT` on the test runner. Test-reset endpoints require an explicitly isolated temporary library. Browser-launch commands must run with normal process permissions on macOS; sandboxed Chrome launches can produce crash reports.

`MAKEPROJECT_LIBRARY_DIR` selects a Tauri library. `MAKEPROJECT_DATA_DIR` is reserved for disposable legacy engine rendering. Native diagnostic environment variables retain their historical `MAKEPROJECT_LAB_*` names, and automatically disable personal migration discovery.

## Building

From the repository root, `make build WORKER_PYTHON=/path/to/compatible/venv/bin/python` builds a local production bundle in `desktop/_AI/build/MakeProject.app`. It never installs or publishes. The packaging check rejects native components that require a macOS version newer than 11.0 or omit arm64 support. The worker executable's internal name remains `makeproject-prototype-worker` to preserve its tested protocol; it is not a visible product name.

Use an official Python macOS distribution supporting macOS 11 for release builds. Homebrew Python on a current Mac may target a much newer OS. The 3.0 release was built from Python.org Python 3.14.2, PyInstaller 6.20.0, and PyYAML 6.0.3. Verify the resulting app after packaging; a successful compiler run alone is insufficient.

## Library migration

Native production startup enables first-run migration. `migration_status` reports candidate sources and content fingerprints. `migrate_legacy` requires the reviewed source fingerprint, stages a copy, verifies the source has not changed, records provenance, and publishes the new library last through a recoverable journal. An existing production library is never overwritten by first-run import. Tests use constructor-provided fixture roots.

The production root is `~/Library/Application Support/MakeProject Library`; older PyQt defaults remain under `MakeProject`, and Lab remains under `MakeProject Lab`. Custom PyQt project/file/token paths and Lab library routing are honored. Qt-specific geometry is archived rather than interpreted as Tauri geometry. The app does not synchronize old and new libraries after import.

See [RELEASING.md](RELEASING.md) for distribution and rollback.
