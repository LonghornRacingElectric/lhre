import EstopCore
import XCTest

/// What the operator does and sees.
final class OperatorTests: AppTestCase {
    func testArmGoAndStop() {
        launch()
        expectState("Stopped")
        slideArm()
        expectState("Armed")
        expect(note, "Waiting for Orion to be ready.")
        bevo.change { $0.mission = .ready }
        XCTAssert(go.waitForExistence(timeout: 5))
        go.press(forDuration: 1.4)
        expectState("Go")
        XCTAssertFalse(app.buttons["setup"].exists, "Setup opens during a hold")
        stop.tap()
        expectState("Stopped")
        expect(line, "You pressed STOP.")
        expectStopNote("Stop received")
        sleep(1)
        XCTAssertEqual(kinds, [.hello, .arm, .heartbeat, .go, .heartbeat, .stop, .hello])
    }

    /// A glove that slides off, or a hand that stays on the glass, still stops the car.
    func testStopActsWhenTheFingerLands() {
        launch()
        armAndGo()
        let start = PhoneLink.clock()
        stop.press(forDuration: 2)
        let end = PhoneLink.clock()
        let arrival = bevo.change { bevo in
            zip(bevo.received, bevo.receivedAt).first { $0.0.kind == .stop }!.1
        }
        XCTAssertGreaterThan(end - arrival, .ms(1500))
        print("⏱ STOP arrived \((end - arrival) / .ms(1)) ms before the finger lifted,"
              + " \((arrival - start) / .ms(1)) ms after the test asked for the press")
    }

    func testArmAndGoNeedTheWholeGesture() {
        launch()
        slideArm(0.6)
        arm.tap()
        sleep(0.5)
        XCTAssertEqual(kinds, [.hello])
        bevo.change { $0.mission = .ready }
        slideArm()
        XCTAssert(go.waitForExistence(timeout: 5))
        go.tap()
        go.press(forDuration: 0.5)
        sleep(1)
        XCTAssertEqual(kinds, [.hello, .arm, .heartbeat])
    }

    func testNoLink() {
        launch()
        armAndGo()
        bevo.setAnswers(false)
        expectState("No link")
        expect(note, "Stop the car another way.")
        expect(detail, "Orion should stop by itself, but this phone cannot see it.")
        expectStopNote("May not reach Orion")
        XCTAssertFalse(arm.exists || go.exists)
        stop.tap()
        expectState("Stop sent")
        expectStopNote("Not confirmed")
        sleep(3)
        expectState("Stop sent")
        expect(note, "Stop the car another way.")
        bevo.setAnswers(true)
        expectState("Stopped")
        expectStopNote("Stop received")
    }

    /// The car misses the Stop.
    func testACarThatStillDrives() {
        launch()
        armAndGo()
        bevo.change { $0.mission = .driving; $0.relay = .closed }
        expectState("Driving")
        stop.tap()
        expectState("Stopping")
        expect(line, "Orion still reports driving.")
        expectStopNote("Stop received")
        expect(note, "Stop the car another way.")
        expect(detail, "The car may still move.")
        XCTAssertFalse(arm.exists)
        bevo.change { $0.mission = .emergency; $0.relay = .open }
        expectState("Stopped")
        XCTAssert(arm.waitForExistence(timeout: 5))
        XCTAssertFalse(note.exists)
    }

    /// A screen that changed under the finger must not arm the car.
    func testAnotherStopEndsTheSlide() {
        launch()
        XCTAssert(arm.waitForExistence(timeout: 5))
        let bevo = bevo!
        DispatchQueue.global().asyncAfter(deadline: .now() + 1.5) {
            bevo.change { $0.stopCar(.stop, by: "sam") }
        }
        let start = arm.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5))
        start.press(forDuration: 0.05,
                    thenDragTo: arm.coordinate(withNormalizedOffset: CGVector(dx: 0.98, dy: 0.5)),
                    withVelocity: .fast, thenHoldForDuration: 3)
        expect(line, "sam pressed STOP.")
        XCTAssertEqual(kinds, [.hello])
    }

    /// The car cannot follow a Go while its relay is open.
    func testGoWaitsForTheRelay() {
        launch()
        slideArm()
        expectState("Armed")
        bevo.change { $0.mission = .ready; $0.relay = .open }
        expect(note, "Waiting for the relay to close.")
        XCTAssertFalse(go.exists)
        bevo.change { $0.relay = .closed }
        XCTAssert(go.waitForExistence(timeout: 5))
    }

    // MARK: - Stop is everywhere

    /// A finger that misses STOP must not land on Arm or Go.
    func testTheControlsAreFarFromStopAndFromTheEdge() {
        launch()
        XCTAssert(arm.waitForExistence(timeout: 5))
        for control in [arm, app.buttons["setup"]] {
            XCTAssertGreaterThanOrEqual(control.frame.minX, 16)
            XCTAssertLessThanOrEqual(control.frame.maxX, app.frame.width - 16)
        }
        XCTAssertGreaterThanOrEqual(stop.frame.minY - arm.frame.maxY, 48)
        bevo.change { $0.mission = .ready }
        slideArm()
        XCTAssert(go.waitForExistence(timeout: 5))
        XCTAssertGreaterThanOrEqual(stop.frame.minY - go.frame.maxY, 48)
        XCTAssertGreaterThan(stop.frame.height, 2.5 * go.frame.height)
    }

    /// The round corners are only a picture. The whole rectangle is STOP.
    func testTheCornersOfStopAlsoStop() {
        launch()
        for corner in [CGVector(dx: 0.005, dy: 0.01), CGVector(dx: 0.995, dy: 0.01)] {
            armAndGo()
            stop.coordinate(withNormalizedOffset: corner).tap()
            expectState("Stopped")
        }
    }

    /// The new start counts its presses from 1 again. BEVO must not take them for copies.
    func testStopWorksAfterARestartOfTheApp() {
        for _ in 1...2 {
            launch()
            armAndGo()
            stop.tap()
            expectState("Stopped")
            expectStopNote("Stop received")
            app.terminate()
        }
    }

    func testStopIsOnEachScreenInTheSamePlace() {
        launch()
        expectState("Stopped")
        let place = stop.frame
        XCTAssertEqual(place.maxY, app.frame.maxY)
        XCTAssertEqual(place.width, app.frame.width)
        for look in ["Armed", "Driving", "Stopping", "No link"] {
            switch look {
            case "Armed": bevo.change { $0.hold(.armed, by: "sam") }
            case "Driving": bevo.change { $0.hold(.go, by: "sam"); $0.mission = .driving }
            case "Stopping": bevo.change { $0.stopCar(.stop, by: "sam") }
            default: bevo.setAnswers(false)
            }
            expectState(look)
            XCTAssertEqual(stop.frame, place, look)
        }
        bevo.change { $0.mission = .off }
        bevo.setAnswers(true)
        expectState("Stopped")

        app.buttons["setup"].tap()
        app.buttons["address"].tap()
        XCTAssert(app.buttons["key 1"].waitForExistence(timeout: 2))
        XCTAssertEqual(stop.frame, place)
        stop.tap()
        expectState("Stopped")  // The app returns to the main screen.
        XCTAssertEqual(kinds, [.hello, .stop, .hello])

        app.buttons["setup"].tap()
        scroll(to: app.buttons["share"])
        app.buttons["share"].tap()
        let sheet = app.otherElements["ActivityListView"]
        XCTAssert(sheet.waitForExistence(timeout: 20))
        sleep(1)
        XCTAssertEqual(stop.frame, place)
        stop.tap()
        sleep(0.5)
        XCTAssertEqual(kinds, [.hello, .stop, .hello, .stop, .hello])
    }

    func testSetupClosesWhenAnotherPhoneArms() {
        launch()
        expectState("Stopped")
        app.buttons["setup"].tap()
        XCTAssert(app.buttons["done"].waitForExistence(timeout: 5))
        bevo.change { $0.hold(.armed, by: "sam") }
        expectState("Armed")
        expect(line, "sam has control.")
        XCTAssertFalse(app.buttons["done"].exists)
        XCTAssertFalse(app.buttons["setup"].exists)
    }

    func testSetupClosesWhenAStoppedCarDrives() {
        launch()
        expectState("Stopped")
        app.buttons["setup"].tap()
        XCTAssert(app.buttons["done"].waitForExistence(timeout: 5))
        bevo.change { $0.mission = .driving }
        expectState("Stopping")
        XCTAssertFalse(app.buttons["done"].exists)
        // The logs and the address stay in reach, also if the relay stays closed.
        XCTAssert(app.buttons["setup"].exists)
    }

    // MARK: - The heartbeat ends

    func testTheHoldEndsWhenTheAppIsNotInFront() {
        launch()
        slideArm()
        expectState("Armed")
        XCUIDevice.shared.press(.home)
        sleep(1)
        let count = bevo.change { $0.received.count }
        sleep(2)
        XCTAssertEqual(bevo.change { $0.received.count }, count, "the app sends in the background")
        // BEVO still shows the hold. The phone must not take it back on its own.
        app.activate()
        expect(line, "This phone gave up control.")
        sleep(1)
        let after = bevo.change { $0.received.dropFirst(count) }
        XCTAssertGreaterThan(after.count, 10)
        XCTAssert(after.allSatisfy { $0.kind == .hello }, "\(after.map(\.kind))")
    }

    /// The timer is on the main thread. If the screen freezes, no packet leaves.
    func testAFrozenScreenSendsNothing() {
        launch(environment: ["ESTOP_FREEZE": "1"])
        slideArm()
        sleep(6)
        let times = bevo.change { $0.receivedAt }
        let gap = zip(times.dropFirst(), times).map { $0 - $1 }.max()!
        print("⏱ The main thread stopped for 3000 ms. The longest silence was \(gap / .ms(1)) ms")
        XCTAssertGreaterThan(gap, .ms(2900))
    }

    /// Can the main thread hold 20 packets each second, with a signature for each?
    func testTheRate() {
        launch()
        armAndGo()
        sleep(1)
        let start = PhoneLink.clock()
        sleep(20)
        let times = bevo.change { $0.receivedAt }.filter { $0 > start }
        let gaps = zip(times.dropFirst(), times).map { $0 - $1 }.sorted()
        let text = [0.5, 0.95, 1].map { part in
            String(format: "%.1f", Double(gaps[Int(Double(gaps.count - 1) * part)]) / 1e6)
        }
        print("⏱ 20 s of GO: \(times.count) packets. Time between two, in ms: median \(text[0]), "
              + "95% \(text[1]), greatest \(text[2])")
        XCTAssert((395...405).contains(times.count), "\(times.count) packets in 20 s")
    }

    // MARK: - Setup

    func testEnterTheAddressOfBevo() {
        enterAddress()
        app.terminate()
        app.launchArguments = []
        app.launch()
        expectState("Stopped")
    }

    func testTheKeyStaysTheSame() {
        launch()
        app.buttons["setup"].tap()
        let key = app.staticTexts["public_key"].label
        XCTAssertEqual(key.count, 130)
        app.terminate()
        launch()
        app.buttons["setup"].tap()
        XCTAssertEqual(app.staticTexts["public_key"].label, key)
        let id = app.staticTexts["phone_id"].label.filter { $0 != " " }
        let sent = bevo.change { $0.received.last!.phoneID }
        XCTAssertEqual(id, sent.idText)
    }

    /// The main screen says it, because an operator in Guided Access may never open Setup.
    func testAPhoneWithNoKeySaysSo() {
        launch(environment: ["ESTOP_NO_KEY": "1"])
        let why = "This phone has no key. Start the app again (keychain\u{A0}-25308)."
        expect(line, why)
        XCTAssertEqual(state.label, "No link")
        expectStopNote("STOP cannot leave this phone")
        stop.tap()
        expectState("Not sent")
        XCTAssertEqual(line.label, why)
        XCTAssertEqual(note.label, "Stop the car another way.")
        expectStopNote("STOP did not leave this phone")
        XCTAssertEqual(kinds, [])
    }

    func testWithNoAddressAStopWaits() {
        launch(address: "", port: 0)
        expect(line, "No BEVO address.")
        stop.tap()
        expectState("Not sent")
        // The Stop goes on when the operator corrects the address.
        type(address: "127.0.0.1")
        expectStopNote("Stop received")
    }
}
