const COMMANDS: &[&str] = &[
    "platform_info",
    "list_audio_devices",
    "list_system_audio_sources",
    "start_level_test",
    "stop_level_test",
    "start_capture",
    "pause_capture",
    "resume_capture",
    "stop_capture",
    "capture_status",
    "take_screenshot",
    "byok_key_status",
    "byok_key_save",
    "byok_key_read",
    "byok_key_delete",
    "hide_main_to_tray",
    "presenter_open",
    "presenter_update",
    "presenter_close",
    "presenter_snapshot",
    "presenter_subscribe",
    "presenter_request_screenshot",
    "presenter_privacy_capability",
    "presenter_open_private",
    "presenter_verify_privacy",
    "presenter_redact",
];

fn main() {
    // Each app command gets an explicit allow-/deny- permission; capabilities must
    // grant them individually (nothing is allowed by default).
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("failed to run tauri-build");
}
