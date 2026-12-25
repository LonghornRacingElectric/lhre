import AppIntentsTesting
import EstopCore
import XCTest

/// The Stop intent, which the Action Button runs. The simulator has no Action
/// Button, so these tests start the intent like iOS does, without the button.
/// They have their own target because AppIntentsTesting needs iOS 27.
final class IntentTests: AppTestCase {
    override nonisolated func setUpWithError() throws {
        try super.setUpWithError()
        // An intent that starts the app has only the saved address.
        MainActor.assumeIsolated { enterAddress() }
    }

    func testWithTheAppInFront() async throws {
        armAndGo()
        let isConfirmed = try await runStop("in front")
        XCTAssert(isConfirmed)
        expectState("Stopped")
        XCTAssertEqual(kinds.suffix(2), [.stop, .hello])
    }

    func testWithTheAppInTheBackground() async throws {
        XCUIDevice.shared.press(.home)
        sleep(5)
        let isConfirmed = try await runStop("in the background")
        XCTAssert(isConfirmed)
        XCTAssertNotEqual(app.state, .runningForeground, "the intent opened the app")
        expectOnlyStop()
    }

    func testWithTheAppNotRunning() async throws {
        app.terminate()
        let isConfirmed = try await runStop("not running")
        XCTAssert(isConfirmed)
        XCTAssertNotEqual(app.state, .runningForeground, "the intent opened the app")
        expectOnlyStop()
    }

    /// The intent tells the operator, and the app goes on with the Stop.
    func testWithNoAnswerFromBevo() async throws {
        app.terminate()
        bevo.setAnswers(false)
        let isConfirmed = try await runStop("no answer")
        XCTAssertFalse(isConfirmed)
        bevo.setAnswers(true)
        let state = bevo.change { $0.stopCar(.linkLost); return $0.epoch }
        let end = Date.now + 10
        while bevo.change({ $0.epoch }) == state, Date.now < end { sleep(0.05) }
        XCTAssertGreaterThan(bevo.change { $0.epoch }, state, "no STOP after the intent")
    }

    /// The intent sends a STOP. After BEVO confirms it, the app can ask for the state
    /// until iOS suspends it.
    private func expectOnlyStop(line: UInt = #line) {
        let sent = kinds.drop { $0 != .stop }
        XCTAssert(sent == [.stop] || sent == [.stop, .hello], "\(kinds)", line: line)
    }

    private func runStop(_ name: String) async throws -> Bool {
        let bundle = Bundle(for: Self.self).bundleIdentifier!.replacing(".intenttests", with: "")
        let intent = IntentDefinitions(bundleIdentifier: bundle).intents["StopIntent"].makeIntent()
        let start = PhoneLink.clock()
        let result = try await intent.run()
        let end = PhoneLink.clock()
        let first = bevo.change { bevo in
            zip(bevo.received, bevo.receivedAt).first { $0.0.kind == .stop && $0.1 > start }?.1
        }
        print("⏱ Stop intent, app \(name): the first STOP after "
              + "\(first.map { "\(($0 - start) / .ms(1)) ms" } ?? "-"),"
              + " the result after \((end - start) / .ms(1)) ms")
        return try result.value
    }
}
