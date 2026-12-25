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
        try bench("mission OFF")
        try bench("relay UNKNOWN")

        // The checker does not know the key yet, so it does not answer.
        launch(port: ports[0])
        sleep(2)
        expectState("No link")
        app.buttons["setup"].tap()
        try bench("pair ana \(app.staticTexts["public_key"].label)")
        app.buttons["done"].tap()
        expect(line, "The computer on Orion restarted.", within: 8)

        slideArm()
        expectState("Armed")
        try bench("mission READY")
        waitForGo()
        go.press(forDuration: 1.4)
        expectState("Go")
        try bench("mission DRIVING")
        expectState("Driving")
        stop.tap()
        expectState("Stopping")
        expect(line, "Orion still reports driving.")
        expect(note, "Stop the car another way.")
        sleep(2)
        XCTAssertFalse(arm.exists, "BEVO accepts an Arm while the car drives")
        try bench("mission EMERGENCY")
        expectState("Stopped")
        expect(line, "You pressed STOP.")

        // BEVO accepts an Arm in an emergency, but the headline must not hide it.
        slideArm()
        expectState("Emergency")
        expect(note, "Press STOP.")
        try bench("mission OFF")
        expectState("Armed")
        try bench("mute 3")
        expectState("No link")
        expect(detail, "Press STOP too. Orion should stop by itself, but this phone cannot see it.")
        expect(line, "The link was lost. It is back now.", within: 8)

        slideArm()
        expectState("Armed")
        try bench("restart")
        expect(line, "The computer on Orion restarted.", within: 8)

        slideArm()
        expectState("Armed")
        try bench("stop")
        expect(line, "sam pressed STOP.", within: 8)

        slideArm()
        expectState("Armed")
        try bench("mission DRIVING")
        expect(line, "Orion drove without a Go from a phone. It still reports driving.", within: 8)
        try bench("mission OFF")

        slideArm()
        expectState("Armed")
        try bench("relay CLOSED")
        sleep(0.5)
        try bench("relay OPEN")
        expect(line, "The relay opened.", within: 8)

        slideArm()
        expectState("Armed")
        try bench("mission READY")
        try bench("relay CLOSED")
        waitForGo()
        go.press(forDuration: 1.4)
        expectState("Go")
        expect(line, "Orion did not start in time. The relay is still closed.", within: 8)
        try bench("relay OPEN")
        expect(line, "Orion did not start in time.")
        try bench("mission OFF")

        slideArm()
        expectState("Armed")
        try bench("stop")
        expect(line, "sam pressed STOP.", within: 8)

        try bench("version 2")
        expectState("No link")
        stop.tap()
        expectState("Stop sent")
        sleep(1)
        try bench("version 1")
        expectState("Stopped")
        XCTAssert(line.label.contains(" and 1 more phone pressed STOP."), line.label)
    }
}
