import Foundation

/// Everything that the main screen says, as plain values. The views only draw it,
/// so the tests can check the rules of the protocol page without a phone.
public struct Screen: Equatable, Sendable {
    /// The shape and the color of the state panel.
    public enum Look: Sendable {
        case stopped, armed, go, noLink
        /// BEVO did not confirm a Stop.
        case unconfirmed
        /// BEVO confirmed it, but the car does not show it yet.
        case stopping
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
        /// Nothing on the screen is more important.
        public var isLoud = false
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
            || logic.carMayMove || (status.map { $0.state != .stopped } ?? false)

        if logic.mode == .stopping {
            look = .unconfirmed
            stopNote = sentSincePress ? "NOT CONFIRMED" : "NOT SENT"
            title = sentSincePress ? "STOP SENT, NOT CONFIRMED" : "STOP NOT SENT"
        } else if let status, isLive {
            look = switch status.state {
            case .stopped: logic.carMayMove ? .stopping : .stopped
            case .armed: .armed
            case .go: .go
            }
            title = Self.title(status, carMayMove: logic.carMayMove)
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
            // BEVO does not answer a phone that it does not know, for example after a new
            // installation of the app made a new key.
            lines.append("BEVO has not answered. Check the address and the\u{A0}pairing.")
        }
        // The page's words. They do not say that the car stopped: nobody here knows.
        if !isLive, logic.feedIsOver(at: now) { alert = "BEVO HAS STOPPED THE FEED" }
        if isLive, case .stopConfirmed = logic.notice {
            alert = "STOP CONFIRMED"
        } else {
            message = logic.notice.flatMap(Self.message)
        }
        // BEVO cannot confirm a Stop that did not leave the phone, so do not wait for it.
        if logic.stopFails(at: now) || (logic.mode == .stopping && !sentSincePress) {
            message = Message(title: "THE CAR MAY STILL MOVE",
                              detail: "Use another way to stop the car.", isLoud: true)
        }
        action = Self.action(logic, isLive: isLive, now)
    }

    // MARK: - The parts

    /// A person reads STOPPED as "the car stands still", but it is the state of BEVO.
    private static func title(_ status: StatusPacket, carMayMove: Bool) -> String {
        if carMayMove { return "STOPPING" }
        return isUnseen(status) ? "STOP IS ON" : status.state.wireName
    }

    /// BEVO stops the car, but nobody measured it.
    private static func isUnseen(_ status: StatusPacket) -> Bool {
        status.state == .stopped && status.mission == .unknown && status.relay == .unknown
    }

    private static func lines(_ status: StatusPacket, holds: Bool) -> [String] {
        guard status.state == .stopped else {
            if holds { return ["THIS PHONE HAS CONTROL"] }
            // For example after a restart of the app. BEVO stops the car soon.
            if status.flags.contains(.active) { return ["THIS PHONE GAVE UP CONTROL"] }
            return ["\(status.stateBy) HAS CONTROL"]
        }
        let name = status.stateBy + (status.flags.contains(.stateByYou) ? "\u{A0}(YOU)" : "")
        var lines: [String]
        switch status.reason {
        case .boot: lines = ["BEVO RESTARTED"]
        case .clock: lines = ["CLOCK ERROR ON BEVO"]
        case .linkLost: lines = ["LINK WAS LOST: \(name)"]
        case .noGo: lines = ["THE CAR DROVE WITHOUT\u{A0}A\u{A0}GO"]
        case .stop: lines = ["BY \(name)"]
        }
        // After a CLOCK, BEVO can still name a phone that pressed Stop before it.
        if status.reason != .stop, status.stopCount > 0 { lines.append("STOP ALSO BY \(name)") }
        if status.stopCount > 1 { lines.append("\(status.stopCount) phones pressed Stop") }
        if isUnseen(status) { lines.append("The car does not report. Look at it.") }
        return lines
    }

    private static func values(_ status: StatusPacket, link: LinkNumbers?) -> [Value] {
        let runs = status.state != .stopped
        return [
            Value(name: "MISSION", text: status.mission.wireName,
                  isBad: status.mission == .emergency || (!runs && status.mission == .driving)),
            Value(name: "FAULT", text: faultName(status.fault),
                  isBad: status.fault != 0 && status.fault != Wire.unknown8),
            Value(name: "RELAY", text: status.relay.wireName,
                  isBad: status.relay == (runs ? .open : .closed)),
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
            if logic.block == .onCall { return .wait("END THE CALL TO ARM") }
            return .wait(logic.carMayMove ? "ARM WAITS FOR THE CAR" : "ARM WAITS FOR BEVO")
        case (.holding, .armed):
            if logic.canGo(at: now) { return .go(epoch: status.epoch) }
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
        case .driving: "The car still drives. Look at it."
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
