import EstopCore
import Foundation
import Testing

/// Seeded random events against rules that must always hold. `Monitor` works out
/// each rule itself and shares no code with `PhoneLogic`.
struct RandomStreamTests {
    @Test func randomStreams() throws {
        var count: [String: Int] = [:]
        for seed in 0..<500 {
            var world = World(seed: UInt64(seed))
            for step in 0..<3000 {
                world.step()
                try #require(world.monitor.broken == nil,
                             "seed \(seed), step \(step): \(world.monitor.broken!)")
            }
            count.merge(world.monitor.count, uniquingKeysWith: +)
        }
        // The streams must reach everything, or they prove nothing.
        for what in ["HELLO", "HEARTBEAT", "STOP", "ARM", "GO", "stop confirmed", "arm confirmed",
                     "go confirmed", "refused", "no answer", "old status", "status not for it",
                     "arm on an old screen", "go on an old screen", "block while holding",
                     "block while stopping", "stop while holding", "hold ended by BEVO",
                     "the car may move", "a Stop fails", "go too early", "READY starts again",
                     "the link comes back", "the screen waits", "a Stop ends the wait"] {
            #expect(count[what, default: 0] >= 100, "\(what): \(count[what, default: 0])")
        }
    }
}

/// SplitMix64, so that each run is the same.
struct Seeded: RandomNumberGenerator {
    var state: UInt64
    mutating func next() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var z = state
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }
}

/// Signs nothing. The random tests do not read signatures, and this is fast.
struct NoSigner: PacketSigner {
    var publicKey = Data(repeating: 4, count: 65)
    let stored = Data()
    func sign(_ data: Data) -> Data { Data(count: 64) }
}

private struct World {
    var random: Seeded
    var phone: PhoneLogic
    var monitor = Monitor()
    var now: Nanoseconds = 0
    var epoch: UInt32 = 50
    /// No status arrives before this time.
    var silentUntil: Nanoseconds = 0

    init(seed: UInt64) {
        random = Seeded(state: seed)
        // The real 5 s are too long for a stream with many lost links.
        monitor.readyTime = .ms([100, 400, 1500].randomElement(using: &random)!)
        phone = PhoneLogic(signer: NoSigner(), session: 9, now: 0, readyTime: monitor.readyTime)
    }

    mutating func step() {
        // Move the time, but never past a packet that is due.
        let wait = Nanoseconds.random(in: 0...(chance(0.1) ? .ms(60) : .ms(12)), using: &random)
        now = min(now + wait, phone.due)
        if now == phone.due {
            let data = try! phone.nextPacket(at: now)
            monitor.sent(try! PhonePacket(parsing: data), at: now, due: phone.due)
        }
        // The link often fails when somebody just pressed Arm or Go.
        if chance(monitor.waits ? 0.2 : 0.001) {
            silentUntil = now + .random(in: 0...(.ms(4000)), using: &random)
        }
        switch Double.random(in: 0..<1, using: &random) {
        case ..<0.55: if now >= silentUntil { deliver() }
        case ..<0.58: pressArm()
        case ..<0.62: pressGo()
        case ..<0.624:
            phone.pressStop(at: now)
            monitor.pressed(.stop, shown: 0, at: now)
        case ..<0.627:
            phone.setBlock(chance(0.5) ? .onCall : .notInFront, at: now)
            monitor.blocked()
        case ..<0.70: phone.setBlock(nil, at: now)
        default: break
        }
        monitor.check(phone, at: now)
    }

    /// A status that BEVO could send, or that an attacker or a queue could make of one.
    private mutating func deliver() {
        guard let last = monitor.lastSeq else { return }
        let back = chance(0.8) ? 0 : UInt32.random(in: 0...30, using: &random)
        var seq = last - min(last, back)
        if chance(0.02) { seq = last + 1 + UInt32.random(in: 0...3, using: &random) }
        if chance(0.05) { epoch += 1 }
        let isHeld = chance(0.9) == monitor.wantsTheCar
        var status = StatusPacket(
            state: isHeld ? (monitor.wantsGo ? .go : .armed) : .stopped,
            reason: StopReason.allCases.randomElement(using: &random)!,
            phoneID: NoSigner().phoneID, session: 9, seq: seq, epoch: epoch, maxAgeMs: 300,
            challenge: random.next())
        if chance(0.05) { status.state = CarState.allCases.randomElement(using: &random)! }
        if isHeld != chance(0.02) { status.flags.insert(.active) }
        if chance(0.7) { status.flags.insert(.canArm) }
        if chance(0.12) { status.refusal = Refusal.allCases.randomElement(using: &random)! }
        status.mission = chance(0.97) ? .ready : Mission.allCases.randomElement(using: &random)!
        status.relay = chance(0.9) ? (isHeld ? .closed : .open) : Relay.allCases.randomElement(using: &random)!
        // Sometimes a car does not obey for a long time.
        if (epoch / 4) % 5 == 0, !isHeld { status.mission = .driving }
        if chance(0.02) { status.session = 8 }
        if chance(0.02) { status.phoneID ^= 1 }
        monitor.arrived(status, at: now)
        phone.receive(status.bytes, at: now)
    }

    private mutating func pressArm() {
        let shown = shownEpoch()
        if phone.slideArm(shownEpoch: shown, at: now) {
            monitor.pressed(.arm, shown: shown, at: now)
        } else if phone.notice == .screenChanged {
            monitor.count["arm on an old screen", default: 0] += 1
        }
    }

    private mutating func pressGo() {
        let shown = shownEpoch()
        if phone.pressGo(shownEpoch: shown, at: now) {
            monitor.pressed(.go, shown: shown, at: now)
        } else if phone.notice == .screenChanged {
            monitor.count["go on an old screen", default: 0] += 1
        } else if phone.goWait(at: now) != nil {
            monitor.count["go too early", default: 0] += 1
        }
    }

    private mutating func shownEpoch() -> UInt32 {
        (phone.status?.epoch ?? 0) &- (chance(0.2) ? 1 : 0)
    }

    private mutating func chance(_ share: Double) -> Bool {
        Double.random(in: 0..<1, using: &random) < share
    }
}

/// What must be true, worked out from the events alone.
private struct Monitor {
    var broken: String?
    var count: [String: Int] = [:]
    var readyTime: Nanoseconds = 0
    var lastSeq: UInt32?
    var wantsTheCar: Bool { holds || press?.kind == .arm }
    var waits: Bool { press != nil }
    var wantsGo: Bool { press?.kind == .go || wentGo }

    private var sentAt: [UInt32: Nanoseconds] = [:]
    private var newest: StatusPacket?
    private var arrival: Nanoseconds = 0
    private var stopSeen: Nanoseconds?
    /// The arrival of each READY in a row, with no lost link between them.
    private var ready: [Nanoseconds] = []
    /// When the last break ended, if the screen must still wait for it.
    private var backAt: Nanoseconds?
    /// An answer was on the screen since the start or the last answer to a Stop.
    private var shown = false
    /// The press that waits for an answer.
    private var press: (kind: Kind, epoch: UInt32, seq: UInt32, at: Nanoseconds, packets: Int)?
    private var action: UInt32 = 0
    /// Whether a person armed the car on this phone and nothing ended that yet.
    private var holds = false
    private var wentGo = false

    mutating func pressed(_ kind: Kind, shown: UInt32, at now: Nanoseconds) {
        if kind == .stop {
            if holds { count["stop while holding", default: 0] += 1 }
            holds = false
        } else {
            rule(newest?.epoch == shown, "\(kind) with an epoch that the screen did not show")
            rule(isLive(at: now), "\(kind) on an old screen")
            rule(press == nil && holds == (kind == .go), "\(kind) in the wrong mode")
            rule(kind == .arm || newest?.mission == .ready, "go for a car that is not ready")
            rule(kind == .arm || ready.first.map { now - $0 >= readyTime } ?? false,
                 "go for a car that is not ready for long enough")
            rule(kind == .arm || newest?.relay != .open, "go with an open relay")
            rule(kind == .go || !carMayMove, "arm for a car that may move")
        }
        action += 1
        wentGo = false
        press = (kind, shown, (lastSeq ?? .max) &+ 1, now, 0)
    }

    mutating func blocked() {
        if press?.kind == .stop {
            count["block while stopping", default: 0] += 1
            return
        }
        if holds { count["block while holding", default: 0] += 1 }
        press = nil
        holds = false
    }

    mutating func arrived(_ status: StatusPacket, at now: Nanoseconds) {
        guard status.session == 9, status.phoneID == NoSigner().phoneID,
              sentAt[status.seq] != nil else {
            count["status not for it", default: 0] += 1
            return
        }
        if let newest, newest.seq >= status.seq {
            count["old status", default: 0] += 1
            return
        }
        if shown, !isLive(at: now) {
            count["the link comes back", default: 0] += 1
            backAt = now
        }
        if status.mission != .ready || !isLive(at: now) {
            if !ready.isEmpty { count["READY starts again", default: 0] += 1 }
            ready = []
        }
        if status.mission == .ready { ready.append(now) }
        newest = status
        arrival = now
        if status.state != .stopped { stopSeen = nil } else if stopSeen == nil { stopSeen = now }
        let active = status.flags.contains(.active)
        if let press, status.seq >= press.seq {
            switch press.kind {
            case .stop where status.state == .stopped:
                count["stop confirmed", default: 0] += 1
                if backAt.map({ now - $0 < .ms(1000) }) ?? false {
                    count["a Stop ends the wait", default: 0] += 1
                }
                self.press = nil
                backAt = nil
                shown = false
            case .arm where status.refusal != .none, .go where status.refusal != .none:
                count["refused", default: 0] += 1
                self.press = nil
            case .arm where active && status.state == .armed:
                count["arm confirmed", default: 0] += 1
                holds = true
                self.press = nil
            case .go where active && status.state == .go:
                count["go confirmed", default: 0] += 1
                wentGo = true
                self.press = nil
            default: break
            }
        }
        if holds, !active {
            count["hold ended by BEVO", default: 0] += 1
            holds = false
            press = nil
        }
        if isLive(at: now) { shown = true }
    }

    mutating func sent(_ packet: PhonePacket, at now: Nanoseconds, due: Nanoseconds) {
        if let press, press.kind != .stop, now - press.at > .ms(2000) {
            count["no answer", default: 0] += 1
            self.press = nil
        }
        count[packet.kind.wireName, default: 0] += 1
        rule(packet.seq == (lastSeq ?? .max) &+ 1, "a hole in seq")
        lastSeq = packet.seq
        sentAt[packet.seq] = now

        // One rule for each kind: STOP until it is confirmed, HEARTBEAT only for a
        // phone that a person armed, and nothing else by itself.
        let expected = press?.kind ?? (holds ? .heartbeat : .hello)
        rule(packet.kind == expected, "sent \(packet.kind), expected \(expected)")
        rule(packet.action == action, "wrong action")
        rule(packet.epoch == (press.map { $0.kind == .stop ? 0 : $0.epoch } ?? 0), "wrong epoch")
        rule(packet.challenge == newest?.challenge ?? 0, "not the newest challenge")

        press?.packets += 1
        let inBurst = press.map { $0.kind == .stop && $0.packets < 10 } ?? false
        rule(due - now == .ms(inBurst ? 20 : 50), "wrong time for the next packet")
    }

    mutating func check(_ phone: PhoneLogic, at now: Nanoseconds) {
        rule(phone.status == newest, "an old status replaced a newer one")
        rule(phone.isLive(at: now) == isLive(at: now), "the screen shows an old status as current")
        let waits = press?.kind != .stop && backAt.map { now - $0 < .ms(1000) } ?? false
        rule(phone.showsLink(at: now) == (isLive(at: now) && !waits),
             "the screen must wait for 1 s after a break: \(waits)")
        if waits, isLive(at: now) { count["the screen waits", default: 0] += 1 }
        rule(phone.due - now <= .ms(50), "silent for more than 50 ms")
        rule(phone.carMayMove == carMayMove, "a wrong STOPPED")
        var fails = isLive(at: now) && carMayMove && now - stopSeen! >= .ms(1000)
        if let press, press.kind == .stop { fails = now - press.at >= .ms(1000) }
        rule(phone.stopFails(at: now) == fails, "the warning is \(!fails)")
        if carMayMove { count["the car may move", default: 0] += 1 }
        if fails, press == nil { count["a Stop fails", default: 0] += 1 }
        if phone.feedIsOver(at: now) {
            rule(newest!.flags.contains(.active) && now - arrival > .ms(300),
                 "the feed can still run")
        }
    }

    private var carMayMove: Bool {
        newest.map { $0.state == .stopped && ($0.mission == .driving || $0.relay == .closed) } ?? false
    }

    private func isLive(at now: Nanoseconds) -> Bool {
        newest.map { now - sentAt[$0.seq]! <= .ms(300) } ?? false
    }

    private mutating func rule(_ holds: Bool, _ text: String) {
        if !holds, broken == nil { broken = text }
    }
}
