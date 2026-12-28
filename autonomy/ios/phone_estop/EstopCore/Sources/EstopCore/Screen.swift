import Foundation

/// Everything that the main screen says, as plain values. The views only draw it,
/// so the tests can check the rules of the protocol page without a phone.
public struct Screen: Equatable, Sendable {
    /// The color and the symbol of the state.
    public enum Look: Sendable {
        case stopped, armed, go, noLink
        /// The state is still GO, but the car reports the end of the run.
        case finished
        /// BEVO did not confirm a Stop.
        case unconfirmed
        /// BEVO confirmed it, but the car does not show it yet.
        case stopping
        /// A phone has control, and the car reports an emergency.
        case emergency
    }

    /// The one thing to do now, apart from Stop. The epoch is the one on this screen,
    /// and an Arm or a Go must carry it.
    public enum Action: Equatable, Sendable {
        case arm(epoch: UInt32)
        case go(epoch: UInt32)
        /// Only time is missing for the Go. It is the time that is left, rounded up.
        case goIn(seconds: Int)
        case note(Message)
    }

    public struct Message: Equatable, Sendable {
        public let title: String
        public var detail = ""
        /// Nothing on the screen is more important.
        public var isLoud = false
    }

    public struct Value: Equatable, Identifiable, Sendable {
        public let name: String
        public let text: String
        public var isBad = false
        public var id: String { name }
    }

    public struct Fault: Equatable, Sendable {
        /// Plain words without a period.
        public let words: String
        /// The name in lhr_safety, for the person who looks for the cause.
        public let name: String
        public var sentence: String { "\(words). \(code)" }
        /// Each screen writes the name in this way, on one line.
        public var code: String { "Fault\u{A0}\(name)." }
    }

    public var look: Look
    public var title: String
    /// Who or what caused the state. At most two lines on each phone.
    public var line: String
    /// What the car reports. All are `Unknown` without a link, so that nobody reads an
    /// old value as a fact.
    public var values: [Value]
    /// The result of the last press or the last hold.
    public var banner: Message?
    public var fault: Fault?
    public var action: Action
    /// What the operator must do before the Arm that `action` offers.
    public var hint: String?
    /// Whether BEVO answers this phone now. Until it does, a Stop may not arrive.
    public var stopReady: Bool
    public var stopNote: String
    public var stopNoteIsBad: Bool
    /// This phone sends the proof that lets the car move.
    public var holdsCar: Bool
    /// A phone, this one or another one, armed the car.
    public var isArmed: Bool
    /// The car may move, or this phone still tries to stop it.
    public var keepsAwake: Bool
    /// For the debug screen. Empty without a link.
    public var link: [Value] = []

    init(_ logic: PhoneLogic, sendError: String?, sentSincePress: Bool,
         link numbers: LinkNumbers?, at now: Nanoseconds) {
        // Every part of the screen reads this one, so that the parts agree.
        let isLive = logic.showsLink(at: now)
        let status = logic.status
        let error = sendError.map { $0 + "." }
        stopReady = isLive
        holdsCar = logic.mode == .holding || logic.mode == .going
        isArmed = holdsCar || (isLive && status?.state != .stopped)
        keepsAwake = holdsCar || logic.mode == .stopping
            || logic.carMayMove || (status.map { $0.state != .stopped } ?? false)
        values = Self.values(isLive ? status : nil)

        if logic.mode == .stopping {
            look = .unconfirmed
            title = sentSincePress ? "Stop sent" : "Not sent"
            line = error ?? (sentSincePress ? "Orion has not confirmed it." : "This phone tries again.")
        } else if let status, isLive {
            (look, title) = Self.headline(status, carMayMove: logic.carMayMove)
            line = look == .emergency
                ? Self.fault(status.fault)?.sentence ?? "Orion reports an emergency, but no fault."
                : Self.line(status, holds: holdsCar, carMayMove: logic.carMayMove)
        } else {
            look = .noLink
            title = "No link"
            let seen = status.map {
                Self.lastSeen($0, carMayMove: logic.carMayMove, age: logic.statusAge(at: now) ?? 0)
            }
            line = [error, seen].compactMap(\.self).joined(separator: " ")
            if line.isEmpty { line = "Orion has not answered yet." }
        }

        // The emergency line already says the fault.
        if let status, isLive, look != .emergency { fault = Self.fault(status.fault) }
        if let status, isLive { link = Self.link(status, numbers) }
        banner = logic.notice.flatMap(Self.banner)
        action = Self.action(logic, look: look, isLive: isLive, sendError: sendError,
                             sentSincePress: sentSincePress, now)
        if case .arm = action { hint = status.flatMap(Self.hint) }

        // Whether a press now can arrive, or what BEVO said about the last one.
        if logic.mode == .stopping {
            stopNote = sentSincePress ? "Not confirmed" : "STOP did not leave this phone"
        } else if !isLive {
            stopNote = sendError == nil ? "May not reach Orion" : "This phone cannot send a STOP"
        } else if case .stopConfirmed = logic.notice {
            // The words do not say that the car stopped. Nobody here knows.
            stopNote = "Stop received"
        } else {
            stopNote = "Connected to Orion"
        }
        stopNoteIsBad = !isLive || logic.mode == .stopping
    }

    // MARK: - The headline and its sentence

    /// `STOPPED` is only the state of BEVO, but a person reads it as "the car stands still".
    private static func headline(_ status: StatusPacket, carMayMove: Bool) -> (Look, String) {
        switch (status.state, status.mission) {
        case (.stopped, _) where carMayMove: (.stopping, "Stopping")
        case (.stopped, _): (.stopped, isUnseen(status) ? "Stop is on" : "Stopped")
        case (_, .emergency): (.emergency, "Emergency")
        case (.armed, _): (.armed, "Armed")
        case (.go, .driving): (.go, "Driving")
        case (.go, .finished): (.finished, "Finished")
        case (.go, _): (.go, "Go")
        }
    }

    /// BEVO stops the car, but nobody measured it.
    private static func isUnseen(_ status: StatusPacket) -> Bool {
        status.state == .stopped && status.mission == .unknown && status.relay == .unknown
    }

    private static func line(_ status: StatusPacket, holds: Bool, carMayMove: Bool) -> String {
        guard status.state == .stopped else {
            guard holds else { return control(status) }
            if status.state == .armed || status.mission == .driving { return "This phone has control." }
            return switch status.mission {
            case .unknown: "Orion does not report. Look at the car."
            case .finished: "Orion reports the end of the run."
            default: "Waiting for Orion to drive."
            }
        }
        // The phones that also pressed STOP would push the car out of the two lines.
        let why = reason(status, withPhones: !carMayMove)
        if carMayMove {
            let isDriving = status.mission == .driving
            // The operator knows about the own press, so the car comes first.
            if status.reason == .stop, status.flags.contains(.stateByYou), status.stopCount < 2 {
                return isDriving ? "Orion still reports driving." : "The relay is still closed."
            }
            if status.reason == .noGo, isDriving { return why + " It still reports driving." }
            if status.reason == .relayOpened, !isDriving { return "The relay opened, then closed again." }
            if status.reason == .goUnused, isDriving {
                return "Orion did not start in time, but now it reports driving."
            }
            return why + (isDriving ? " Orion still reports driving." : " The relay is still closed.")
        }
        guard isUnseen(status) else { return why }
        // The line has space for about 70 characters. The headline and the two unknown
        // values also say that the car does not report.
        return [why + " Orion does not report. Look at the car.", why + " Look at the car."]
            .first { $0.count <= 65 } ?? why
    }

    /// Who armed the car, if this phone does not hold it.
    private static func control(_ status: StatusPacket) -> String {
        // For example after a restart of the app. BEVO stops the car soon.
        status.flags.contains(.active)
            ? "This phone gave up control." : "\(status.stateBy) has control."
    }

    private static func reason(_ status: StatusPacket, withPhones: Bool) -> String {
        let isYou = status.flags.contains(.stateByYou)
        // BEVO names the first phone and counts all of them.
        let more = status.stopCount < 2 ? "" : " and \(status.stopCount - 1) more"
        let phones = more.isEmpty ? "" : status.stopCount == 2 ? " phone" : " phones"
        let name = isYou ? "You" : status.stateBy
        switch status.reason {
        case .stop: return "\(name)\(more)\(phones) pressed STOP."
        // This phone reads a new status, so its own link is back.
        case .linkLost: return isYou ? "The link was lost. It is back now." : "\(name) lost the link."
        // The banner says why, but only on the phone that did it.
        case .released:
            return isYou ? "Your phone gave up control." : "\(name)'s phone gave up control."
        case .noGo: return "Orion drove without a Go from a phone."
        case .relayOpened: return "The relay opened."
        case .goUnused:
            // A car that became silent after the Go can have started.
            return status.mission == .unknown
                ? "Orion reported no start in time." : "Orion did not start in time."
        case .boot, .clock:
            let why = status.reason == .boot
                ? "The computer on Orion restarted." : "Orion had a clock error."
            guard withPhones, status.stopCount > 0 else { return why }
            // BEVO can still name a phone that pressed Stop before it.
            let phones = "\(name)\(more) also pressed STOP."
            // The line has space for about 70 characters.
            return status.reason == .boot && why.count + phones.count > 64
                ? "Orion restarted. \(phones)" : "\(why) \(phones)"
        }
    }

    private static func lastSeen(_ status: StatusPacket, carMayMove: Bool,
                                 age: Nanoseconds) -> String {
        let what = switch headline(status, carMayMove: carMayMove).0 {
        case .stopped: "with Stop on"
        case .stopping: "stopping"
        case .armed: "armed"
        case .emergency: "in emergency"
        case .finished: "finished"
        default: status.mission == .driving ? "driving" : "in Go"
        }
        return "Last seen \(what), \(duration(age)) ago."
    }

    // MARK: - What the car reports

    private static func values(_ status: StatusPacket?) -> [Value] {
        guard let status else {
            return [Value(name: "Mission", text: "Unknown"), Value(name: "Relay", text: "Unknown")]
        }
        let runs = status.state != .stopped
        return [
            Value(name: "Mission", text: status.mission.wireName.capitalized,
                  isBad: status.mission == .emergency
                    || (status.state != .go && status.mission == .driving)),
            Value(name: "Relay", text: status.relay.wireName.capitalized,
                  isBad: status.relay == (runs ? .open : .closed)),
        ]
    }

    private static func link(_ status: StatusPacket, _ numbers: LinkNumbers?) -> [Value] {
        func text(_ time: Nanoseconds?) -> String { time.map { "\($0 / .ms(1)) ms" } ?? "Unknown" }
        return [Value(name: "Link age", text: text(numbers?.age)),
                Value(name: "Round trip", text: text(numbers?.roundTrip)),
                Value(name: "Fault", text: faultName(status.fault), isBad: fault(status.fault) != nil)]
    }

    /// The names of `Fault` in lhr_safety, and what each one means. A test compares the
    /// names.
    static let faults = [
        ("NONE", ""),
        ("ODOM_STALE", "The position and speed are missing"),
        ("EKF_DIVERGED", "The position estimate is wrong"),
        ("LIDAR_STALE", "The LiDAR sends no data"),
        ("GEOFENCE", "Orion left its test area"),
        ("STEER_TRACKING", "The steering does not follow"),
        ("CMD_STALE", "The controller is silent"),
        ("CMD_INVALID", "The controller sent a bad command"),
        ("IMU_STALE", "The IMU sends no data"),
        ("WHEEL_STALE", "The wheel speeds are missing"),
        ("MISSION_STALE", "The mission manager is silent"),
        ("PERCEPTION_STALE", "The planner gets no new cones"),
        ("CLOCK_STEP", "The computer's clock jumped"),
        ("PATH_STALE", "The path planner is silent"),
        ("LIDAR_BLIND", "The LiDAR sees almost nothing"),
        ("SPEED_CAP", "Orion is too fast for this mission"),
    ]

    static func faultName(_ code: UInt8) -> String {
        if code == Wire.unknown8 { return "UNKNOWN" }
        return Int(code) < faults.count ? faults[Int(code)].0 : "\(code)"
    }

    static func fault(_ code: UInt8) -> Fault? {
        guard code != 0, code != Wire.unknown8 else { return nil }
        let words = Int(code) < faults.count ? faults[Int(code)].1 : "Orion reports an unknown fault"
        return Fault(words: words, name: faultName(code))
    }

    // MARK: - What to do now

    /// A Stop did not leave the phone, or it shows no effect after 1 s.
    static let warning = Message(title: "Stop the car another way.", detail: "The car may still move.",
                                 isLoud: true)

    private static func action(_ logic: PhoneLogic, look: Look, isLive: Bool, sendError: String?,
                               sentSincePress: Bool, _ now: Nanoseconds) -> Action {
        // BEVO cannot confirm a Stop that did not leave the phone, so do not wait for it.
        // Without a link, the note for that warns too.
        if (isLive || logic.mode == .stopping) && logic.stopFails(at: now)
            || (logic.mode == .stopping && !sentSincePress) {
            return .note(warning)
        }
        guard let status = logic.status, isLive else {
            return .note(noLinkNote(logic, sendError: sendError, now))
        }
        if logic.mode == .stopping { return .note(repeats) }
        if look == .stopping {
            return .note(Message(title: "Watch the car.",
                                 detail: "If it keeps going, stop it another way."))
        }
        if look == .emergency {
            return .note(Message(title: "Press STOP.", detail: (logic.holds ? "" : control(status) + " ")
                                 + "Orion needs a reset before the next run."))
        }
        switch (logic.mode, status.state) {
        case (.arming, _): return .note(Message(title: "Waiting for Orion to arm."))
        case (.going, _): return .note(Message(title: "Waiting for Orion to start."))
        case (_, .stopped):
            // BEVO accepts an Arm in FINISHED, but the car cannot start before a reset.
            if logic.canArm(at: now), status.mission != .finished { return .arm(epoch: status.epoch) }
            return .note(noArmNote(logic, status))
        case (.holding, .armed):
            if let wait = logic.goWait(at: now) {
                return wait == 0 ? .go(epoch: status.epoch) : .goIn(seconds: wholeSeconds(wait))
            }
            return .note(status.mission == .ready
                ? Message(title: "Waiting for the relay to close.",
                          detail: "You can start Orion when the relay is Closed.")
                : Message(title: "Waiting for Orion to be ready.",
                          detail: "You can start it 5 s after the mission is Ready."))
        case (.holding, .go): return .note(goNote(status.mission))
        default: return .note(watchNote(status))
        }
    }

    /// The mission manager leaves EMERGENCY only after a reset, and nobody measured a car
    /// that does not report. BEVO accepts an Arm in both cases.
    private static func hint(_ status: StatusPacket) -> String? {
        if status.mission == .emergency { return "Reset Orion before you arm." }
        return isUnseen(status) ? "Look at Orion before you arm." : nil
    }

    /// The one reason why an Arm is not possible, or of no use, now. A car that reports
    /// driving or a closed relay has its own screen.
    private static func noArmNote(_ logic: PhoneLogic, _ status: StatusPacket) -> Message {
        if logic.block == .onCall {
            return Message(title: "End the call to arm.", detail: "A phone on a call cannot have control.")
        }
        let why = if logic.block == .notInFront {
            "This app is not in front."
        } else if status.mission == .finished {
            "Reset Orion and select its mission first."
        } else if status.mission == .unknown, logic.lastMission == .driving {
            "At its last report, Orion was driving. It must report again."
        } else {
            "The link must be steady for 2 s first."
        }
        return Message(title: "You cannot arm yet.", detail: why)
    }

    private static let repeats = Message(title: "Watch the car.",
                                         detail: "This phone repeats STOP until Orion answers.")

    /// This phone sent a Go and BEVO took it.
    private static func goNote(_ mission: Mission) -> Message {
        switch mission {
        case .finished: Message(title: "Press STOP.", detail: "Orion can still move until you do. "
                                + "It needs a reset before the next run.")
        case .driving, .unknown: Message(title: "Keep this app open.", detail: "If you leave it, Orion stops.")
        default: Message(title: "Orion can drive off now.",
                         detail: "If it does not, press STOP and arm it again.")
        }
    }

    /// Another phone has control, or this phone gave it up.
    private static func watchNote(_ status: StatusPacket) -> Message {
        if status.flags.contains(.active) {
            return Message(title: "Watch the car.",
                           detail: "Orion should stop soon. If it does not, press STOP.")
        }
        let start = status.state == .armed ? "Another phone can start it. " : ""
        return Message(title: "Watch the car.", detail: start + "You can press STOP at any time.")
    }

    private static func noLinkNote(_ logic: PhoneLogic, sendError: String?,
                                   _ now: Nanoseconds) -> Message {
        if let sendError {
            // The words of NoTransport.
            if sendError == "No address for Orion" {
                return Message(title: "Enter the address of Orion.",
                               detail: "Open the setup screen at the top right.")
            }
            // The words of NoKey.
            return Message(title: warning.title, detail: sendError.hasPrefix("This phone has no key")
                           ? "Start the app again." : "Check the network of this phone.", isLoud: true)
        }
        guard let status = logic.status else {
            // BEVO does not answer a phone that it does not know, for example after a new
            // installation of the app made a new key.
            return logic.mode == .stopping ? repeats
                : Message(title: "Check the address and the key.",
                          detail: "Open the setup screen at the top right.")
        }
        guard status.state != .stopped || logic.carMayMove else {
            return logic.mode == .stopping ? repeats
                : Message(title: "STOP may not get through.",
                          detail: "If the car moves, stop it another way.")
        }
        // BEVO cannot feed for this phone any more. That is not a proof that the car stops.
        let isOver = logic.feedIsOver(at: now)
        let over = "Orion should stop by itself, but this phone cannot see it."
        // A new STOP repeats until BEVO answers, so it can still arrive.
        let detail = status.state == .stopped || logic.mode == .stopping
            ? isOver ? over : "STOP may not get through."
            : "Press STOP too. " + (isOver ? over : "It may not get through.")
        return Message(title: warning.title, detail: detail, isLoud: true)
    }

    // MARK: - The result of a press

    static func banner(_ notice: Notice) -> Message? {
        switch notice {
        case .refused(let kind, let refusal):
            Message(title: kind == .arm ? "Orion did not arm." : "Orion did not start.",
                    detail: why(refusal))
        case .noAnswer(let kind):
            // Only the answer is missing. BEVO can have the Arm or the Go.
            Message(title: "Orion did not answer.",
                    detail: "Your \(kind == .arm ? "Arm" : "Go") ended after 2 s. Look at the car.")
        case .screenChanged:
            Message(title: "Nothing was sent.", detail: "The state changed. Look, then try again.")
        case .holdEnded(.notInFront):
            Message(title: "Your control ended.", detail: "The app was not in front.")
        case .holdEnded(.onCall):
            Message(title: "Your control ended.", detail: "The phone was on a call.")
        case .stopConfirmed: nil  // the note below STOP says it
        }
    }

    private static func why(_ refusal: Refusal) -> String {
        switch refusal {
        case .none: ""
        case .stale: "The link was too old. Try again."
        case .epoch: "The state changed. Look, then try again."
        case .notSteady: "The link is too new. Wait 2 s, then try again."
        case .otherPhone: "Another phone has control."
        case .notArmed: "The car is not armed."
        case .notReady: "The mission was not Ready for 5 s."
        case .stopHeld: "Another phone must release its Stop."
        case .driving: "The car still drives. Look at it."
        case .relayClosed: "The relay is still closed. Look at the car."
        case .relayOpen: "The relay is still open. Wait, then try again."
        }
    }

    /// The warning about the end of this build, from 2 days before it. After the end, iOS
    /// does not open the app.
    public static func appEnds(_ end: Date, now: Date, calendar: Calendar = .current) -> String? {
        guard end.timeIntervalSince(now) <= 2 * 86_400 else { return nil }
        if end <= now { return "Update the app" }
        if calendar.isDate(end, inSameDayAs: now) { return "App ends today" }
        var english = calendar
        english.locale = Locale(identifier: "en_US")
        return "App ends \(english.shortWeekdaySymbols[calendar.component(.weekday, from: end) - 1])"
    }

    private static func wholeSeconds(_ time: Nanoseconds) -> Int {
        Int((Double(time) / 1e9).rounded(.up))
    }

    /// Whole seconds, then minutes, both rounded up. An old state must not look newer
    /// than it is. At least 1 s, so that the line stays the same while a link comes and goes.
    static func duration(_ time: Nanoseconds) -> String {
        let seconds = max(1, wholeSeconds(time))
        // A line break inside the time would be hard to read.
        return seconds < 120 ? "\(seconds)\u{A0}s" : "\((seconds + 59) / 60)\u{A0}min"
    }
}

private extension PhoneLogic {
    var holds: Bool { mode == .holding || mode == .going }
}

#if DEBUG
extension Screen {
    /// For the previews of the views, which have no link.
    public init(look: Look, title: String, line: String, mission: String = "Unknown",
                relay: String = "Unknown", badValues: Set<String> = [], banner: Message? = nil,
                fault: Fault? = nil, action: Action, hint: String? = nil, stopNote: String = "Connected to Orion",
                holdsCar: Bool = false) {
        (self.look, self.title, self.line) = (look, title, line)
        values = [Value(name: "Mission", text: mission, isBad: badValues.contains("Mission")),
                  Value(name: "Relay", text: relay, isBad: badValues.contains("Relay"))]
        (self.banner, self.fault, self.action, self.hint) = (banner, fault, action, hint)
        stopReady = look != .noLink
        self.stopNote = stopNote
        stopNoteIsBad = [.noLink, .unconfirmed].contains(look)
        self.holdsCar = holdsCar
        (isArmed, keepsAwake) = (holdsCar, holdsCar)
    }
}

extension Screen.Message {
    public init(_ title: String, _ detail: String = "", isLoud: Bool = false) {
        (self.title, self.detail, self.isLoud) = (title, detail, isLoud)
    }
}

extension Screen.Fault {
    public init(_ words: String, _ name: String) { (self.words, self.name) = (words, name) }
}
#endif
