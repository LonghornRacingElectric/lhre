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
        let readyMs, defaultReadyMs: Int?
        let ok: Bool?
        let mode: String?
        let live: Bool?
        let due: Nanoseconds?
        let message: String?
        /// The screen at the call, 400 ms later and 1 s later.
        let screens: [Shown]?
    }

    struct Shown: Decodable, Equatable {
        let after: Nanoseconds
        let headline: String
        let warns, feedIsOver, stopReady: Bool
        let age: Nanoseconds?
        let goWait: Nanoseconds?

        init(_ phone: PhoneLogic, at now: Nanoseconds, after: Nanoseconds) {
            let screen = Screen(phone, sendError: nil, sentSincePress: true, link: nil,
                                at: now + after)
            self.after = after
            headline = Self.headline(screen, phone.status)
            warns = screen.note == ScreenTests.warning
            feedIsOver = phone.feedIsOver(at: now + after)
            stopReady = screen.stopReady
            age = phone.statusAge(at: now + after)
            goWait = phone.goWait(at: now + after)
        }

        /// The headline of phone.py for the same screen. The app has its own words, and
        /// more of them in ARMED and GO. So the look and the title must fit the state.
        private static func headline(_ screen: Screen, _ status: StatusPacket?) -> String {
            switch (screen.look, screen.title, status?.state) {
            case (.unconfirmed, "Stop sent", _): "STOP SENT, NOT CONFIRMED"
            case (.noLink, "No link", _): "NO LINK"
            case (.stopping, "Stopping", .stopped): "STOPPING"
            case (.stopped, "Stop is on", .stopped): "STOP IS ON"
            case (.stopped, "Stopped", .stopped): "STOPPED"
            case (.armed, "Armed", .armed), (.emergency, "Emergency", .armed): "ARMED"
            case (.go, "Go", .go), (.go, "Driving", .go), (.finished, "Finished", .go),
                 (.emergency, "Emergency", .go): "GO"
            case (let look, let title, let state): "\(look), \(title), \(state as Any)"
            }
        }
    }

    @Test func thePhoneSendsWhatTheReferenceSends() throws {
        let output = try runPython("reference_trace.py", "20")
        let traces = output.split(separator: UInt8(ascii: "\n"))
        var count: [String: Int] = [:], calls = 0
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        for (number, line) in traces.enumerated() {
            let trace = try decoder.decode([Call].self, from: line)
            var phone = PhoneLogic(signer: ReferenceID(phoneID: UInt64(trace[0].data!, radix: 16)!),
                                   session: trace[0].session!, now: trace[0].t,
                                   readyTime: .ms(trace[0].readyMs!),
                                   backTime: 0)  // phone.py has no screen that flickers
            #expect(PhoneLogic.readyTime == .ms(trace[0].defaultReadyMs!))
            for (index, call) in trace.enumerated().dropFirst() {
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
                case "give_up":
                    phone.setBlock(.notInFront, at: call.t)
                    phone.setBlock(nil, at: call.t)
                case "packet":
                    let packet = try phone.nextPacket(at: call.t)
                    try #require(packet.prefix(48).hex == call.data, "\(at)")
                default: phone.receive(Data(hex: call.data!), at: call.t)
                }
                try #require("\(phone.mode)".uppercased() == call.mode, "\(at)")
                try #require(phone.isLive(at: call.t) == call.live, "\(at)")
                try #require(phone.due == call.due, "\(at)")
                try #require(phone.notice.map(text) ?? "" == call.message, "\(at)")
                for shown in call.screens! {
                    try #require(Shown(phone, at: call.t, after: shown.after) == shown, "\(at)")
                    count[shown.headline, default: 0] += 1
                    if shown.warns { count["warning", default: 0] += 1 }
                    if let wait = shown.goWait { count[wait == 0 ? "Go now" : "Go later", default: 0] += 1 }
                }
                count[call.mode!, default: 0] += 1
                if case .holdEnded = phone.notice { count["hold ended", default: 0] += 1 }
                calls += 1
            }
        }
        for what in ["IDLE", "ARMING", "HOLDING", "GOING", "STOPPING", "ARMED", "GO", "NO LINK",
                     "STOP SENT, NOT CONFIRMED", "STOPPED", "STOP IS ON", "warning", "Go now",
                     "Go later", "hold ended"] {
            #expect(count[what, default: 0] > 100, "\(what): \(count)")
        }
        print("compared \(calls) calls of \(traces.count) phones: \(count)")
    }

    /// The words of phone.py for the same result.
    private func text(_ notice: Notice) -> String {
        switch notice {
        case .refused(let kind, let refusal): "\(kind.wireName) refused: \(refusal.wireName)"
        case .noAnswer(let kind): "\(kind.wireName) refused: no answer"
        case .stopConfirmed: "STOP CONFIRMED"
        case .holdEnded: "control ended"
        case .screenChanged: "\(notice)"  // phone.py has no gestures
        }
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
