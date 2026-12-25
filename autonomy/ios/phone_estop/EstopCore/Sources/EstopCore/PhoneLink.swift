import Foundation

/// The path to BEVO. It must never block.
public protocol Transport: AnyObject {
    func send(_ data: Data) throws
    /// One waiting datagram from BEVO, or nil.
    func receive() -> Data?
}

public struct SendError: Error, Equatable {
    public let text: String
    public init(_ text: String) { self.text = text }
}

/// Used before the operator enters the address of BEVO. Each send fails.
public final class NoTransport: Transport {
    public init() {}
    public func send(_ data: Data) throws { throw SendError("No address for Orion") }
    public func receive() -> Data? { nil }
}

/// Runs the logic on a transport and a clock.
///
/// The app calls `tick` on the main thread, the thread that also handles Stop. So
/// a frozen screen sends no heartbeat.
public final class PhoneLink {
    /// At most this many datagrams in one tick, so a flood cannot hold the thread.
    static let maxDatagrams = 64

    public private(set) var logic: PhoneLogic
    /// Why the newest packet did not leave the phone.
    public private(set) var sendError: String?
    /// Whether a packet left the phone since the last press.
    public private(set) var sentSincePress = false
    /// The worst link numbers of the last second, for the screen. A person cannot
    /// read a number that changes 20 times a second.
    public private(set) var worst: LinkNumbers?
    /// How late the packets left, for the debug screen.
    public private(set) var lateness: [Nanoseconds] = []

    private let transport: any Transport
    private let clock: () -> Nanoseconds
    private var measured = LinkNumbers()
    private var measuredSince: Nanoseconds = 0

    public init(signer: any PacketSigner, session: UInt32, transport: any Transport,
                clock: @escaping () -> Nanoseconds = PhoneLink.clock) {
        self.transport = transport
        self.clock = clock
        logic = PhoneLogic(signer: signer, session: session, now: clock())
    }

    /// `CLOCK_MONOTONIC_RAW` counts while the phone sleeps. `CLOCK_UPTIME_RAW` does not.
    public static func clock() -> Nanoseconds {
        Nanoseconds(clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW))
    }

    public var now: Nanoseconds { clock() }
    public var due: Nanoseconds { logic.due }

    /// Take what arrived, then send if it is time.
    public func tick() {
        for _ in 0..<Self.maxDatagrams {
            guard let data = transport.receive() else { break }
            measure()
            logic.receive(data, at: clock())
            measure()
        }
        if clock() >= logic.due { send() }
    }

    public func pressStop() {
        press { $0.pressStop(at: $1); return true }
    }

    public func slideArm(shownEpoch: UInt32) {
        press { $0.slideArm(shownEpoch: shownEpoch, at: $1) }
    }

    public func pressGo(shownEpoch: UInt32) {
        press { $0.pressGo(shownEpoch: shownEpoch, at: $1) }
    }

    public func setBlock(_ block: Block?) {
        logic.setBlock(block, at: clock())
    }

    /// Return the log records since the last call.
    public func takeRecords() -> [LogRecord] {
        defer { logic.records.removeAll() }
        return logic.records
    }

    public func screen() -> Screen {
        Screen(logic, sendError: sendError, sentSincePress: sentSincePress, link: worst, at: clock())
    }

    /// The first packet of a press leaves now, not at the next tick.
    private func press(_ action: (inout PhoneLogic, Nanoseconds) -> Bool) {
        guard action(&logic, clock()) else { return }
        sentSincePress = false
        send()
    }

    private func send() {
        let now = clock()
        lateness.append(now - logic.due)
        if lateness.count > 200 { lateness.removeFirst() }
        do {
            try transport.send(try logic.nextPacket(at: now))
            sendError = nil
            sentSincePress = true
        } catch {
            let text = (error as? SendError)?.text ?? "Cannot sign: \(error)"
            if text != sendError {
                logic.records.append(LogRecord(.sendFailed, at: now, text: text))
            }
            sendError = text
        }
    }

    /// The age is greatest just before an answer. The round trip changes with it.
    private func measure() {
        let now = clock()
        guard let age = logic.statusAge(at: now), let roundTrip = logic.roundTrip else { return }
        measured.age = max(measured.age, age)
        measured.roundTrip = max(measured.roundTrip, roundTrip)
        if worst == nil || now - measuredSince > .ms(1000) {
            worst = measured
            measured = LinkNumbers()
            measuredSince = now
        }
    }
}

public struct LinkNumbers: Equatable, Sendable {
    public var age: Nanoseconds = 0
    public var roundTrip: Nanoseconds = 0
}
