import Foundation

/// A time on the phone's own clock, in nanoseconds. The clock must also count
/// while the phone sleeps. If it did not, an old status would look new after a sleep.
public typealias Nanoseconds = Int64

extension Nanoseconds {
    public static func ms(_ value: some BinaryInteger) -> Nanoseconds { Int64(value) * 1_000_000 }
    var inMs: Double { Double(self) / 1e6 }
}

public enum Mode: Sendable {
    case idle, arming, holding, going, stopping

    /// The kind of each packet in this mode.
    public var kind: Kind {
        switch self {
        case .idle: .hello
        case .arming: .arm
        case .holding: .heartbeat
        case .going: .go
        case .stopping: .stop
        }
    }
}

/// Why this phone must not hold the car now, for a reason that BEVO cannot see.
public enum Block: String, Sendable {
    /// The app is not in front of the operator, so nobody can press Stop.
    case notInFront = "NOT_IN_FRONT"
    case onCall = "ON_CALL"
}

/// What the screen tells the operator about the last press or the last hold.
public enum Notice: Equatable, Sendable {
    case refused(Kind, Refusal)
    case noAnswer(Kind)
    /// The state changed between the look and the press, so nothing was sent.
    case screenChanged
    case holdEnded(Block)
    case stopConfirmed(afterMs: Double)
}

/// What the phone sends and when, without a screen, a socket or a clock.
///
/// This is the app's half of the protocol page, and it follows `PhoneApp` in
/// lhr_phone_estop/phone.py. The caller gives the time and sends each packet.
public struct PhoneLogic {
    public static let period = Nanoseconds.ms(50)
    public static let burstPackets = 10
    public static let burstPeriod = Nanoseconds.ms(20)
    /// An ARM or a GO without an answer ends after this.
    public static let pressLimit = Nanoseconds.ms(2000)
    /// How long the car must be READY before the screen offers Go (DD.3.2). A status does
    /// not carry the time of BEVO. If BEVO uses a longer `ready_ms`, change this also.
    public static let readyTime = Nanoseconds.ms(5000)
    /// How long the link must be live again before the screen shows it. On a bad link, the
    /// screen would change several times in each second, and nobody could read it.
    public static let backTime = Nanoseconds.ms(1000)
    /// The time that a Stop has to show its effect, before the screen warns.
    static let stopPatience = Nanoseconds.ms(1000)
    /// Send times that the phone remembers, about 50 s.
    static let sentKept: UInt32 = 1000

    public private(set) var mode = Mode.idle
    /// The newest status, and it stays until a newer one arrives.
    public private(set) var status: StatusPacket?
    public private(set) var notice: Notice?
    public private(set) var block: Block?
    /// When to call `nextPacket`.
    public private(set) var due: Nanoseconds
    public private(set) var roundTrip: Nanoseconds?
    /// The caller takes these and empties the list.
    public var records: [LogRecord] = []

    public let session: UInt32
    private let signer: any PacketSigner
    private let phoneID: UInt64
    private let start: Nanoseconds
    private let readyTime: Nanoseconds
    private let backTime: Nanoseconds
    private var seq: UInt32 = 0
    private var action: UInt32 = 0
    private var pressEpoch: UInt32 = 0
    private(set) var pressTime: Nanoseconds
    /// The first packet of the last press. An older status does not answer the press.
    private var pressSeq: UInt32 = 0
    private var burst = 0
    private var sent: [UInt32: Nanoseconds] = [:]
    /// When the newest status arrived, and when the packet that it answers left.
    private var statusArrival: Nanoseconds?
    private var statusAsked: Nanoseconds?
    /// When the link was live again after a break. Only the screen reads this.
    private var backSince: Nanoseconds?
    /// The link was live before, so a new status after a break is a link that comes back.
    private var hadLink = false
    /// The last mission that the car reported. BEVO refuses an ARM for a car that drove
    /// and then became silent. Only the screen reads this, to say why.
    private(set) var lastMission = Mission.unknown
    /// When this phone first saw the present STOPPED.
    private var stoppedSince: Nanoseconds?
    /// When this phone first saw the present READY.
    private var readySince: Nanoseconds?
    private var noticeEpoch: UInt32?

    /// `session` must be random and new at each start of the app. Only a test changes
    /// `readyTime` and `backTime`.
    public init(signer: any PacketSigner, session: UInt32, now: Nanoseconds,
                readyTime: Nanoseconds = Self.readyTime, backTime: Nanoseconds = Self.backTime) {
        self.signer = signer
        self.session = session
        phoneID = signer.phoneID
        start = now
        self.readyTime = readyTime
        self.backTime = backTime
        due = now
        pressTime = now
    }

    // MARK: - The operator

    /// Stop always works: in every mode, with no status, and while blocked.
    public mutating func pressStop(at now: Nanoseconds) {
        press(.stopping, epoch: 0, at: now)
        burst = Self.burstPackets
    }

    /// Start an ARM. `shownEpoch` is the epoch of the screen that the operator
    /// looked at when the slide began. Return whether the ARM started.
    @discardableResult
    public mutating func slideArm(shownEpoch: UInt32, at now: Nanoseconds) -> Bool {
        guard canArm(at: now) else { return false }
        return pressIfCurrent(.arming, shownEpoch, at: now)
    }

    /// Start a GO, with the same rules as `slideArm`.
    @discardableResult
    public mutating func pressGo(shownEpoch: UInt32, at now: Nanoseconds) -> Bool {
        guard canGo(at: now) else { return false }
        return pressIfCurrent(.going, shownEpoch, at: now)
    }

    public func canArm(at now: Nanoseconds) -> Bool {
        mode == .idle && block == nil && isLive(at: now) && status!.flags.contains(.canArm)
            && !carMayMove
    }

    public func canGo(at now: Nanoseconds) -> Bool { goWait(at: now) == 0 }

    /// The time until the screen offers Go, or nil if more than time is missing.
    ///
    /// BEVO refuses a Go in every other mission state and with an open relay. The car does
    /// not report its relay yet, so "unknown" is no reason. The phone sees READY after BEVO.
    /// So only a break that no status showed can make a Go of the app too early.
    public func goWait(at now: Nanoseconds) -> Nanoseconds? {
        guard mode == .holding, isLive(at: now), status!.state == .armed, status!.relay != .open,
              let readySince else { return nil }
        return max(0, readySince + readyTime - now)
    }

    /// Block or unblock this phone. A block ends the hold at once, and the end of
    /// the block does not bring it back. A Stop goes on.
    ///
    /// The next packet is a HELLO with the number of the last press. BEVO stops the car
    /// when it gets it.
    public mutating func setBlock(_ block: Block?, at now: Nanoseconds) {
        self.block = block
        guard let block, [.arming, .holding, .going].contains(mode) else { return }
        logPress(.holdEnded, at: now, text: block.rawValue)
        mode = .idle
        show(.holdEnded(block))
    }

    private mutating func pressIfCurrent(_ mode: Mode, _ shownEpoch: UInt32,
                                         at now: Nanoseconds) -> Bool {
        guard shownEpoch == status?.epoch else {
            show(.screenChanged)
            return false
        }
        press(mode, epoch: shownEpoch, at: now)
        return true
    }

    private mutating func press(_ mode: Mode, epoch: UInt32, at now: Nanoseconds) {
        self.mode = mode
        notice = nil
        action &+= 1
        pressEpoch = epoch
        pressTime = now
        pressSeq = seq
        burst = 0
        due = now  // do not wait for the next period
        logPress(.press, at: now)
    }

    // MARK: - The link

    /// Return the packet to send at `due`, and move `due`.
    public mutating func nextPacket(at now: Nanoseconds) throws -> Data {
        if mode == .arming || mode == .going, now - pressTime > Self.pressLimit {
            endPress(.noAnswer(mode.kind))
        }
        var packet = PhonePacket(kind: mode.kind, phoneID: phoneID, session: session, seq: seq)
        packet.epoch = mode == .arming || mode == .going ? pressEpoch : 0
        packet.action = action
        packet.challenge = status?.challenge ?? Wire.noChallenge
        packet.phoneMs = UInt32(truncatingIfNeeded: (now - start) / .ms(1))
        packet.holdMs = UInt32(truncatingIfNeeded: (now - (statusArrival ?? now)) / .ms(1))

        sent[seq] = now
        sent[seq &- Self.sentKept] = nil
        seq &+= 1
        burst = max(0, burst - 1)
        // Count from the planned time, or a late timer would lower the rate.
        let step = burst > 0 ? Self.burstPeriod : Self.period
        due = due + step > now ? due + step : now + step

        let data = packet.signedBytes
        return data + (try signer.sign(data))
    }

    /// Take one datagram from BEVO.
    public mutating func receive(_ data: Data, at now: Nanoseconds) {
        guard let new = try? StatusPacket(parsing: data),
              new.phoneID == phoneID, new.session == session,
              let asked = sent[new.seq],
              status.map({ new.seq > $0.seq }) ?? true else { return }
        roundTrip = now - asked
        log(new, at: now, asked: asked)
        stoppedSince = new.state == .stopped ? stoppedSince ?? now : nil
        if new.mission != .unknown { lastMission = new.mission }
        if new.mission != .ready {
            readySince = nil
        } else if readySince == nil || !isLive(at: now) {
            // Also after a lost link: the car can enter READY again in that time.
            readySince = now
        }
        // Only a new status ends a break, so this is the one place that can see it.
        if hadLink, !isLive(at: now) { backSince = now }
        status = new
        statusArrival = now
        statusAsked = asked
        follow(new, at: now)
        if isLive(at: now) { hadLink = true }
        if let noticeEpoch, noticeEpoch != new.epoch { notice = nil }
    }

    /// Move between the modes from what BEVO answered.
    private mutating func follow(_ status: StatusPacket, at now: Nanoseconds) {
        let answersPress = status.seq >= pressSeq
        let holds = status.flags.contains(.active)
        switch mode {
        case .stopping where answersPress && status.state == .stopped:
            confirm(.idle, at: now)
            (hadLink, backSince) = (false, nil)  // the operator waits for this answer
            show(.stopConfirmed(afterMs: (now - pressTime).inMs), only: status.epoch)
        case .arming where answersPress, .going where answersPress:
            if status.refusal != .none {
                endPress(.refused(mode.kind, status.refusal), only: status.epoch)
            } else if holds, status.state == (mode == .arming ? .armed : .go) {
                confirm(.holding, at: now)
            }
        default: break
        }
        if mode == .holding || mode == .going, !holds {
            mode = .idle  // somebody stopped the car, or the link was lost
        }
    }

    private mutating func confirm(_ next: Mode, at now: Nanoseconds) {
        logPress(.confirmed, at: now, afterMs: (now - pressTime).inMs)
        mode = next
        burst = 0
    }

    private mutating func endPress(_ why: Notice, only epoch: UInt32? = nil) {
        mode = mode == .arming ? .idle : .holding
        show(why, only: epoch)
    }

    /// Show a notice until the next press. With an epoch, a newer state also ends it.
    private mutating func show(_ notice: Notice, only epoch: UInt32? = nil) {
        self.notice = notice
        noticeEpoch = epoch
    }

    // MARK: - What the phone can know

    /// The greatest possible age of the newest status. BEVO made it after this
    /// phone sent the packet that it answers.
    public func statusAge(at now: Nanoseconds) -> Nanoseconds? {
        statusAsked.map { now - $0 }
    }

    /// Whether the status is new enough to be current.
    public func isLive(at now: Nanoseconds) -> Bool {
        guard let status, let statusAsked else { return false }
        return now - statusAsked <= .ms(status.maxAgeMs)
    }

    /// Whether the screen shows the status as current.
    ///
    /// The end of the link shows at once. After that, the link must be live for `backTime`
    /// without a break. The first link does not wait, and a Stop and its answer also not.
    /// This is a rule of the screen only. What the phone sends does not depend on it.
    public func showsLink(at now: Nanoseconds) -> Bool {
        guard isLive(at: now) else { return false }
        guard mode != .stopping, let backSince else { return true }
        return now - backSince >= backTime
    }

    /// Whether BEVO cannot feed for this phone any more, without a word from BEVO.
    ///
    /// The newest challenge came with the newest status, so no proof of this phone
    /// is newer. That says nothing if another phone holds the car.
    public func feedIsOver(at now: Nanoseconds) -> Bool {
        guard let status, let statusArrival, status.flags.contains(.active) else { return false }
        return now - statusArrival > .ms(status.maxAgeMs)
    }

    /// Whether the car contradicts a STOPPED, which is only the state of BEVO.
    public var carMayMove: Bool {
        guard let status, status.state == .stopped else { return false }
        return status.mission == .driving || status.relay == .closed
    }

    /// Whether a Stop shows no effect after 1 s, so that the operator needs another
    /// way to stop the car. A second Stop does not give the car a new second.
    public func stopFails(at now: Nanoseconds) -> Bool {
        if mode == .stopping { return now - pressTime >= Self.stopPatience }
        guard isLive(at: now), carMayMove, let stoppedSince else { return false }
        return now - stoppedSince >= Self.stopPatience
    }

    // MARK: - The log

    private mutating func logPress(_ event: LogRecord.Event, at now: Nanoseconds,
                                   afterMs: Double? = nil, text: String? = nil) {
        var record = LogRecord(event, at: now, text: text)
        record.session = session
        record.kind = mode.kind.wireName
        record.action = action
        record.afterMs = afterMs
        records.append(record)
    }

    private mutating func log(_ status: StatusPacket, at now: Nanoseconds, asked: Nanoseconds) {
        var record = LogRecord(.status, at: now)
        record.session = session
        record.seq = status.seq
        record.rttMs = (now - asked).inMs
        record.gapMs = statusArrival.map { (now - $0).inMs }
        record.state = status.state.wireName
        record.reason = status.reason.wireName
        record.epoch = status.epoch
        record.refusal = status.refusal.wireName
        record.ageMs = status.ageMs
        records.append(record)
    }
}
