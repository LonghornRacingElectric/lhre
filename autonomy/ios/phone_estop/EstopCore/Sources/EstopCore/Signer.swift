import CryptoKit
import Foundation

/// Signs like the protocol page says: ECDSA on P-256 with SHA-256, 64 bytes, r then s.
public protocol PacketSigner: Sendable {
    /// 65 bytes: 04, X, Y.
    var publicKey: Data { get }
    /// The first 8 bytes of SHA-256 of the public key.
    var phoneID: UInt64 { get }
    /// A blob that can make this signer again on the same phone.
    var stored: Data { get }
    func sign(_ data: Data) throws -> Data
}

extension PacketSigner {
    public var phoneID: UInt64 {
        SHA256.hash(data: publicKey).prefix(8).reduce(0) { $0 << 8 | UInt64($1) }
    }
}

extension UInt64 {
    /// 16 hex digits, the form that two people compare when they pair a phone.
    public var idText: String {
        let digits = String(self, radix: 16)
        return String(repeating: "0", count: 16 - digits.count) + digits
    }
}

extension Data {
    public var hex: String {
        map { ($0 < 16 ? "0" : "") + String($0, radix: 16) }.joined()
    }
}

#if os(iOS) && !targetEnvironment(simulator)

/// The key of a phone. The private half never leaves the Secure Enclave, and
/// `stored` is a blob that only this Secure Enclave can read.
public struct PhoneSigner: PacketSigner {
    public static let keyPlace = "Secure Enclave"
    private let key: SecureEnclave.P256.Signing.PrivateKey

    /// The default access control works on a locked phone after the first unlock,
    /// and never asks for a face or a finger. A prompt would delay Stop.
    public init() throws {
        key = try SecureEnclave.P256.Signing.PrivateKey()
    }

    public init(stored: Data) throws {
        key = try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: stored)
    }

    public var publicKey: Data { key.publicKey.x963Representation }
    public var stored: Data { key.dataRepresentation }

    public func sign(_ data: Data) throws -> Data {
        try key.signature(for: data).rawRepresentation
    }
}

#else

/// A software key, for the simulator and for tests. The condition above removes
/// it from every build for a phone, so no phone can use one by mistake.
public struct PhoneSigner: PacketSigner {
    public static let keyPlace = "SOFTWARE KEY, simulator only"
    private let key: P256.Signing.PrivateKey

    public init() throws {
        key = P256.Signing.PrivateKey()
    }

    public init(stored: Data) throws {
        key = try P256.Signing.PrivateKey(rawRepresentation: stored)
    }

    public var publicKey: Data { key.publicKey.x963Representation }
    public var stored: Data { key.rawRepresentation }

    public func sign(_ data: Data) throws -> Data {
        try key.signature(for: data).rawRepresentation
    }
}

#endif
