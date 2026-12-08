# Python engine and persistence boundary

`vendor/makeproject` contains copied Qt-free code from MakeProject 2.7.7 plus the
pure preview builder extracted from its Qt controller. `vendor-manifest.json`
records source and copied hashes. The original engine, library, constants and
package initialization remain byte-identical; no production checkout is needed
at runtime. The original 83 core tests run unchanged against this package.

## Process roles

- `worker.py` normally renders preview snapshots through `engine_adapter.py`.
  It redirects engine reads into a disposable directory. Hosts can terminate
  superseded previews or stop them after two seconds.
- `worker.py --service` runs `service.py` with a persistent library root.
  Saves, recovery sessions and imports are serialized and locked. Staged library
  replacements have a journal and rollback; an expected revision detects outside
  changes before saving. Preview cancellation never reaches this process.
- `worker.py --render-generation` evaluates a generation snapshot in a separate
  child with a 30-second deadline. The durable service then stages output and
  publishes it without replacing existing paths. Failed publication rolls back
  files created by that operation.

The hosts communicate over JSON-lines process pipes. Python does not listen on
any network port. Browser HTTP transport belongs to Vite on loopback only.
Protocol version 1 and frontend types are defined in `src/serviceTypes.ts`.

## Storage and copying

The public desktop defaults to `~/Library/Application Support/MakeProject Library`.
Browser hosts and tests use separate temporary roots. `MAKEPROJECT_LIBRARY_DIR`
selects an explicit root; `MAKEPROJECT_LAB_DATA_DIR` remains a compatibility alias.
`MAKEPROJECT_DATA_DIR` belongs to the disposable engine, not durable storage.
`library/projects`, `library/files` and `library/settings.json` hold saved data;
`session.json` holds recovery drafts independently. Copy-import resolves the
production app's configured template/token paths, copies their contents, archives
preferences without enabling their original paths, and retains prior Lab data
and drafts under `backups`. Symbolic links and case-conflicting paths are rejected
before a copy or save replaces anything. Imports are capped at 15 MB while the
bridge uses whole-workspace snapshots.

This is data separation, not a Python security sandbox. As in MakeProject,
user-authored snippets can run normal local Python. The app copies the working
library only through explicit, reviewed copy actions.

## First-run upgrade

Native production enables `MAKEPROJECT_MIGRATION_ENABLED=1`. The UI requests
`migration_status` before `load`. If a PyQt or Lab source exists, ordinary load
and writes return `MIGRATION_REQUIRED` until the user chooses `migrate_legacy`
with `source: "pyqt" | "lab" | "fresh"`. A reviewed source fingerprint is required
for copying. Existing modern libraries always take precedence and do not rescan
older sources. Ordinary development/test hosts do not scan real user libraries.
Packaged-worker fixtures can set `MAKEPROJECT_PYQT_SOURCE_DIR` and
`MAKEPROJECT_LAB_SOURCE_DIR` to disposable source roots without changing `HOME`.
These overrides are unset in ordinary app launches.

`legacy_migration.py` reads PyQt's separate configured project, file and token
paths, including the old `file_templates.yaml` format. It preserves hierarchy,
binary bytes, file modes, tokens, Python settings and portable UI preferences;
the original preferences and copied source data are archived under `backups`.
Unavailable custom paths produce a retryable error instead of sample data.

The Lab option copies its active routed library, assets, backups and recovery
session, including unsaved changes and UI preferences. Sources are never opened
as writable services. Copy fingerprints are checked again before commit.
Migration prepares a private stage, writes a recovery journal and publishes
`library` last; a restart finishes interrupted publication before loading.
`migration.json` records source paths, fingerprint, warnings and copy time.
Original PyQt and Lab locations remain protected against moves and generated
output. Choosing a fresh library is explicit and leaves both originals intact.

## Verification and development

```sh
python3 -m unittest discover -s backend -p test_service.py
PYTHONPATH=backend python3 -m unittest test_worker.WorkerTests
node --test tests/library-transport.test.mjs
```

The old `server.py` is only a reference harness for preview supervisor tests;
neither normal launcher starts its Python HTTP server. Node and Rust transport
checks cover the active host implementations.

Hosts prefer the bundled worker in `src-tauri/resources/worker`. Set
`MAKEPROJECT_PROTOTYPE_SOURCE=1` and `MAKEPROJECT_PROTOTYPE_PYTHON` when developing
against Python source, or rebuild with `python3 scripts/build-worker.py`.
The PyInstaller build includes the service, rendering adapter and complete core.
Browser Host/Origin checks permit only the configured loopback frontend; JSON
requests are bounded and no permissive CORS headers are sent.
