import CryptoKit
import EstopCore
import Foundation
import Testing

/// Every part of lhr_phone_estop/vectors/v1.json, byte for byte.
struct VectorTests {
    let vectors: Vectors

    init() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let url = Repo.reference.appending(path: "vectors/v1.json")
        vectors = try decoder.decode(Vectors.self, from: Data(contentsOf: url))
    }

    @Test func keys() throws {
        #expect(vectors.keys.count == 2)
        for key in vectors.keys {
            let signer = try PhoneSigner(stored: Data(hex: key.private))
            #expect(signer.publicKey.hex == key.public)
            #expect(signer.phoneID.idText == key.phoneId)
        }
    }

    /// CryptoKit's raw form is r then s, and it accepts a high s.
    @Test func signatureChecks() throws {
        let key = try publicKey(0)
        #expect(vectors.signatureChecks.count == 5)
        for check in vectors.signatureChecks {
            #expect(isCorrect(Data(hex: check.signature), Data("sample".utf8), key) == check.correct,
                    "\(check.name)")
        }
    }

    @Test func phonePackets() throws {
        let signer = try PhoneSigner(stored: Data(hex: vectors.keys[0].private))
        let key = try publicKey(0)
        #expect(Set(vectors.phonePackets.map(\.kind)) == Set(Kind.allCases.map(\.wireName)))
        for vector in vectors.phonePackets {
            var packet = PhonePacket(kind: Kind(wire: vector.kind), phoneID: signer.phoneID,
                                     session: vector.session, seq: vector.seq)
            packet.epoch = vector.epoch
            packet.action = vector.action
            packet.challenge = UInt64(vector.challenge, radix: 16)!
            packet.phoneMs = vector.phoneMs
            packet.holdMs = vector.holdMs
            let bytes = Data(hex: vector.bytes)
            #expect(packet.signedBytes == bytes.prefix(48), "\(vector.name)")
            #expect(try PhonePacket(parsing: bytes) == packet)
            #expect(isCorrect(bytes.suffix(64), packet.signedBytes, key))
            let ours = try signer.sign(packet.signedBytes)
            #expect(ours.count == 64 && isCorrect(ours, packet.signedBytes, key))
        }
    }

    @Test func droppedPackets() {
        var layoutFaults = 0
        for vector in vectors.droppedPackets {
            do {
                _ = try PhonePacket(parsing: Data(hex: vector.bytes))
                // Only BEVO has the keys to find these two.
                #expect(["UNKNOWN_PHONE", "SIGNATURE"].contains(vector.reason), "\(vector.name)")
            } catch {
                #expect(error.wireName == vector.reason, "\(vector.name)")
                layoutFaults += 1
            }
        }
        #expect(layoutFaults == 9)
    }

    @Test func statusPackets() throws {
        #expect(vectors.statusPackets.count == 10)
        for vector in vectors.statusPackets {
            let bytes = Data(hex: vector.bytes)
            let status = try StatusPacket(parsing: bytes)
            #expect(status.bytes == bytes, "\(vector.name)")
            #expect(status.state.wireName == vector.state)
            #expect(status.reason.wireName == vector.reason)
            #expect(status.phoneID.idText == vector.phoneId)
            #expect(status.session == vector.session)
            #expect(status.seq == vector.seq)
            #expect(status.epoch == vector.epoch)
            #expect(status.maxAgeMs == vector.maxAgeMs)
            #expect(status.refusal.wireName == vector.refusal)
            #expect(status.flags.rawValue == vector.flags)
            #expect(status.challenge.idText == vector.challenge)
            #expect(status.ageMs == vector.ageMs)
            #expect(status.mission.wireName == vector.mission)
            #expect(status.fault == vector.fault)
            #expect(status.orinAgeMs == vector.orinAgeMs)
            #expect(status.relay.wireName == vector.relay)
            #expect(status.stopCount == vector.stopCount)
            #expect(status.stateBy == vector.stateBy)
        }
    }

    /// Both ends of a whole conversation keep their bytes through this code.
    @Test func transcript() throws {
        var packets = 0, replies = 0
        for step in vectors.transcript.steps {
            if let bytes = step.packet.map(Data.init(hex:)),
               let packet = try? PhonePacket(parsing: bytes) {
                #expect(packet.signedBytes == bytes.prefix(48), "\(step.note)")
                packets += 1
            }
            if let bytes = step.reply.map(Data.init(hex:)) {
                let status = try StatusPacket(parsing: bytes)
                #expect(status.bytes == bytes, "\(step.note)")
                #expect(status.state.wireName == step.state)
                #expect(status.reason.wireName == step.reason)
                #expect(status.refusal.wireName == step.refusal)
                #expect(status.epoch == step.epoch)
                replies += 1
            }
        }
        #expect(vectors.transcript.steps.count == 76 && packets > 10 && replies > 10)
    }

    private func publicKey(_ index: Int) throws -> P256.Signing.PublicKey {
        try P256.Signing.PublicKey(x963Representation: Data(hex: vectors.keys[index].public))
    }

    private func isCorrect(_ signature: Data, _ data: Data, _ key: P256.Signing.PublicKey) -> Bool {
        guard let signature = try? P256.Signing.ECDSASignature(rawRepresentation: signature)
        else { return false }
        return key.isValidSignature(signature, for: data)
    }
}

struct Vectors: Decodable {
    struct Key: Decodable { let `private`, `public`, phoneId: String }
    struct SignatureCheck: Decodable { let name, signature: String, correct: Bool }
    struct Phone: Decodable {
        let name, kind, challenge, bytes: String
        let session, epoch, action, phoneMs, holdMs, seq: UInt32
    }
    struct Dropped: Decodable { let name, bytes, reason: String }
    struct Status: Decodable {
        let name, state, reason, phoneId, refusal, challenge, mission, relay, stateBy, bytes: String
        let session, seq, epoch: UInt32
        let maxAgeMs, ageMs, orinAgeMs: UInt16
        let flags, fault, stopCount: UInt8
    }
    struct Transcript: Decodable {
        struct Step: Decodable {
            let note, state, reason: String
            let packet, reply, refusal: String?
            let epoch: UInt32
        }
        let steps: [Step]
    }
    let keys: [Key]
    let signatureChecks: [SignatureCheck]
    let phonePackets: [Phone]
    let droppedPackets: [Dropped]
    let statusPackets: [Status]
    let transcript: Transcript
}
