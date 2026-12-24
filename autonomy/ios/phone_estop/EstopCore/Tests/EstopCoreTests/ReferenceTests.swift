@testable import EstopCore
import Foundation
import Testing

/// Python with `cryptography`, to run the reference of lhr_phone_estop. Without
/// this variable, the tests in this file do not run, and `swift test` says so.
let python = ProcessInfo.processInfo.environment["ESTOP_PYTHON"]

/// The app's logic and phone.py, call by call.
@Suite(.enabled(if: python != nil, "Set ESTOP_PYTHON to run this"))
struct ReferenceTests {
    struct Call: Decodable {
        let t: Nanoseconds
        let `do`: String
        let data: String?
        let session: UInt32?
        let ok: Bool?
        let mode: String?
        let live: Bool?
        let due: Nanoseconds?
    }

    @Test func thePhoneSendsWhatTheReferenceSends() throws {
        let output = try runPython("reference_trace.py", "20")
        let traces = output.split(separator: UInt8(ascii: "\n"))
        var count: [String: Int] = [:]
        for (number, line) in traces.enumerated() {
            let calls = try JSONDecoder().decode([Call].self, from: line)
            var phone = PhoneLogic(signer: ReferenceID(phoneID: UInt64(calls[0].data!, radix: 16)!),
                                   session: calls[0].session!, now: calls[0].t)
            for (index, call) in calls.enumerated().dropFirst() {
                let at = "trace \(number), call \(index): \(call)"
                let shown = phone.status?.epoch ?? 0
                switch call.do {
                case "stop": phone.pressStop(at: call.t)
                case "arm":
                    let ok = phone.slideArm(shownEpoch: shown, at: call.t)
                    try #require(ok == call.ok, "\(at)")
                case "go":
                    let ok = phone.pressGo(shownEpoch: shown, at: call.t)
                    try #require(ok == call.ok, "\(at)")
                case "packet":
                    let packet = try phone.nextPacket(at: call.t)
                    try #require(packet.prefix(48).hex == call.data, "\(at)")
                default: phone.receive(Data(hex: call.data!), at: call.t)
                }
                try #require("\(phone.mode)".uppercased() == call.mode, "\(at)")
                try #require(phone.isLive(at: call.t) == call.live, "\(at)")
                try #require(phone.due == call.due, "\(at)")
                count[call.mode!, default: 0] += 1
            }
        }
        for mode in ["IDLE", "ARMING", "HOLDING", "GOING", "STOPPING"] {
            #expect(count[mode, default: 0] > 100, "\(count)")
        }
        print("compared \(count.values.reduce(0, +)) calls of \(traces.count) phones: \(count)")
    }

    private func runPython(_ script: String, _ arguments: String...) throws -> Data {
        let process = Process(), pipe = Pipe()
        process.executableURL = URL(filePath: python!)
        process.arguments = [Repo.tools.appending(path: script).path()] + arguments
        process.standardOutput = pipe
        try process.run()
        let output = try pipe.fileHandleForReading.readToEnd() ?? Data()
        process.waitUntilExit()
        try #require(process.terminationStatus == 0)
        return output
    }
}

/// A phone that is only a number. The reference signs with its own key.
private struct ReferenceID: PacketSigner {
    let phoneID: UInt64
    let publicKey = Data(), stored = Data()
    func sign(_ data: Data) -> Data { Data(count: 64) }
}
