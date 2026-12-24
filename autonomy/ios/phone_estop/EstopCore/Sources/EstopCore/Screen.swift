import Foundation

/// Everything that the main screen says, as plain values. The views only draw it,
/// so the tests can check the rules of the protocol page without a phone.
public struct Screen: Equatable, Sendable {
    /// The shape and the color of the state panel.
    public enum Look: Sendable {
        case stopped, armed, go, noLink, unconfirmed
    }

    /// What the operator can do now, apart from Stop. The epoch is the one on this
    /// screen, and an Arm or a Go must carry it.
    public enum Action: Equatable, Sendable {
        case arm(epoch: UInt32)
        case go(epoch: UInt32)
        case wait(String)
        case none
    }

    public struct Value: Equatable, Identifiable, Sendable {
        public let name: String
        public let text: String
        public var isBad = false
        public var id: String { name }
    }

    public struct Message: Equatable, Sendable {
        public let title: String
        public var detail = ""
    }

    public var look: Look
    public var title: String
    public var lines: [String] = []
    /// The one sentence that must not be missed, for example that the feed is over.
    public var alert: String?
    /// The car and the link. Empty without a link, so that nobody reads an old
    /// `FAULT NONE` as a fact.
    public var values: [Value] = []
    /// The lines are from an old status. Show them grey.
    public var isOld = false
    public var message: Message?
    public var action = Action.none
    /// Whether BEVO answers this phone now. Until it does, a Stop may not arrive.
    public var stopReady: Bool
    public var stopNote: String
    /// This phone sends the proof that lets the car move.
    public var holdsCar: Bool
    /// A phone, this one or another one, armed the car.
    public var isArmed: Bool
    /// The car may move, or this phone still tries to stop it.
    public var keepsAwake: Bool

    init(_ logic: PhoneLogic, sendError: String?, sentSincePress: Bool,
         link: LinkNumbers?, at now: Nanoseconds) {
        let isLive = logic.isLive(at: now)
        let status = logic.status
        stopReady = isLive
        // Not "READY", which is a state of the mission.
        stopNote = isLive ? "LINK OK" : "NO LINK"
        holdsCar = logic.mode == .holding || logic.mode == .going
        isArmed = holdsCar || (isLive && status?.state != .stopped)
        keepsAwake = holdsCar || logic.mode == .stopping
            || (status.map { $0.state != .stopped } ?? false)

        if logic.mode == .stopping {
            look = .unconfirmed
            stopNote = sentSincePress ? "NOT CONFIRMED" : "NOT SENT"
            title = sentSincePress ? "STOP SENT, NOT CONFIRMED" : "STOP NOT SENT"
        } else if let status, isLive {
            look = switch status.state {
            case .stopped: .stopped
            case .armed: .armed
            case .go: .go
            }
            title = status.state.wireName
        } else {
            look = .noLink
            title = "NO LINK"
        }

        if let sendError { lines.append(sendError + ".") }
        if let status {
            if isLive { values = Self.values(status, link: link) }
            if !isLive {
                isOld = true
                let age = "\(Self.duration(logic.statusAge(at: now) ?? 0)) OLD"
                // A line break inside the time would be hard to read.
                    .replacing(" ", with: "\u{A0}")
                lines.append("LAST STATE: \(status.state.wireName), \(age)")
            } else if logic.mode == .stopping {
                lines.append("BEVO SHOWS \(status.state.wireName)")
            } else {
                lines += Self.lines(status, holds: holdsCar)
            }
        } else if sendError == nil {
            lines.append("BEVO has not answered.")
        }
        // The page's words. They do not say that the car stopped: nobody here knows.
        if !isLive, logic.feedIsOver(at: now) { alert = "BEVO HAS STOPPED THE FEED" }
        if isLive, case .stopConfirmed = logic.notice {
            alert = "STOP CONFIRMED"
        } else {
            message = logic.notice.flatMap(Self.message)
        }
        if logic.mode == .stopping, now - logic.pressTime >= PhoneLogic.stopPatience {
            message = Message(title: "NO ANSWER TO STOP",
                              detail: "Use another way to stop the car.")
        }
        action = Self.action(logic, isLive: isLive, now)
    }

    // MARK: - The parts

    private static func lines(_ status: StatusPacket, holds: Bool) -> [String] {
        guard status.state == .stopped else {
            if holds { return ["THIS PHONE HAS CONTROL"] }
            // For example after a restart of the app. BEVO stops the car soon.
            if status.flags.contains(.active) { return ["THIS PHONE GAVE UP CONTROL"] }
            return ["ANOTHER PHONE HAS CONTROL"]
        }
        let name = status.stoppedBy + (status.flags.contains(.stoppedByYou) ? "\u{A0}(YOU)" : "")
        var lines: [String]
        switch status.reason {
        case .boot: lines = ["BEVO RESTARTED"]
        case .clock: lines = ["CLOCK ERROR ON BEVO"]
        case .linkLost: lines = ["LINK WAS LOST: \(name)"]
        case .stop: lines = ["BY \(name)"]
        }
        // After a CLOCK, BEVO can still name a phone that pressed Stop before it.
        if status.reason != .stop, status.stopCount > 0 { lines.append("STOP ALSO BY \(name)") }
        if status.stopCount > 1 { lines.append("\(status.stopCount) phones pressed Stop") }
        return lines
    }

    private static func values(_ status: StatusPacket, link: LinkNumbers?) -> [Value] {
        let runs = status.state != .stopped
        return [
            Value(name: "MISSION", text: status.mission.wireName,
                  // STOPPED is the state of BEVO. The car can still move.
                  isBad: status.mission == .emergency || (!runs && status.mission == .driving)),
            Value(name: "FAULT", text: faultName(status.fault),
                  isBad: status.fault != 0 && status.fault != Wire.unknown8),
            Value(name: "RELAY", text: status.relay.wireName,
                  isBad: runs && status.relay == .open),
            Value(name: "LINK AGE", text: milliseconds(link?.age)),
            Value(name: "ROUND TRIP", text: milliseconds(link?.roundTrip)),
        ]
    }

    private static func action(_ logic: PhoneLogic, isLive: Bool, _ now: Nanoseconds) -> Action {
        guard let status = logic.status, isLive else { return .none }
        switch (logic.mode, status.state) {
        case (.arming, _): return .wait("ARM SENT")
        case (.going, _): return .wait("GO SENT")
        case (.idle, .stopped):
            if logic.canArm(at: now) { return .arm(epoch: status.epoch) }
            return .wait(logic.block == .onCall ? "END THE CALL TO ARM" : "ARM WAITS FOR BEVO")
        case (.holding, .armed):
            // BEVO refuses a Go in every other mission state, so do not offer one.
            if status.mission == .ready { return .go(epoch: status.epoch) }
            return .wait("GO WAITS FOR MISSION READY")
        default: return .none
        }
    }

    static func message(_ notice: Notice) -> Message? {
        switch notice {
        case .refused(let kind, let refusal):
            Message(title: "\(kind.wireName) REFUSED: \(refusal.wireName)", detail: why(refusal))
        case .noAnswer(let kind):
            Message(title: "\(kind.wireName): NO ANSWER", detail: "BEVO did not answer in 2 s.")
        case .screenChanged:
            Message(title: "NOT SENT", detail: "The state changed. Look, then try again.")
        case .holdEnded(.notInFront):
            Message(title: "CONTROL ENDED", detail: "The app was not in front.")
        case .holdEnded(.onCall):
            Message(title: "CONTROL ENDED", detail: "The phone was on a call.")
        case .stopConfirmed: nil  // the alert says it
        }
    }

    private static func why(_ refusal: Refusal) -> String {
        switch refusal {
        case .none: ""
        case .stale: "The link was too old. Try again."
        case .epoch: "The state changed. Look, then try again."
        case .notSteady: "The link is too new. Wait 2 s."
        case .otherPhone: "Another phone has control."
        case .notArmed: "The car is not armed."
        case .notReady: "The car is not READY."
        case .stopHeld: "Another phone must release its Stop."
        }
    }

    /// The names of `Fault` in lhr_safety. A test compares the two lists.
    static let faultNames = [
        "NONE", "ODOM_STALE", "EKF_DIVERGED", "LIDAR_STALE", "GEOFENCE", "STEER_TRACKING",
        "CMD_STALE", "CMD_INVALID", "IMU_STALE", "WHEEL_STALE", "MISSION_STALE",
        "PERCEPTION_STALE",
    ]

    static func faultName(_ code: UInt8) -> String {
        if code == Wire.unknown8 { return "UNKNOWN" }
        return Int(code) < faultNames.count ? faultNames[Int(code)] : "CODE \(code)"
    }

    private static func milliseconds(_ time: Nanoseconds?) -> String {
        time.map { "\($0 / .ms(1)) ms" } ?? "UNKNOWN"
    }

    /// Below 10 s with two digits, then whole seconds, then minutes.
    static func duration(_ time: Nanoseconds) -> String {
        let seconds = Double(time) / 1e9
        if seconds < 10 { return String(format: "%.2f s", seconds) }
        if seconds < 120 { return "\(Int(seconds)) s" }
        return "\(Int(seconds / 60)) min"
    }
}
