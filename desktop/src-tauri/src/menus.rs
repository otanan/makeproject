use serde_json::{json, Value};
use tauri::menu::{Menu, MenuBuilder, MenuItem, PredefinedMenuItem, Submenu, SubmenuBuilder};
use tauri::{AppHandle, Emitter, Manager};

struct CommandItem {
    action: &'static str,
    title: &'static str,
    accelerator: Option<&'static str>,
}

const SETTINGS: CommandItem = CommandItem {action: "settings", title: "Settings…", accelerator: Some("CmdOrCtrl+,")};
const UPDATES: CommandItem = CommandItem {action: "updates", title: "Check for Updates…", accelerator: None};
const FILE: &[CommandItem] = &[
    CommandItem {action: "new-project", title: "New Project Template…", accelerator: Some("CmdOrCtrl+N")},
    CommandItem {action: "import-project", title: "Import Project Templates…", accelerator: Some("CmdOrCtrl+O")},
    CommandItem {action: "save", title: "Save", accelerator: Some("CmdOrCtrl+S")},
    CommandItem {action: "reload", title: "Reload Templates", accelerator: Some("CmdOrCtrl+Shift+R")},
    CommandItem {action: "library-undo", title: "Undo Library Change", accelerator: None},
    CommandItem {action: "library-redo", title: "Redo Library Change", accelerator: None},
    CommandItem {action: "export-project", title: "Export Project Template…", accelerator: Some("CmdOrCtrl+Shift+S")},
    CommandItem {action: "generate", title: "Generate Project…", accelerator: Some("CmdOrCtrl+Enter")},
    CommandItem {action: "close", title: "Close Window", accelerator: Some("CmdOrCtrl+W")},
];
const EDIT: &[CommandItem] = &[
    CommandItem {action: "undo", title: "Undo", accelerator: Some("CmdOrCtrl+Z")},
    CommandItem {action: "redo", title: "Redo", accelerator: Some("CmdOrCtrl+Shift+Z")},
    CommandItem {action: "select-all", title: "Select All", accelerator: Some("CmdOrCtrl+A")},
    CommandItem {action: "find", title: "Find…", accelerator: Some("CmdOrCtrl+F")},
    CommandItem {action: "find-template", title: "Find Template…", accelerator: Some("CmdOrCtrl+P")},
    // Ctrl+Space is reserved by macOS input-source switching on many systems.
    // Monaco retains its editor shortcut; the native item supplies a menu path.
    CommandItem {action: "suggestions", title: "Show Suggestions", accelerator: None},
];
const VIEW: &[CommandItem] = &[
    CommandItem {action: "toggle-resources", title: "Show/Hide Resource Panel", accelerator: Some("CmdOrCtrl+J")},
    CommandItem {action: "increase-font", title: "Increase Editor Font Size", accelerator: Some("CmdOrCtrl+=")},
    CommandItem {action: "decrease-font", title: "Decrease Editor Font Size", accelerator: Some("CmdOrCtrl+-")},
    CommandItem {action: "reset-layout", title: "Reset Panel Layout", accelerator: None},
];
const HELP: &[CommandItem] = &[
    CommandItem {action: "help", title: "MakeProject Help", accelerator: None},
    CommandItem {action: "history", title: "What’s New", accelerator: None},
];

fn commands() -> impl Iterator<Item = &'static CommandItem> {
    [&SETTINGS, &UPDATES].into_iter().chain(FILE).chain(EDIT).chain(VIEW).chain(HELP)
}

fn item(app: &AppHandle, command: &CommandItem) -> tauri::Result<MenuItem<tauri::Wry>> {
    MenuItem::with_id(app, format!("makeproject.{}", command.action), command.title, true, command.accelerator)
}

fn command_menu(app: &AppHandle, title: &str, commands: &[CommandItem]) -> tauri::Result<Submenu<tauri::Wry>> {
    let menu = Submenu::new(app, title, true)?;
    for command in commands { menu.append(&item(app, command)?)?; }
    Ok(menu)
}

pub fn build(app: &AppHandle) -> tauri::Result<Menu<tauri::Wry>> {
    let application = SubmenuBuilder::new(app, "MakeProject")
        .item(&PredefinedMenuItem::about(app, Some("About MakeProject"), None)?)
        .separator()
        .item(&item(app, &SETTINGS)?)
        .item(&item(app, &UPDATES)?)
        .separator()
        .item(&PredefinedMenuItem::services(app, None)?)
        .separator()
        .item(&PredefinedMenuItem::hide(app, Some("Hide MakeProject"))?)
        .item(&PredefinedMenuItem::hide_others(app, None)?)
        .item(&PredefinedMenuItem::show_all(app, None)?)
        .separator()
        // The native Quit action reaches RunEvent::ExitRequested. It must keep
        // using the app's Save/Discard/Cancel guard, never call process::exit.
        .item(&PredefinedMenuItem::quit(app, Some("Quit MakeProject"))?)
        .build()?;
    let file = command_menu(app, "File", FILE)?;
    let edit = SubmenuBuilder::new(app, "Edit")
        // Monaco owns model history and selection. Route these through the
        // frontend, which falls back to native text editing for regular fields.
        .item(&item(app, &EDIT[0])?)
        .item(&item(app, &EDIT[1])?)
        .separator()
        .item(&PredefinedMenuItem::cut(app, None)?)
        .item(&PredefinedMenuItem::copy(app, None)?)
        .item(&PredefinedMenuItem::paste(app, None)?)
        .item(&item(app, &EDIT[2])?)
        .separator()
        .build()?;
    for command in &EDIT[3..] { edit.append(&item(app, command)?)?; }
    let view = command_menu(app, "View", VIEW)?;
    let window = SubmenuBuilder::new(app, "Window")
        .item(&PredefinedMenuItem::minimize(app, None)?)
        .item(&PredefinedMenuItem::fullscreen(app, None)?)
        .separator()
        .item(&PredefinedMenuItem::bring_all_to_front(app, None)?)
        .build()?;
    let help = command_menu(app, "Help", HELP)?;
    #[cfg(target_os = "macos")]
    {
        window.set_as_windows_menu_for_nsapp()?;
        help.set_as_help_menu_for_nsapp()?;
    }
    MenuBuilder::new(app).items(&[&application, &file, &edit, &view, &window, &help]).build()
}

pub fn action_for_id(id: &str) -> Option<&'static str> {
    let action = id.strip_prefix("makeproject.")?;
    commands().find(|command| command.action == action).map(|command| command.action)
}

pub fn dispatch(app: &AppHandle, id: &str) {
    if let Some(action) = action_for_id(id) {
        if let Some(window) = app.get_webview_window("main") {
            let _ = window.emit("makeproject-menu", json!({"action": action}));
        }
    }
}

pub fn manifest() -> Value {
    json!(commands().map(|command| json!({
        "action": command.action, "title": command.title, "accelerator": command.accelerator,
    })).collect::<Vec<_>>())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashSet;

    #[test]
    fn menu_commands_have_unique_ids_and_accelerators() {
        let mut actions = HashSet::new();
        let mut accelerators = HashSet::new();
        for command in commands() {
            assert!(actions.insert(command.action));
            if let Some(accelerator) = command.accelerator { assert!(accelerators.insert(accelerator)); }
            assert_eq!(action_for_id(&format!("makeproject.{}", command.action)), Some(command.action));
        }
        assert!(actions.contains("close"));
        assert!(actions.contains("save"));
        assert!(!actions.contains("quit"), "Quit must retain the native ExitRequested guard");
        assert_eq!(action_for_id("makeproject.unknown"), None);
        assert_eq!(action_for_id("save"), None);
    }
}
