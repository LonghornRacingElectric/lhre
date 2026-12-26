import Foundation

// The bytes of the phone e-stop, version 1.
// autonomy/docs/plans/phone-estop-protocol.md is the definition. This file only
// turns fields into bytes and back. All integers are unsigned and big-endian.

public enum Wire {
    public static let magic = Data("LHRE".utf8)
    public static let version: UInt8 = 1
    public static let signedBytes = 48
    public static let signatureBytes = 64
    public static let phoneBytes = signedBytes + signatureBytes
    public static let statusKind: UInt8 = 128
    public static let statusBytes = 64
    public static let nameBytes = 16
    public static let noChallenge: UInt64 = 0
    public static let unknown8 = UInt8.max
    public static let unknown16 = UInt16.max
}

/// What a phone packet asks for. Code 6 is reserved for RELEASE.
public enum Kind: UInt8, CaseIterable, Sendable {
    case hello = 1, heartbeat, stop, arm, go
}

public enum CarState: UInt8, CaseIterable, Sendable {
    case stopped = 1, armed, go
}

/// Why the car last stopped. `noGo`: it started to drive, and no phone gave Go for that
/// drive. `relayOpened`: the relay opened while a phone held the car. `goUnused`: a phone
/// gave Go, and the car did not start in time. `released`: the active phone sent HELLO, so
/// it does not hold the car any more.
public enum StopReason: UInt8, CaseIterable, Sendable {
    case boot = 1, stop, linkLost, clock, noGo, relayOpened, goUnused, released
}

/// Why BEVO refused an ARM or a GO. `driving` and `relayClosed`: the car did not obey the
/// last Stop. `relayOpen`: the car cannot follow a Go.
public enum Refusal: UInt8, CaseIterable, Sendable {
    case none = 0, stale, epoch, notSteady, otherPhone, notArmed, notReady, stopHeld, driving,
         relayClosed, relayOpen
}

public enum Mission: UInt8, CaseIterable, Sendable {
    case unknown = 0, off, ready, driving, finished, emergency
}

public enum Relay: UInt8, CaseIterable, Sendable {
    case unknown = 0, open, closed
}

/// Why the receiver dropped a packet. For logs only, never on the wire.
public enum BadPacket: Error {
    case length, magic, version, kind, reserved
}

/// The name on the protocol page, for example `LINK_LOST`.
public protocol WireNamed {}

extension WireNamed {
    public var wireName: String {
        String(describing: self).replacing(/[A-Z]/) { "_" + $0.output }.uppercased()
    }
}

extension Kind: WireNamed {}
extension CarState: WireNamed {}
extension StopReason: WireNamed {}
extension Refusal: WireNamed {}
extension Mission: WireNamed {}
extension Relay: WireNamed {}
extension BadPacket: WireNamed {}

public struct PhonePacket: Equatable, Sendable {
    public var kind: Kind
    public var phoneID: UInt64
    public var session: UInt32
    public var seq: UInt32
    public var epoch: UInt32 = 0
    public var action: UInt32 = 0
    public var challenge: UInt64 = Wire.noChallenge
    public var phoneMs: UInt32 = 0
    public var holdMs: UInt32 = 0

    public init(kind: Kind, phoneID: UInt64, session: UInt32, seq: UInt32) {
        self.kind = kind
        self.phoneID = phoneID
        self.session = session
        self.seq = seq
    }

    /// Bytes 0 to 47, which the phone signs.
    public var signedBytes: Data {
        var data = Wire.magic
        data.append(Wire.version)
        data.append(kind.rawValue)
        data.append(big: UInt16(0))  // reserved
        data.append(big: phoneID)
        data.append(big: session)
        data.append(big: seq)
        data.append(big: epoch)
        data.append(big: action)
        data.append(big: challenge)
        data.append(big: phoneMs)
        data.append(big: holdMs)
        return data
    }

    /// The app never receives one. The tests use this to read what it sent.
    public init(parsing data: Data) throws(BadPacket) {
        var reader = try Reader(data, length: Wire.phoneBytes)
        guard let kind = Kind(rawValue: reader.next()) else { throw .kind }
        guard reader.next() as UInt16 == 0 else { throw .reserved }
        self.init(kind: kind, phoneID: reader.next(), session: reader.next(), seq: reader.next())
        epoch = reader.next()
        action = reader.next()
        challenge = reader.next()
        phoneMs = reader.next()
        holdMs = reader.next()
    }
}

public struct StatusPacket: Equatable, Sendable {
    public struct Flags: OptionSet, Sendable {
        public let rawValue: UInt8
        public init(rawValue: UInt8) { self.rawValue = rawValue }
        /// The receiver is the active phone.
        public static let active = Flags(rawValue: 1)
        /// BEVO accepts an ARM from the receiver now.
        public static let canArm = Flags(rawValue: 2)
        /// `stateBy` names the receiver.
        public static let stateByYou = Flags(rawValue: 4)
    }

    public var state: CarState
    public var reason: StopReason
    public var phoneID: UInt64
    public var session: UInt32
    public var seq: UInt32
    public var epoch: UInt32
    public var maxAgeMs: UInt16
    public var refusal: Refusal = .none
    public var flags: Flags = []
    public var challenge: UInt64
    public var ageMs: UInt16 = Wire.unknown16
    public var mission: Mission = .unknown
    public var fault: UInt8 = Wire.unknown8
    public var orinAgeMs: UInt16 = Wire.unknown16
    public var relay: Relay = .unknown
    public var stopCount: UInt8 = 0
    /// The phone that stopped the car, or the one that has control now.
    public var stateBy = ""

    public init(state: CarState, reason: StopReason, phoneID: UInt64, session: UInt32,
                seq: UInt32, epoch: UInt32, maxAgeMs: UInt16, challenge: UInt64) {
        self.state = state
        self.reason = reason
        self.phoneID = phoneID
        self.session = session
        self.seq = seq
        self.epoch = epoch
        self.maxAgeMs = maxAgeMs
        self.challenge = challenge
    }

    public init(parsing data: Data) throws(BadPacket) {
        var reader = try Reader(data, length: Wire.statusBytes)
        guard reader.next() == Wire.statusKind,
              let state = CarState(rawValue: reader.next()),
              let reason = StopReason(rawValue: reader.next()) else { throw .kind }
        let phoneID: UInt64 = reader.next()
        let session: UInt32 = reader.next()
        let seq: UInt32 = reader.next()
        let epoch: UInt32 = reader.next()
        let maxAgeMs: UInt16 = reader.next()
        guard let refusal = Refusal(rawValue: reader.next()) else { throw .kind }
        let flags = Flags(rawValue: reader.next())
        self.init(state: state, reason: reason, phoneID: phoneID, session: session, seq: seq,
                  epoch: epoch, maxAgeMs: maxAgeMs, challenge: reader.next())
        self.refusal = refusal
        self.flags = flags
        ageMs = reader.next()
        guard let mission = Mission(rawValue: reader.next()) else { throw .kind }
        self.mission = mission
        fault = reader.next()
        orinAgeMs = reader.next()
        guard let relay = Relay(rawValue: reader.next()) else { throw .kind }
        self.relay = relay
        stopCount = reader.next()
        // The name comes from the key list on BEVO: printable ASCII, then zeros.
        stateBy = String(decoding: reader.rest.prefix { (0x20...0x7E).contains($0) },
                         as: UTF8.self)
    }

    /// The app never sends one. The tests play BEVO with this.
    public var bytes: Data {
        var data = Wire.magic
        data.append(Wire.version)
        data.append(Wire.statusKind)
        data.append(state.rawValue)
        data.append(reason.rawValue)
        data.append(big: phoneID)
        data.append(big: session)
        data.append(big: seq)
        data.append(big: epoch)
        data.append(big: maxAgeMs)
        data.append(refusal.rawValue)
        data.append(flags.rawValue)
        data.append(big: challenge)
        data.append(big: ageMs)
        data.append(mission.rawValue)
        data.append(fault)
        data.append(big: orinAgeMs)
        data.append(relay.rawValue)
        data.append(stopCount)
        data.append(Data(stateBy.utf8.prefix(Wire.nameBytes)))
        data.append(Data(count: Wire.statusBytes - data.count))
        return data
    }
}

// MARK: - Big-endian integers

extension Data {
    fileprivate mutating func append(big value: some FixedWidthInteger) {
        Swift.withUnsafeBytes(of: value.bigEndian) { append(contentsOf: $0) }
    }
}

/// Reads a packet of a known length from the start. The length check comes first,
/// so `next()` cannot run past the end.
private struct Reader {
    var rest: Data.SubSequence

    init(_ data: Data, length: Int) throws(BadPacket) {
        guard data.count == length else { throw .length }
        guard data.prefix(4) == Wire.magic else { throw .magic }
        guard data.dropFirst(4).first == Wire.version else { throw .version }
        rest = data.dropFirst(5)
    }

    mutating func next<T: FixedWidthInteger>() -> T {
        let size = MemoryLayout<T>.size
        defer { rest = rest.dropFirst(size) }
        return rest.prefix(size).reduce(T.zero) { $0 << 8 | T($1) }
    }
}
