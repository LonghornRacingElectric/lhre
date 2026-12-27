@testable import EstopCore
import EstopTesting
import Foundation
import Testing

/// The Swift core against the reference checker, with real UDP, real time and real
/// signatures. The times that it prints come from the phone's log.
@Suite(.enabled(if: python != nil, "Set ESTOP_PYTHON to run this"), .serialized)
struct EndToEndTests {
    // GitHub's Mac can stand still for more than 0.5 s, which ends a link with a short limit.
    static let maxAgeMs = 1500
    let bench: Bench
    let link: PhoneLink

    init() throws {
        bench = try Bench(maxAgeMs: Self.maxAgeMs)
        let signer = try PhoneSigner()
        try bench.control("pair ana \(signer.publicKey.hex)")
        try bench.control("mission OFF")
        link = PhoneLink(signer: signer, session: .random(in: 0...UInt32.max),
                         transport: try UDPTransport(address: "127.0.0.1", port: bench.port))
    }

    @Test func armGoAndStop() throws {
        try wait("the first answer") { link.screen().line == "The computer on Orion restarted." }
        #expect(link.screen().title == "Stopped")
        #expect(link.screen().note == Screen.Message(
            "You cannot arm yet.", "The link must be steady for 2 s first."))
        try arm()
        Thread.sleep(forTimeInterval: 0.7)  // TEMPORARY: a pause of the Mac
        #expect(link.screen().note?.title == "Waiting for Orion to be ready.")
        pass(1)
        #expect(link.screen().title == "Armed")

        try bench.control("mission READY")
        try wait("the count") { link.screen().action == .goIn(seconds: 5) }
        try waitForGo()
        try bench.control("mission OFF")
        link.pressGo(shownEpoch: link.logic.status!.epoch)
        try wait("the refusal") { link.logic.notice == .refused(.go, .notReady) }
        // The app counts 5 s from the first READY that it sees. BEVO takes the first Go then.
        try bench.control("mission READY")
        try waitForGo()
        link.pressGo(shownEpoch: link.logic.status!.epoch)
        try wait("GO") { link.screen().title == "Go" }
        #expect(link.logic.notice == nil)
        #expect(link.screen().holdsCar)

        link.pressStop()
        try wait("the confirmed Stop") { link.screen().title == "Stopped" }
        #expect(link.screen().line == "You pressed STOP.")
        report("arm, Go, Stop")
    }

    /// The car misses the Stop. Then no phone can arm it, also when its reports end.
    @Test func aCarThatStillDrivesCannotBeArmed() throws {
        try bench.control("mission READY")
        try arm()
        try waitForGo()
        link.pressGo(shownEpoch: link.logic.status!.epoch)
        try wait("GO") { link.screen().title == "Go" }
        try bench.control("mission DRIVING")
        pass(0.5)
        #expect(link.screen().title == "Driving")

        link.pressStop()
        try wait("the confirmed Stop") { link.logic.mode == .idle }
        #expect(link.screen().title == "Stopping" && link.screen().stopNote == "Stop received")
        try wait("the warning") { link.screen().note == ScreenTests.warning }
        pass(2)
        #expect(!link.logic.canArm(at: link.now))
        #expect(link.logic.status?.flags.contains(.canArm) == false)
        try bench.control("mission UNKNOWN")
        try wait("Stop is on") { link.screen().title == "Stop is on" }
        #expect(link.screen().note == Screen.Message(
            "You cannot arm yet.", "At its last report, Orion was driving. It must report again."))
        #expect(link.logic.status?.flags.contains(.canArm) == false)
        try bench.control("mission EMERGENCY")
        try arm()
    }

    @Test func aDriveWithoutAGoStopsTheCar() throws {
        try arm()
        try bench.control("mission DRIVING")
        try wait("the latch") { link.logic.status?.reason == .noGo }
        #expect(link.logic.mode == .idle && link.screen().title == "Stopping")
        #expect(link.screen().line
                == "Orion drove without a Go from a phone. It still reports driving.")
    }

    @Test func aGoThatStartsNoDriveStopsTheCar() throws {
        try bench.control("mission READY")
        try arm()
        try waitForGo()
        link.pressGo(shownEpoch: link.logic.status!.epoch)
        try wait("GO") { link.screen().title == "Go" }
        try wait("the latch") { link.logic.status?.reason == .goUnused }
        #expect(link.logic.mode == .idle && link.screen().title == "Stopped")
        #expect(link.screen().line == "Orion did not start in time.")
        // The car was READY all the time, so the next Go needs no new 5 s.
        try arm()
        #expect(link.logic.canGo(at: link.now))
    }

    @Test func theRelayDecidesWithTheChecker() throws {
        try bench.control("relay CLOSED")
        try wait("a closed relay after a Stop") { link.screen().title == "Stopping" }
        pass(2.5)
        #expect(link.logic.status?.flags.contains(.canArm) == false)
        #expect(link.screen().note == ScreenTests.warning)
        try bench.control("relay OPEN")
        try bench.control("mission READY")
        try arm()
        try wait("an open relay") { link.screen().note?.title == "Waiting for the relay to close." }
        pass(5.5)
        #expect(link.logic.mode == .holding && !link.logic.canGo(at: link.now))
        try bench.control("relay CLOSED")
        try wait("the offer of Go", 1) { link.logic.canGo(at: link.now) }
        try bench.control("relay OPEN")
        try wait("the latch") { link.logic.status?.reason == .relayOpened }
        #expect(link.logic.mode == .idle && link.screen().title == "Stopped")
        #expect(link.screen().line == "The relay opened.")
    }

    @Test func aLostLinkStopsTheCarAndNeedsANewArm() throws {
        try arm()
        try bench.control("mute 3")
        let start = link.now
        try wait("no link") { link.screen().title == "No link" }
        let noLink = link.now - start
        try wait("the end of the feed") { link.screen().note == ScreenTests.feedIsOver }
        #expect(link.logic.mode == .holding)  // it cannot know more, so it goes on
        try wait("the link") { link.screen().title == "Stopped" }
        #expect(link.screen().line == "The link was lost. It is back now.")
        #expect(link.logic.mode == .idle)
        pass(1)
        #expect(link.screen().title == "Stopped")
        try arm()
        report("No link \(noLink / .ms(1)) ms after the link failed")
        #expect(noLink < .ms(Self.maxAgeMs + 60))
    }

    /// The link stays good, so BEVO must not wait for its age limit.
    @Test(arguments: [false, true])
    func aPhoneThatGivesUpControlStopsTheCarAtOnce(afterGo: Bool) throws {
        try arm()
        if afterGo {
            try bench.control("mission READY")
            try waitForGo()
            link.pressGo(shownEpoch: link.logic.status!.epoch)
            try wait("GO") { link.screen().title == "Go" }
        }
        let start = link.now
        link.setBlock(.notInFront)
        try wait("the latch", 1) { link.logic.status?.state == .stopped }
        let latch = link.now - start
        #expect(latch < .ms(Self.maxAgeMs / 2))
        #expect(link.logic.status?.reason == .released && link.logic.mode == .idle)
        #expect(link.screen().line == "Your phone gave up control.")
        #expect(link.screen().banner?.title == "Your control ended.")
        pass(1)
        #expect(link.logic.mode == .idle)
        // The link was steady all the time, so the next Arm does not wait for it.
        link.setBlock(nil)
        #expect(link.logic.canArm(at: link.now))
        try arm()
        report("BEVO stopped the car \(latch / .ms(1)) ms after the app gave up control")
    }

    @Test func aRestartOfTheCheckerLatchesStop() throws {
        try arm()
        try bench.control("restart")
        try wait("the restart") { link.screen().line == "The computer on Orion restarted." }
        #expect(link.logic.mode == .idle)
        try arm()
    }

    @Test func aSecondPhoneStopsTheCar() throws {
        try arm()
        try bench.control("stop")
        try wait("the other Stop") { link.screen().line == "sam pressed STOP." }
        #expect(link.logic.mode == .idle)
        // Both press now. This phone must still see the other name.
        link.pressStop()
        try wait("two Stops") { link.screen().line == "sam and 1 more phone pressed STOP." }
    }

    @Test func aCheckerOfAnotherVersionNeverAnswers() throws {
        try bench.control("version 2")
        pass(3)
        #expect(link.logic.status == nil)
        #expect(link.screen().title == "No link" && link.screen().note != nil)
        link.pressStop()
        #expect(link.screen().title == "Stop sent")
        try bench.control("version 1")
        try wait("the confirmed Stop") { link.screen().title == "Stopped" }
    }

    @Test func aPhoneThatIsNotPairedGetsNoAnswer() throws {
        let stranger = PhoneLink(signer: try PhoneSigner(), session: 1, transport:
            try UDPTransport(address: "127.0.0.1", port: bench.port))
        for _ in 0..<200 { stranger.tick(); Thread.sleep(forTimeInterval: 0.002) }
        #expect(stranger.screen().title == "No link" && stranger.logic.status == nil)
    }

    // MARK: -

    private func arm() throws {
        try wait("the offer to arm") { link.logic.canArm(at: link.now) }
        link.slideArm(shownEpoch: link.logic.status!.epoch)
        try wait("ARMED") { link.logic.mode == .holding }
    }

    private func waitForGo() throws {
        try wait("the offer of Go") { link.screen().action == .go(epoch: link.logic.status!.epoch) }
    }

    /// Run the link like the app does, until `done`.
    private func wait(_ what: String, _ seconds: Double = 8, until done: () -> Bool) throws {
        let isDone = run(seconds, until: done)
        try #require(isDone, "waited \(seconds) s for \(what): \(link.screen())")
    }

    private func pass(_ seconds: Double) {
        _ = run(seconds) { false }
    }

    private func run(_ seconds: Double, until done: () -> Bool) -> Bool {
        let end = link.now + Nanoseconds(seconds * 1e9)
        while !done() {
            if link.now > end { return false }
            link.tick()
            Thread.sleep(forTimeInterval: 0.001)
        }
        return true
    }

    private func report(_ what: String) {
        let records = link.takeRecords()
        let presses = records.filter { $0.event == .confirmed }
            .map { "\($0.kind!) \(String(format: "%.1f", $0.afterMs!)) ms" }
        let trips = records.compactMap(\.rttMs).sorted()
        print("⏱ \(what). Confirmed after: \(presses.joined(separator: ", ")). "
              + "Round trip: median \(String(format: "%.1f", trips[trips.count / 2])) ms, "
              + "max \(String(format: "%.1f", trips.last!)) ms, \(trips.count) answers")
    }
}

/// tools/bench_checker.py in its own process.
final class Bench {
    let port: UInt16
    let control: BenchControl
    private let process = Process()

    init(maxAgeMs: Int) throws {
        let pipe = Pipe()
        process.executableURL = URL(filePath: python!)
        process.arguments = [Repo.tools.appending(path: "bench_checker.py").path(), "--port", "0",
                             "--control", "0", "--max-age-ms", "\(maxAgeMs)"]
        process.standardOutput = pipe
        try process.run()
        var text = ""
        while !text.contains(/BEVO port \d+\n/) {
            text += String(decoding: pipe.fileHandleForReading.availableData, as: UTF8.self)
        }
        pipe.fileHandleForReading.readabilityHandler = { _ = $0.availableData }
        control = try BenchControl(port: UInt16(text.firstMatch(of: /control port (\d+)/)!.1)!)
        port = UInt16(text.firstMatch(of: /BEVO port (\d+)/)!.1)!
    }

    deinit {
        try? control("quit")
        process.waitUntilExit()
    }
}
