import AppIntents

/// Stop for the Action Button, Shortcuts, Siri and Spotlight.
///
/// It runs in the background and needs no unlock. An intent that opens the app
/// first would wait for a face or a code on a locked phone. The result is whether
/// BEVO confirmed the Stop.
struct StopIntent: AppIntent {
    static let title: LocalizedStringResource = "Stop the car"
    static let description = IntentDescription("Sends Stop to BEVO until BEVO confirms it.")
    static let supportedModes: IntentModes = .background
    static let authenticationPolicy = IntentAuthenticationPolicy.alwaysAllowed

    @MainActor
    func perform() async throws -> some ReturnsValue<Bool> & ProvidesDialog {
        let isConfirmed = await EstopController.shared.stopFromIntent()
        return .result(value: isConfirmed, dialog: isConfirmed ? "BEVO confirmed the Stop."
                       : "Stop is not confirmed. BEVO does not answer. Open the app.")
    }
}

/// iOS offers an app shortcut for the Action Button without more steps in Shortcuts.
struct Shortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: StopIntent(), phrases: ["Stop the car with \(.applicationName)"],
                    shortTitle: "Stop the car", systemImageName: "octagon.fill")
    }
}
