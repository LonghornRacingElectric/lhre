#if DEBUG
import EstopCore
import SwiftUI

// The main screen in each state, for the canvas of Xcode. The values are samples, so a
// preview needs no BEVO, no network and no key. ScreenTests checks the real words.

/// The main screen, with STOP at its real place. In the app, STOP is in its own window.
private struct Sample: View {
    let screen: Screen
    var conditions = Conditions(battery: 82)
    var isPressed = false

    var body: some View {
        MainView(screen: screen, conditions: conditions, openSetup: screen.holdsCar ? nil : {},
                 arm: { _ in }, go: { _ in })
            .overlay {
                GeometryReader { proxy in
                    let height = StopControl.height(in: proxy.size)
                    StopSample(screen: screen, isPressed: isPressed)
                        .frame(height: height)
                        .offset(y: proxy.size.height - height)
                }
                .ignoresSafeArea()
            }
    }
}

private struct StopSample: UIViewRepresentable {
    let screen: Screen
    let isPressed: Bool

    func makeUIView(context: Context) -> StopFace { StopFace() }
    func updateUIView(_ face: StopFace, context: Context) {
        face.show(note: screen.stopNote, isBad: screen.stopNoteIsBad, isPressed: isPressed)
    }
}

extension Screen {
    fileprivate static let stopped = Screen(
        look: .stopped, title: "Stopped", line: "You pressed STOP.", mission: "Off", relay: "Open",
        action: .arm(epoch: 1), stopNote: "Stop received")
    fileprivate static let armed = Screen(
        look: .armed, title: "Armed", line: "This phone has control.", mission: "Ready",
        relay: "Closed", action: .go(epoch: 1), holdsCar: true)
    fileprivate static let driving = Screen(
        look: .go, title: "Driving", line: "This phone has control.", mission: "Driving",
        relay: "Closed", action: .note(Message("Keep this app open.", "If you leave it, Orion stops.")),
        holdsCar: true)
}

#Preview("Stopped") { Sample(screen: .stopped) }

#Preview("Stop is on") {
    Sample(screen: Screen(
        look: .stopped, title: "Stop is on",
        line: "sam pressed STOP. Orion does not report. Look at the car.", action: .arm(epoch: 1),
        hint: "Look at Orion before you arm."))
}

#Preview("Stopped, with a fault") {
    Sample(screen: Screen(
        look: .stopped, title: "Stopped", line: "a-long-name-1234 and 2 more phones pressed STOP.",
        mission: "Emergency", relay: "Open", badValues: ["Mission"],
        banner: .init("Orion did not arm.", "The link is too new. Wait 2 s, then try again."),
        fault: .init("The planner gets no new cones", "PERCEPTION_STALE"), action: .arm(epoch: 1),
        hint: "Reset Orion before you arm."))
}

#Preview("Armed, waiting") {
    Sample(screen: Screen(
        look: .armed, title: "Armed", line: "This phone has control.", mission: "Off", relay: "Closed",
        action: .note(.init("Waiting for Orion to be ready.",
                            "You can start it 5 s after the mission is Ready.")),
        holdsCar: true))
}

#Preview("Armed, relay open") {
    Sample(screen: Screen(
        look: .armed, title: "Armed", line: "This phone has control.", mission: "Ready", relay: "Open",
        badValues: ["Relay"],
        action: .note(.init("Waiting for the relay to close.",
                            "You can start Orion when the relay is Closed.")),
        holdsCar: true))
}

#Preview("Armed, Go in 3 s") {
    Sample(screen: Screen(
        look: .armed, title: "Armed", line: "This phone has control.", mission: "Ready",
        relay: "Closed", action: .goIn(seconds: 3), holdsCar: true))
}

#Preview("Armed") { Sample(screen: .armed) }

#Preview("Go") {
    Sample(screen: Screen(
        look: .go, title: "Go", line: "Waiting for Orion to drive.", mission: "Ready", relay: "Closed",
        action: .note(.init("Orion can drive off now.", "If it does not, press STOP and arm it again.")),
        holdsCar: true))
}

#Preview("Driving") { Sample(screen: .driving) }

#Preview("Driving, bad phone") {
    Sample(screen: .driving, conditions: Conditions(battery: 12, heat: .critical, isLowPower: true))
}

#Preview("Stopped, the build ends") {
    Sample(screen: .stopped, conditions: Conditions(battery: 82, appEnds: "App ends today"))
}

#Preview("STOP pressed") { Sample(screen: .driving, isPressed: true) }

#Preview("Finished") {
    Sample(screen: Screen(
        look: .finished, title: "Finished", line: "Orion reports the end of the run.",
        mission: "Finished", relay: "Closed",
        action: .note(.init("Press STOP.",
                            "Orion can still move until you do. "
                                + "Restart the mission software before the next run.")),
        holdsCar: true))
}

#Preview("Another phone") {
    Sample(screen: Screen(
        look: .go, title: "Driving", line: "sam has control.", mission: "Driving", relay: "Closed",
        action: .note(.init("Watch the car.", "You can press STOP at any time."))))
}

#Preview("Emergency") {
    Sample(screen: Screen(
        look: .emergency, title: "Emergency", line: "The LiDAR sends no data. Fault\u{A0}LIDAR_STALE.",
        mission: "Emergency", relay: "Closed", badValues: ["Mission"],
        action: .note(.init("Press STOP.", "Orion needs a reset before the next run.")), holdsCar: true))
}

#Preview("Stopping") {
    Sample(screen: Screen(
        look: .stopping, title: "Stopping", line: "Orion still reports driving.", mission: "Driving",
        relay: "Closed", badValues: ["Mission", "Relay"],
        action: .note(.init("Watch the car.", "If it keeps going, stop it another way.")),
        stopNote: "Stop received"))
}

#Preview("Stopping, after 1 s") {
    Sample(screen: Screen(
        look: .stopping, title: "Stopping", line: "The relay is still closed.", mission: "Emergency",
        relay: "Closed", badValues: ["Mission", "Relay"],
        action: .note(.init("Stop the car another way.", "The car may still move.", isLoud: true)),
        stopNote: "Stop received"))
}

#Preview("Stop sent") {
    Sample(screen: Screen(
        look: .unconfirmed, title: "Stop sent", line: "Orion has not confirmed it.", mission: "Driving",
        relay: "Closed",
        action: .note(.init("Watch the car.", "This phone repeats STOP until Orion answers.")),
        stopNote: "Not confirmed"))
}

#Preview("No link") {
    Sample(screen: Screen(
        look: .noLink, title: "No link", line: "Last seen driving, 3\u{A0}s ago.",
        action: .note(.init("Stop the car another way.", "Press STOP too. It may not get through.",
                            isLoud: true)),
        stopNote: "May not reach Orion"))
}
#endif
