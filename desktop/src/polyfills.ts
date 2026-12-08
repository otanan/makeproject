// macOS 11 ships WebKit 14. Keep the startup path usable before React,
// editor models, or library requests touch newer JavaScript APIs.
import 'core-js/actual/structured-clone';
import 'core-js/actual/array/at';
import 'core-js/actual/object/has-own';
import 'wicg-inert';
