# MakeProject desktop

The user authorized production integration and release on December 7, 2026. This source is the production Tauri app; the sibling Lab and its library remain available for comparison.

- Use four-space indentation and `_AI` for generated artifacts. Keep credentials and signing keys outside version control.
- Test using disposable libraries; never reset or overwrite a live library. Migrations copy original data and preserve recovery paths.
- Launch browser and native tests with approved escalated execution on this Mac to avoid sandbox-induced crash reports. Keep background tests unfocused.
- Keep entry-page CSS external. Packaged Tauri CSP must be tested for Monaco colors and line geometry.
- Build and verify before replacing apps or publishing. Preserve rollback bundles and check running processes before app replacement.
