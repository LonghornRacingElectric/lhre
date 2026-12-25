import EstopCore
import Foundation

/// A stand-in for BEVO that a test can put in any state. For tests only.
///
/// It is not the reference checker: it checks no signature, no challenge and no
/// age. The end-to-end tests use the real one, in lhr_phone_estop.
public final class FakeBevo {
    public var state = CarState.stopped
    public var reason = StopReason.boot
    public var epoch: UInt32 = 1000
    public var maxAgeMs: UInt16 = 300
    /// Whether the link is steady. A car that drives and a closed relay also block the ARM.
    public var canArm = true
    /// Whether the phone under test is the active phone.
    public var active = false
    public var stateBy = ""
    public var stateByYou = false
    public var stopCount: UInt8 = 0
    public var mission = Mission.unknown {
        didSet { readySince = mission == .ready ? readySince ?? clock() : nil }
    }
    public var fault = Wire.unknown8
    public var relay = Relay.unknown
    public var orinAgeMs = Wire.unknown16
    /// Refuse the next ARM and GO packets with this.
    public var refuseWith = Refusal.none
    public private(set) var received: [PhonePacket] = []
    /// When each of them arrived, on the clock of `PhoneLink`.
    public private(set) var receivedAt: [Nanoseconds] = []

    private var challenge: UInt64 = 0
    /// The session of the ARM, and the newest press that holds the car.
    private var held: (session: UInt32, action: UInt32)?
    /// The relay closed after the ARM, or there is a GO.
    private var mustStayClosed = false
    /// The time of a GO that did not start a drive yet.
    private var goSince: Nanoseconds?
    private var readySince: Nanoseconds?
    /// The limits of the page, `go_ms` and `ready_ms`.
    private static let goTime = Nanoseconds.ms(5000), readyTime = Nanoseconds.ms(5000)
    private let clock: () -> Nanoseconds
    /// The last Stop press that it did, for each session. A new start of the app counts
    /// its presses from 1 again, so one list for all of them would lose a Stop.
    private var stops: [UInt32: UInt32] = [:]

    public init(clock: @escaping () -> Nanoseconds = PhoneLink.clock) { self.clock = clock }

    /// Another phone, a lost link or a restart stops the car.
    public func stopCar(_ reason: StopReason, by name: String = "") {
        state = .stopped
        self.reason = reason
        active = false
        held = nil
        mustStayClosed = false
        goSince = nil
        stateBy = name
        stateByYou = false
        stopCount = reason == .stop ? 1 : 0
        epoch &+= 1
    }

    /// Another phone has control.
    public func hold(_ state: CarState, by name: String) {
        self.state = state
        active = false
        held = nil
        mustStayClosed = false
        goSince = nil
        stateBy = name
        stateByYou = false
        stopCount = 0
        epoch &+= 1
    }

    /// Take one phone packet and return the status, or nil for a bad packet.
    public func answer(_ data: Data) -> StatusPacket? {
        guard let packet = try? PhonePacket(parsing: data) else { return nil }
        received.append(packet)
        let now = clock()
        receivedAt.append(now)
        if let goSince, now - goSince > Self.goTime { stopCar(.goUnused) }
        if mission == .driving { goSince = nil }
        if state == .armed, mission == .driving { stopCar(.noGo) }
        if state != .stopped, relay == .closed { mustStayClosed = true }
        if mustStayClosed, relay == .open { stopCar(.relayOpened) }
        let refusal = act(on: packet, at: now)
        challenge &+= 1
        var status = StatusPacket(
            state: state, reason: reason, phoneID: packet.phoneID, session: packet.session,
            seq: packet.seq, epoch: epoch, maxAgeMs: maxAgeMs, challenge: challenge)
        status.refusal = refusal
        if active { status.flags.insert(.active) }
        if state == .stopped, canArm, mission != .driving, relay != .closed {
            status.flags.insert(.canArm)
        }
        if stateByYou { status.flags.insert(.stateByYou) }
        status.stateBy = stateBy
        status.stopCount = stopCount
        status.mission = mission
        status.fault = fault
        status.relay = relay
        status.orinAgeMs = orinAgeMs
        return status
    }

    private func act(on packet: PhonePacket, at now: Nanoseconds) -> Refusal {
        if active, let held, held.session == packet.session {
            if packet.kind != .hello {
                self.held!.action = max(held.action, packet.action)
            } else if packet.action >= held.action {
                stopCar(.released, by: "ana")
                stateByYou = true
            }
        }
        switch packet.kind {
        case .stop where stops[packet.session].map { packet.action > $0 } ?? true:
            stops[packet.session] = packet.action
            stopCar(.stop, by: "ana")
            stateByYou = true
        case .arm where state == .stopped:
            if refuseWith != .none { return refuseWith }
            if packet.epoch != epoch { return .epoch }
            if mission == .driving { return .driving }
            if relay == .closed { return .relayClosed }
            state = .armed
            active = true
            held = (packet.session, packet.action)
            stateBy = "ana"
            stateByYou = true
            stopCount = 0
            epoch &+= 1
        case .go where state == .stopped:
            return .notArmed
        case .go where state == .armed:
            if refuseWith != .none { return refuseWith }
            if packet.epoch != epoch { return .epoch }
            guard let readySince, now - readySince >= Self.readyTime else { return .notReady }
            if relay == .open { return .relayOpen }
            state = .go
            mustStayClosed = true
            goSince = now
            epoch &+= 1
        default: break
        }
        return .none
    }
}

/// `FakeBevo` behind a real UDP socket on localhost.
public final class FakeBevoServer: @unchecked Sendable {
    public let port: UInt16
    private let bevo = FakeBevo()
    private let descriptor: Int32
    private let queue = DispatchQueue(label: "fake-bevo")
    private let source: any DispatchSourceRead
    private var answers = true

    public init() throws {
        let descriptor = socket(AF_INET, SOCK_DGRAM, 0)
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        address.sin_addr.s_addr = in_addr_t(INADDR_LOOPBACK).bigEndian
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let result = withUnsafeMutablePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(descriptor, $0, length) + getsockname(descriptor, $0, &length)
            }
        }
        guard result == 0 else { throw SendError(String(cString: strerror(errno))) }
        _ = fcntl(descriptor, F_SETFL, O_NONBLOCK)
        self.descriptor = descriptor
        port = UInt16(bigEndian: address.sin_port)
        source = DispatchSource.makeReadSource(fileDescriptor: descriptor, queue: queue)
        source.setEventHandler { [weak self] in self?.pump() }
        source.setCancelHandler { close(descriptor) }
        source.activate()
    }

    deinit { source.cancel() }

    /// Change or read the stand-in on its own queue.
    @discardableResult
    public func change<T>(_ change: (FakeBevo) -> T) -> T {
        queue.sync { change(bevo) }
    }

    /// Lose every packet, in both directions.
    public func setAnswers(_ answers: Bool) {
        queue.sync { self.answers = answers }
    }

    private func pump() {
        var buffer = [UInt8](repeating: 0, count: 2048)
        var from = sockaddr_in()
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        withUnsafeMutablePointer(to: &from) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { from in
                while case let count = recvfrom(descriptor, &buffer, buffer.count, 0, from, &length),
                      count >= 0 {
                    guard answers, let reply = bevo.answer(Data(buffer.prefix(count)))?.bytes
                    else { continue }
                    _ = reply.withUnsafeBytes {
                        sendto(descriptor, $0.baseAddress, $0.count, 0, from, length)
                    }
                }
            }
        }
    }
}
