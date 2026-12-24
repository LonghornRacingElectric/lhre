import EstopTesting
import XCTest

/// The app against the reference checker of lhr_phone_estop, which runs on the Mac
/// in tools/bench_checker.py. README.md says how to start both.
final class EndToEndTests: AppTestCase {
    func testAgainstTheReferenceChecker() throws {
        let ports = (ProcessInfo.processInfo.environment["ESTOP_BENCH"] ?? "")
            .split(separator: ",").compactMap { UInt16($0) }
        guard ports.count == 2 else { throw XCTSkip("Set ESTOP_BENCH to run this") }
        let bench = try BenchControl(port: ports[1])
        try bench("unpair")
        try bench("mission UNKNOWN")

        // The checker does not know the key yet, so it does not answer.
        launch(port: ports[0])
        sleep(2)
        expectState("NO LINK")
        app.buttons["setup"].tap()
        try bench("pair ana \(app.staticTexts["public_key"].label)")
        app.buttons["done"].tap()
        expectLine("BEVO RESTARTED")

        slideArm()
        expectState("ARMED")
        try bench("mission READY")
        XCTAssert(go.waitForExistence(timeout: 5))
        go.press(forDuration: 1.4)
        expectState("GO")
        stop.tap()
        expectLine("BY ana\u{A0}(YOU)")

        slideArm()
        expectState("ARMED")
        try bench("mute 3")
        expectState("NO LINK")
        expect(app.staticTexts["alert"], "BEVO HAS STOPPED THE FEED")
        expectLine("LINK WAS LOST: ana\u{A0}(YOU)")

        slideArm()
        expectState("ARMED")
        try bench("restart")
        expectLine("BEVO RESTARTED")

        slideArm()
        expectState("ARMED")
        try bench("stop")
        expectLine("BY sam")

        try bench("version 2")
        expectState("NO LINK")
        stop.tap()
        expectState("STOP SENT, NOT CONFIRMED")
        sleep(1)
        try bench("version 1")
        expectState("STOPPED")
        expectLine("2 phones pressed Stop")
    }

    private func expectLine(_ text: String, line: UInt = #line) {
        XCTAssert(app.staticTexts[text].waitForExistence(timeout: 8), "no line \(text)", line: line)
    }
}
