from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_menubar_packaged_assets_are_available(fresh_mp):
    import threadkeeper.menubar_app as menubar_app

    src = menubar_app._package_source_dir()

    assert src.name == "macos-agent-status"
    assert (src / "ThreadKeeperAgentStatus.swift").exists()
    assert (src / "Info.plist").exists()
    assert (src / "build.sh").exists()


def test_menubar_packaged_assets_match_dev_source():
    repo = Path(__file__).resolve().parents[1]
    dev_src = repo / "apps" / "macos-agent-status"
    package_src = repo / "threadkeeper" / "assets" / "macos-agent-status"

    for name in (
        "ThreadKeeperAgentStatus.swift",
        "Info.plist",
        "README.md",
        "build.sh",
        "install.sh",
    ):
        assert (package_src / name).read_text(encoding="utf-8") == (
            dev_src / name
        ).read_text(encoding="utf-8")


def test_menubar_status_item_uses_idle_chip_and_running_gears():
    repo = Path(__file__).resolve().parents[1]
    swift = (
        repo / "apps" / "macos-agent-status" / "ThreadKeeperAgentStatus.swift"
    ).read_text(encoding="utf-8")

    assert "NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)" in swift
    assert "NSPopover()" in swift
    assert "NSHostingController(" in swift
    assert "MenuBarExtra" not in swift
    assert "button.imagePosition = .imageOnly" in swift
    assert 'button.title = ""' in swift
    assert 'button.title = " TK' not in swift
    assert 'return "TK ' not in swift
    assert "statusPollInterval: TimeInterval = 120.0" in swift
    assert "Timer.scheduledTimer(withTimeInterval: statusPollInterval" in swift
    assert "Timer(timeInterval: gearSpinInterval" in swift
    assert "gearFrameStepDegrees = 17.0" in swift
    assert "largeGearDiameter: CGFloat = 12.0" in swift
    assert "smallGearDiameter: CGFloat = 9.0" in swift
    assert "-angle * largeGearDiameter / smallGearDiameter" in swift
    assert "drawGearSymbol(" in swift
    assert "by: 45.0" not in swift
    assert 'makeTemplateSymbolImage("memorychip")' in swift
    assert 'NSImage(systemSymbolName: "gearshape.fill"' in swift
    assert "store.snapshot.runningLoopCount > 0" in swift
    assert "store.snapshot.runningCount > 0" not in swift
    assert "button.image = gearFrames" in swift
    assert "TimelineView" not in swift
    assert "refreshInFlight" in swift
    assert "Task.detached(priority: .utility)" in swift
    assert "nonisolated private static func runStatusCommand" in swift
    assert "store.openEnvSettings()" in swift
    assert '.help("Settings")' in swift
    assert '.help("Refresh")' not in swift
    assert "ThreadKeeperToggleBar" in swift
    assert "store.toggleThreadKeeper()" in swift
    assert "refreshThreadKeeperToggleState()" in swift
    assert "try Self.setThreadKeeperDisabled(" in swift
    assert "Task.detached(priority: .utility)" in swift
    assert "requestThreadKeeperRestart(timeout: 5.0)" in swift
    assert "waitForExit(_ process: Process, timeout: TimeInterval)" in swift
    assert 'Label(store.isThreadKeeperDisabled ? "Turn On" : "Turn Off", systemImage: "power")' in swift
    assert "ThreadKeeper off: background daemons paused" in swift
    assert 'THREADKEEPER_MENUBAR_RESTART_RSS_MB' in swift
    assert 'runStatusCommand(arguments: ["--cleanup-memory"])' in swift
    assert '.help("Clean memory")' in swift


def test_menubar_popover_shows_before_status_refresh():
    repo = Path(__file__).resolve().parents[1]
    swift = (
        repo / "apps" / "macos-agent-status" / "ThreadKeeperAgentStatus.swift"
    ).read_text(encoding="utf-8")

    start = swift.index("@objc private func togglePopover")
    end = swift.index("    private func updateStatusButton", start)
    body = swift[start:end]

    assert body.index("popover.show(") < body.index("store.refresh()")


def test_menubar_env_settings_window_edits_env_and_presets():
    repo = Path(__file__).resolve().parents[1]
    swift = (
        repo / "apps" / "macos-agent-status" / "ThreadKeeperAgentStatus.swift"
    ).read_text(encoding="utf-8")

    assert "EnvSettingsWindowController" in swift
    assert "ThreadKeeper Settings" in swift
    assert "THREADKEEPER_ENV_FILE" in swift
    assert "~/.threadkeeper/.env" in swift
    assert "threadkeeperEnvPresetSlotsV1" in swift
    assert "(1...3).map" in swift
    assert "struct PresetMenu" in swift
    assert "mergeEnvText(raw:" in swift
    assert "inlineComment(in line: String)" in swift
    assert "enum EnvSettingsSection" in swift
    for section in (
        "CLI Agents", "Learning Loop Agents", "System Automation",
        "Memory & Budgets", "Advanced .env",
    ):
        assert section in swift
    assert "saveRaw(restart:" in swift
    assert "--settings-catalog" in swift
    assert "--refresh-catalog" in swift
    assert "struct CLICatalogEntry" in swift
    assert "modelSource" in swift
    assert "catalogAgeS" in swift
    assert "configuredModelInCatalog" in swift
    assert "TextField(" not in swift
    assert "Custom values: Advanced .env" in swift
    assert "geminiLegacyModelChoices" not in swift
    assert "THREADKEEPER_SPAWN__MODEL__GEMINI" not in swift
    assert 'hasSuffix("__GEMINI")' in swift
    assert "Gemini Legacy was removed" in swift
    assert 'canonicalSettingKey(_ key: String)' in swift
    assert 'THREADKEEPER_SPAWN__MODEL__AGY' in swift
    assert 'return "antigravity"' in swift
    assert "THREADKEEPER_DISABLE_BG_DAEMONS" in swift
    assert "setThreadKeeperDisabled(_ disabled: Bool, restart: Bool)" in swift
    assert "THREADKEEPER_EVOLVE_APPLY_INTERVAL_S" in swift
    assert "THREADKEEPER_SPAWN__LOOP__\\(token)" in swift
    assert "THREADKEEPER_SPAWN__MODEL__\\(token)" in swift
    assert "THREADKEEPER_SPAWN__EFFORT__\\(token)" in swift
    assert "LearningAgentCard" in swift
    assert "AutomationJobCard" in swift
    assert "AutomationScheduleRow" in swift
    assert 'Picker("Schedule"' in swift
    assert 'Toggle(enabled ? "On" : "Off"' in swift
    assert 'Text(envStore.isThreadKeeperDisabled ? "Background paused"' in swift
    assert "AgentSchedule(role: role" in swift
    assert "DisclosureGroup(isExpanded:" in swift
    assert "Manual choices are saved" in swift
    assert "THREADKEEPER_SPAWN_TOKEN_BUDGET" in swift
    assert "THREADKEEPER_SPAWN_COST_BUDGET_USD" in swift
    assert "THREADKEEPER_AUTO_REVIEW" in swift
    assert "THREADKEEPER_CURATOR_WEB_RESEARCH" in swift
    assert swift.count("GridItem(.adaptive(minimum: 340, maximum: .infinity)") == 2
    assert "GridItem(.adaptive(minimum: 340, maximum: 520)" not in swift
    assert 'Text("Default")' not in swift
    assert 'Text("CLI default")' not in swift
    assert "inheritedDefaultLabel(for: definition)" in swift
    control_start = swift.index("    private var control: some View")
    toggle_start = swift.index("case .toggle:", control_start)
    toggle_end = swift.index("case .choice", toggle_start)
    toggle_control = swift[toggle_start:toggle_end]
    assert "selection: effectiveToggleSelection" in toggle_control
    assert 'Text("On").tag("true")' in toggle_control
    assert 'Text("Off").tag("false")' in toggle_control
    assert '.tag("")' not in toggle_control
    assert '"THREADKEEPER_INGEST_INTERVAL_S": "3"' in swift
    assert '"THREADKEEPER_CURATOR_INTERVAL_S": "259200"' in swift
    assert '"THREADKEEPER_SKILL_UPDATE_INTERVAL_S": "302400"' in swift
    assert "humanSchedule(current)" in swift
    automation_card = swift[
        swift.index("struct AutomationJobCard"):
        swift.index("struct AutomationScheduleRow")
    ]
    assert "EnvSettingRow(" not in automation_card
    assert "ImpactBadge" in swift
    assert "scheduleChoices" in swift
    assert 'return "Every \\(intervalLabel(raw))"' in swift
    assert "LazyVGrid(columns: agentColumns" in swift
    assert "LazyVGrid(columns: automationColumns" in swift
    assert "settingsCardSurface()" in swift
    assert "latestVersion" in swift
    assert "updateAvailable" in swift
    assert 'arguments: ["--update-cli", cli.id]' in swift
    assert 'Label("Update", systemImage: "arrow.down.circle")' in swift
    assert 'Text("Latest cloud: \\(latestVersion)")' in swift
    assert "Current runtime:" in swift
    assert "Pending draft preview:" in swift
    assert "Overridden by process environment" in swift
    assert "Process environment overrides .env:" in swift
    assert "hasRuntimeOverride(for role:" in swift
    assert "Active host CLI (fallback Claude)" in swift
    assert "modelEfforts" in swift
    assert "effortOptions(for cli:" in swift
    assert "rawDraftBinding()" in swift
    assert "reconcileDraft(leavingAdvanced:" in swift
    assert "saveDraft(editingAdvanced:" in swift
    assert "reloadEnvWithConfirmation()" in swift
    assert "reloadOnWindowPresentation()" in swift
    assert "loadPresetWithConfirmation(slot:" in swift
    assert "Discard Unsaved Changes" in swift
    assert "sectionSelection" in swift
    assert "# Migrated legacy alias:" in swift
    assert 'CommandGroup(replacing: .appSettings)' in swift
    assert '.accessibilityLabel("Settings presets")' in swift
    assert '.accessibilityLabel("Refresh CLI models and capabilities")' in swift
    assert '"Use inherited \\(concreteDefaultLabel(for: definition)) for \\(definition.title)"' in swift
    assert 'Label("Save Changes", systemImage: "square.and.arrow.down")' in swift
    assert 'Label("Save & Restart", systemImage: "arrow.clockwise")' in swift
    assert 'process.arguments = ["-TERM", "-f", "threadkeeper.server"]' in swift
    assert "Verify provider compatibility before saving." in swift
    assert "preserving: [values[roleModelKey] ?? \"\"]" in swift

    present_start = swift.index("    func present()")
    present_end = swift.index("struct EnvSettingsView", present_start)
    present_body = swift[present_start:present_end]
    assert "reloadOnWindowPresentation()" in present_body
    assert "envStore.loadEnv()" not in present_body

    refresh_start = swift.index("    func refreshCatalog(force:")
    refresh_end = swift.index("    func importRawIntoForm()", refresh_start)
    refresh_body = swift[refresh_start:refresh_end]
    assert "self.values = Self.extractKnownValues" not in refresh_body
    assert "where self.values[key] == nil" in refresh_body


@pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="Swift/AppKit regression harness requires macOS",
)
def test_cold_catalog_hydration_preserves_role_effort_override(tmp_path):
    """Exercise the real Swift store with catalog arriving after raw .env."""
    harness = tmp_path / "SettingsHydrationRegression.swift"
    binary = tmp_path / "settings-hydration-regression"
    harness.write_text(
        r'''
import Foundation

@main
struct SettingsHydrationRegression {
    static func main() throws {
        let catalogJSON = #"""
        {
          "generated_at": 0,
          "active_cli": "codex",
          "clis": [{
            "id": "codex", "name": "Codex", "installed": true,
            "executable": "", "version": "", "models": ["gpt-test"],
            "model_source": "test", "source_updated_at": null,
            "catalog_refreshed_at": 0, "catalog_age_s": 0,
            "stale": false, "error": null, "configured_model": "",
            "configured_model_in_catalog": true, "supports_custom_model": true,
            "effort_options": ["low", "xhigh"],
            "model_efforts": {"gpt-test": ["low", "xhigh"]},
            "effort_mode": "independent", "effort_note": "",
            "configured_effort": ""
          }],
          "agent_roles": [{
            "role": "curator", "name": "Curator", "description": "test",
            "reads": "lessons", "writes": "skills", "impact": "memory_write",
            "interval_key": "THREADKEEPER_CURATOR_INTERVAL_S", "cli": "codex", "cli_source": "CLI default",
            "model": "", "model_source": "CLI native default", "effort": "",
            "effort_source": "CLI native default", "cli_source_key": "",
            "model_source_key": "", "effort_source_key": "",
            "cli_dynamic": false, "cli_inherited": true,
            "model_inherited": true, "effort_inherited": true
          }],
          "mechanical_jobs": [{"id":"extract", "name":"Extract", "description":"test",
            "interval_key": "THREADKEEPER_EXTRACT_INTERVAL_S"}], "runtime_overrides": [], "warnings": []
        }
        """#
        let catalog = try JSONDecoder().decode(
            SettingsCatalogSnapshot.self,
            from: Data(catalogJSON.utf8)
        )
        let store = EnvSettingsStore(agentStore: nil)
        store.rawEnvText = """
        # unrelated
        THREADKEEPER_AUTO_REVIEW=0 # earlier
        THREADKEEPER_AUTO_REVIEW=1 # effective
        UNKNOWN=unchanged
        THREADKEEPER_EXTRACT_INTERVAL_S=600 # test interval
        THREADKEEPER_SPAWN__DEFAULT=codex
        THREADKEEPER_SPAWN__LOOP__CURATOR=codex
        THREADKEEPER_SPAWN__EFFORT__CURATOR=xhigh
        """
        store.values = [:]
        store.catalog = catalog
        store.importRawIntoForm()
        guard store.values["THREADKEEPER_SPAWN__EFFORT__CURATOR"] == "xhigh" else {
            throw NSError(domain: "SettingsHydrationRegression", code: 1)
        }
        store.isLoaded = true
        store.setValue("gpt-test", for: "THREADKEEPER_SPAWN__MODEL__CURATOR")
        guard store.values["THREADKEEPER_SPAWN__EFFORT__CURATOR"] == "xhigh",
              store.rawEnvText.contains("THREADKEEPER_SPAWN__EFFORT__CURATOR=xhigh") else {
            throw NSError(domain: "SettingsHydrationRegression", code: 2)
        }
        let role = catalog.agentRoles[0]
        let cli = "THREADKEEPER_SPAWN__LOOP__CURATOR"
        let key = "THREADKEEPER_EXTRACT_INTERVAL_S"
        store.setValue("auto", for: cli)
        precondition(store.configurationWarnings.isEmpty && store.canSave)
        precondition(store.draftCLI(for: role) == "auto")
        let schedule = store.definition(for: key)!
        guard case .choice(let choices) = schedule.kind else { fatalError() }
        precondition(choices.first { $0.value == "600" }?.label == "10 min")
        precondition(choices.first { $0.value == "3" }?.label == "3 s")
        precondition(store.intervalEnabled(schedule))
        store.setIntervalEnabled(false, for: schedule)
        precondition(!store.intervalEnabled(schedule) && store.values[key] == "0")
        store.setIntervalEnabled(true, for: schedule)
        precondition(store.values[key] == "600")
        store.setValue("750", for: key)
        precondition(store.configurationWarnings.isEmpty && store.canSave)
        store.setValue("-1", for: key)
        precondition(!store.canSave)
        store.setValue("600", for: key)
        store.setValue("codex", for: cli)
        precondition(store.draftEffort(for: role) == "xhigh")
        precondition(store.draftModel(for: role) == "gpt-test")
        for prefix in ["THREADKEEPER_MEMORY_GUARD_", "THREADKEEPER_MEMORY_GUARD_AGG_"] {
            store.setValue("2048", for: prefix + "WARN_MB")
            store.setValue("1024", for: prefix + "KILL_MB")
            precondition(!store.canSave)
            store.setValue("0", for: prefix + "KILL_MB")
            precondition(store.canSave)
            store.setValue("0", for: prefix + "WARN_MB")
        }
        precondition(store.needsLimit("THREADKEEPER_MEMORY_GUARD_POLL_S"))
        store.setValue("768", for: "THREADKEEPER_MEMORY_GUARD_AGG_WARN_MB")
        precondition(!store.needsLimit("THREADKEEPER_MEMORY_GUARD_POLL_S"))
        store.setValue("0", for: "THREADKEEPER_SPAWN_BUDGET_MB")
        precondition(!store.needsLimit("THREADKEEPER_SPAWN_BUDGET_POLL_S"))
        store.setValue("0", for: "THREADKEEPER_SPAWN_MAX_RUNTIME_S")
        precondition(store.needsLimit("THREADKEEPER_SPAWN_BUDGET_POLL_S"))
        precondition(store.saveDraft(editingAdvanced: false, restart: false))
        let reopened = EnvSettingsStore(agentStore: nil)
        reopened.catalog = catalog
        reopened.loadEnv()
        precondition(reopened.values[key] == "600")
        precondition(reopened.draftEffort(for: role) == "xhigh")
        precondition(reopened.rawEnvText.contains("UNKNOWN=unchanged"))
        precondition(reopened.rawEnvText.contains("THREADKEEPER_AUTO_REVIEW=0 # earlier"))
        precondition(reopened.values["THREADKEEPER_AUTO_REVIEW"] == "true")
        precondition(reopened.rawEnvText.contains("# test interval"))
        precondition(reopened.configurationWarnings.isEmpty && reopened.canSave)
    }
}
''',
        encoding="utf-8",
    )
    _run_swift_harness(harness, binary)


def _run_swift_harness(harness, binary):
    source = Path(__file__).resolve().parents[1] / "apps" / "macos-agent-status" / "ThreadKeeperAgentStatus.swift"
    target = f"{platform.machine()}-apple-macos13.0"
    subprocess.run(
        [
            shutil.which("swiftc"), "-Onone", "-parse-as-library",
            "-D", "THREADKEEPER_SETTINGS_TEST", "-target", target,
            "-framework", "SwiftUI", "-framework", "AppKit",
            str(source), str(harness), "-o", str(binary),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    env = dict(os.environ, HOME=str(binary.parent),
               THREADKEEPER_ENV_FILE=str(binary.parent / "test.env"))
    subprocess.run([str(binary)], check=True, timeout=15, env=env)


@pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="Swift/AppKit regression harness requires macOS",
)
def test_notification_history_preserves_details_and_bounds_deduplicated_history(tmp_path):
    harness = tmp_path / "NotificationHistoryRegression.swift"
    binary = tmp_path / "notification-history-regression"
    harness.write_text(r'''
import Foundation
import UserNotifications

@main
struct NotificationHistoryRegression {
    @MainActor
    static func main() {
        let suite = "threadkeeper-notification-test-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        precondition(NotificationHistory.load(defaults: defaults).isEmpty)

        let body = "A complete failure reason\n" + String(repeating: "details ", count: 100)
        func record(_ index: Int, body: String) -> NotificationRecord {
            let content = UNMutableNotificationContent()
            content.title = "Model router loop failed"
            content.subtitle = "Model router"
            content.body = body
            let request = UNNotificationRequest(identifier: "event-\(index)", content: content, trigger: nil)
            return NotificationRecord(request: request, date: Date(timeIntervalSince1970: Double(index)))
        }

        NotificationHistory.record([record(1, body: "old")], defaults: defaults)
        NotificationHistory.record([record(1, body: body)], defaults: defaults)
        let restored = NotificationHistory.load(defaults: defaults)
        precondition(restored.count == 1)
        precondition(restored[0].body == body)
        precondition(restored[0].details == "Model router loop failed\nModel router\n" + body)

        let many = (2...205).map { record($0, body: "reason \($0)") }
        let history = NotificationHistory.record(many, defaults: defaults)
        precondition(history.count == NotificationHistory.limit)
        precondition(history.first?.id == "event-205")
        precondition(history.last?.id == "event-6")
        precondition(NotificationHistory.load(defaults: defaults).count == 200)

        defaults.set(Data("broken".utf8), forKey: NotificationHistory.defaultsKey)
        precondition(NotificationHistory.load(defaults: defaults).isEmpty)
        NotificationHistory.record([record(1, body: body)], defaults: defaults)
        precondition(NotificationHistory.load(defaults: defaults).first?.body == body)
    }
}
''', encoding="utf-8")
    _run_swift_harness(harness, binary)


def test_settings_role_taxonomy_comes_from_shared_python_metadata():
    from threadkeeper.agent_metadata import AGENT_ROLE_NAMES, MECHANICAL_JOBS

    assert AGENT_ROLE_NAMES == (
        "shadow_observer", "archivist", "candidate_reviewer", "proposal_verifier", "curator",
        "curator_researcher", "dialectic_validator", "probe_runner", "evolve_researcher",
        "evolve_reviewer", "evolve_applier", "model_router",
    )
    mechanical = {item["id"] for item in MECHANICAL_JOBS}
    assert {"ingest", "extract", "dialectic_miner", "thread_janitor"} <= mechanical
    assert not mechanical.intersection(AGENT_ROLE_NAMES)


def test_settings_cover_every_status_schedule_and_match_runtime_defaults(fresh_mp):
    from threadkeeper.agent_metadata import AGENT_ROLES, MECHANICAL_JOBS
    from threadkeeper.agent_status import _LOOP_DEFS
    from threadkeeper.config import Settings

    keys = {item["interval_key"] for item in (*AGENT_ROLES, *MECHANICAL_JOBS)}
    keys.discard("")
    assert keys == {"THREADKEEPER_" + loop["interval"] for loop in _LOOP_DEFS}
    swift = (Path(__file__).resolve().parents[1] / "apps" / "macos-agent-status"
             / "ThreadKeeperAgentStatus.swift").read_text()
    table = swift.split("private let scheduleDefaultValues:", 1)[1].split("\n]", 1)[0]
    defaults = dict(re.findall(r'"(THREADKEEPER_\w+)": "([\d.]+)"', table))
    assert defaults.keys() == keys
    for key, seconds in defaults.items():
        field = key.removeprefix("THREADKEEPER_").lower()
        assert float(seconds) == Settings.model_fields[field].default, key


def test_menubar_source_falls_back_to_packaged_assets(fresh_mp, tmp_path, monkeypatch):
    import threadkeeper.menubar_app as menubar_app

    monkeypatch.setattr(menubar_app, "_dev_source_dir", lambda: tmp_path / "missing")

    assert menubar_app._source_dir() == menubar_app._package_source_dir()


def test_app_current_requires_matching_source_fingerprint(tmp_path):
    import threadkeeper.menubar_app as menubar_app

    src = tmp_path / "source"
    src.mkdir()
    for name in menubar_app.SOURCE_FILES:
        (src / name).write_text(f"{name}\n", encoding="utf-8")

    app = tmp_path / menubar_app.APP_BUNDLE
    binary = app / "Contents" / "MacOS" / menubar_app.APP_NAME
    plist = app / "Contents" / "Info.plist"
    binary.parent.mkdir(parents=True)
    plist.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text("old binary\n", encoding="utf-8")
    plist.write_text("<plist></plist>\n", encoding="utf-8")

    assert menubar_app._app_is_current(src, app) is False

    marker = menubar_app._source_fingerprint_path(app)
    marker.parent.mkdir(parents=True)
    marker.write_text(menubar_app._source_fingerprint(src) + "\n", encoding="utf-8")

    assert menubar_app._app_is_current(src, app) is True

    (src / "ThreadKeeperAgentStatus.swift").write_text("// changed\n", encoding="utf-8")

    assert menubar_app._app_is_current(src, app) is False


def test_install_app_builds_from_task_log_scratch_without_executable_bit(
    fresh_mp,
    tmp_path,
    monkeypatch,
):
    import threadkeeper.menubar_app as menubar_app

    src = tmp_path / "source"
    src.mkdir()
    (src / "ThreadKeeperAgentStatus.swift").write_text("// swift\n", encoding="utf-8")
    (src / "Info.plist").write_text("<plist></plist>\n", encoding="utf-8")
    build = src / "build.sh"
    build.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    build.chmod(0o644)

    task_logs = tmp_path / "tasks"
    monkeypatch.setattr(menubar_app, "TASK_LOG_DIR", task_logs)
    calls = []

    def fake_run(args, timeout=60, cwd=None):
        calls.append((args, timeout, Path(cwd)))
        app_dir = Path(cwd) / "build" / menubar_app.APP_BUNDLE
        bin_dir = app_dir / "Contents" / "MacOS"
        bin_dir.mkdir(parents=True)
        (app_dir / "Contents" / "Info.plist").write_text(
            "<plist></plist>\n",
            encoding="utf-8",
        )
        (bin_dir / menubar_app.APP_NAME).write_text("binary\n", encoding="utf-8")
        marker = menubar_app._source_fingerprint_path(app_dir)
        marker.parent.mkdir()
        marker.write_text(args[2] + "\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=f"{app_dir}\n")

    monkeypatch.setattr(menubar_app, "_run", fake_run)

    installed = tmp_path / "Applications" / menubar_app.APP_BUNDLE
    assert menubar_app._install_app(src, installed) is True

    assert calls
    assert calls[0][0][0] == "/bin/bash"
    assert calls[0][0][1] == str(task_logs / "menubar-build" / "source" / "build.sh")
    assert calls[0][2] == task_logs / "menubar-build" / "source"
    assert (installed / "Contents" / "Info.plist").exists()
    assert (installed / "Contents" / "MacOS" / menubar_app.APP_NAME).exists()
    marker = menubar_app._source_fingerprint_path(installed)
    assert marker.read_text(encoding="utf-8").strip() == menubar_app._source_fingerprint(
        src
    )
    assert not (src / "build").exists()


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="macOS build")
def test_installed_app_keeps_its_signature(fresh_mp, tmp_path, monkeypatch):
    from threadkeeper import menubar_app

    monkeypatch.setattr(menubar_app, "TASK_LOG_DIR", tmp_path / "tasks")
    installed = tmp_path / "Applications" / menubar_app.APP_BUNDLE
    src = menubar_app._package_source_dir()
    assert menubar_app._install_app(src, installed)
    assert menubar_app._app_is_current(src, installed)
    subprocess.run(["codesign", "--verify", "--strict", str(installed)], check=True)


def test_running_app_is_stale_when_process_started_before_binary(tmp_path, monkeypatch):
    import threadkeeper.menubar_app as menubar_app

    app = tmp_path / menubar_app.APP_BUNDLE
    binary = app / "Contents" / "MacOS" / menubar_app.APP_NAME
    binary.parent.mkdir(parents=True)
    binary.write_text("binary\n", encoding="utf-8")
    binary.touch()

    monkeypatch.setattr(menubar_app, "_app_pids", lambda: [123])
    monkeypatch.setattr(
        menubar_app,
        "_process_start_time",
        lambda pid: binary.stat().st_mtime - 10.0,
    )

    assert menubar_app._running_app_is_stale(app) is True


def test_pytest_disables_menubar_autolaunch(fresh_mp):
    assert fresh_mp["config"].MENUBAR_AUTO_LAUNCH is False


@pytest.mark.parametrize("isolated", ["1", "TrUe"])
def test_isolated_server_skips_menubar_even_when_enabled(fresh_mp, monkeypatch, isolated):
    import threadkeeper.menubar_app as menubar_app

    monkeypatch.setenv("THREADKEEPER_ISOLATED_DB", isolated)
    monkeypatch.setattr(menubar_app.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(menubar_app, "MENUBAR_AUTO_LAUNCH", True)

    def unexpected_command(args, **kwargs):
        pytest.fail(f"isolated run attempted {args}")

    monkeypatch.setattr(menubar_app, "_run", unexpected_command)

    menubar_app.ensure_menubar_app()

    assert not menubar_app._installed_app().exists()
    assert not menubar_app._launch_agent_plist().exists()


def test_ensure_menubar_restarts_stale_running_app(fresh_mp, tmp_path, monkeypatch):
    import threadkeeper.menubar_app as menubar_app

    src = tmp_path / "source"
    src.mkdir()
    app = tmp_path / "Applications" / menubar_app.APP_BUNDLE
    plist = tmp_path / "agent.plist"
    task_logs = tmp_path / "tasks"
    calls = []
    running = {"value": True}

    monkeypatch.delenv("THREADKEEPER_ISOLATED_DB")
    monkeypatch.setattr(menubar_app, "_attempted", False)
    monkeypatch.setattr(menubar_app.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(menubar_app, "MENUBAR_AUTO_LAUNCH", True)
    monkeypatch.setattr(menubar_app, "SPAWNED_CHILD", False)
    monkeypatch.setattr(menubar_app, "WRITE_ORIGIN", "foreground")
    monkeypatch.setattr(menubar_app, "TASK_LOG_DIR", task_logs)
    monkeypatch.setattr(menubar_app, "_source_dir", lambda: src)
    monkeypatch.setattr(menubar_app, "_installed_app", lambda: app)
    monkeypatch.setattr(menubar_app, "_app_is_current", lambda source, installed: True)
    monkeypatch.setattr(menubar_app, "_running_app_is_stale", lambda installed: True)
    monkeypatch.setattr(menubar_app, "_ensure_status_command", lambda: None)
    monkeypatch.setattr(menubar_app, "_install_app", lambda source, installed: True)
    monkeypatch.setattr(menubar_app, "_write_launch_agent", lambda installed: plist)
    monkeypatch.setattr(menubar_app, "_bootstrap_launch_agent", lambda path: calls.append(("bootstrap", path)))

    def fake_app_running():
        return running["value"]

    def fake_terminate():
        calls.append(("terminate",))
        running["value"] = False

    def fake_run(args, timeout=60, cwd=None):
        calls.append(tuple(args))
        if args[:1] == ["open"]:
            running["value"] = True
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(menubar_app, "_app_running", fake_app_running)
    monkeypatch.setattr(menubar_app, "_terminate_running_app", fake_terminate)
    monkeypatch.setattr(menubar_app, "_run", fake_run)

    menubar_app.ensure_menubar_app()

    assert ("terminate",) in calls
    assert ("bootstrap", plist) in calls
    assert ("open", str(app)) in calls
