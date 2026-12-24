import EstopCore
import XCTest

/// What the operator does and sees.
final class OperatorTests: AppTestCase {
    func testArmGoAndStop() {
        launch()
        expectState("STOPPED")
        slideArm()
        expectState("ARMED")
        expect(app.staticTexts["wait"], "GO WAITS FOR MISSION READY")
        bevo.change { $0.mission = .ready }
        XCTAssert(go.waitForExistence(timeout: 5))
        go.press(forDuration: 1.4)
        expectState("GO")
        XCTAssertFalse(app.buttons["setup"].exists, "Setup opens during a hold")
        stop.tap()
        expectState("STOPPED")
        XCTAssert(app.staticTexts["BY ana\u{A0}(YOU)"].exists)
        expect(app.staticTexts["alert"], "STOP CONFIRMED")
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
        expectState("NO LINK")
        expect(app.staticTexts["alert"], "BEVO HAS STOPPED THE FEED")
        XCTAssertFalse(arm.exists || go.exists)
        stop.tap()
        expectState("STOP SENT, NOT CONFIRMED")
        sleep(3)
        expectState("STOP SENT, NOT CONFIRMED")
        bevo.setAnswers(true)
        expectState("STOPPED")
        expect(app.staticTexts["alert"], "STOP CONFIRMED")
    }

    /// The car misses the Stop.
    func testACarThatStillDrives() {
        launch()
        armAndGo()
        bevo.change { $0.mission = .driving; $0.relay = .closed }
        sleep(0.3)
        XCTAssertEqual(state.label, "GO")
        stop.tap()
        expectState("STOPPING")
        expect(app.staticTexts["alert"], "STOP CONFIRMED")
        expect(app.staticTexts["message"], "THE CAR MAY STILL MOVE")
        XCTAssertFalse(arm.exists)
        expect(app.staticTexts["wait"], "ARM WAITS FOR THE CAR")
        bevo.change { $0.mission = .emergency; $0.relay = .open }
        expectState("STOPPED")
        XCTAssert(arm.waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["message"].exists)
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
        XCTAssert(app.staticTexts["BY sam"].waitForExistence(timeout: 5))
        XCTAssertEqual(kinds, [.hello])
    }

    // MARK: - Stop is everywhere

    func testStopIsOnEachScreenInTheSamePlace() {
        launch()
        expectState("STOPPED")
        let place = stop.frame
        XCTAssertEqual(place.maxY, app.frame.maxY)
        XCTAssertEqual(place.width, app.frame.width)

        app.buttons["setup"].tap()
        app.buttons["ADDRESS"].tap()
        XCTAssert(app.buttons["key 1"].waitForExistence(timeout: 2))
        XCTAssertEqual(stop.frame, place)
        stop.tap()
        expectState("STOPPED")  // The app returns to the main screen.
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
        expectState("STOPPED")
        app.buttons["setup"].tap()
        XCTAssert(app.buttons["done"].waitForExistence(timeout: 5))
        bevo.change { $0.hold(.armed, by: "sam") }
        expectState("ARMED")
        XCTAssert(app.staticTexts["sam HAS CONTROL"].exists)
        XCTAssertFalse(app.buttons["done"].exists)
        XCTAssertFalse(app.buttons["setup"].exists)
    }

    func testSetupClosesWhenAStoppedCarDrives() {
        launch()
        expectState("STOPPED")
        app.buttons["setup"].tap()
        XCTAssert(app.buttons["done"].waitForExistence(timeout: 5))
        bevo.change { $0.mission = .driving }
        expectState("STOPPING")
        XCTAssertFalse(app.buttons["done"].exists)
        // The logs and the address stay in reach, also if the relay stays closed.
        XCTAssert(app.buttons["setup"].exists)
    }

    // MARK: - The heartbeat ends

    func testTheHoldEndsWhenTheAppIsNotInFront() {
        launch()
        slideArm()
        expectState("ARMED")
        XCUIDevice.shared.press(.home)
        sleep(1)
        let count = bevo.change { $0.received.count }
        sleep(2)
        XCTAssertEqual(bevo.change { $0.received.count }, count, "the app sends in the background")
        // BEVO still shows the hold. The phone must not take it back on its own.
        app.activate()
        let letGo = "THIS PHONE GAVE UP CONTROL"
        expect(app.staticTexts[letGo], letGo)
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
        expectState("STOPPED")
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
        let why = app.staticTexts["This phone has no key. Start the app again (keychain\u{A0}-25308)."]
        XCTAssert(why.waitForExistence(timeout: 5))
        XCTAssertEqual(state.label, "NO LINK")
        stop.tap()
        expectState("STOP NOT SENT")
        XCTAssert(why.exists)
        XCTAssertEqual(app.staticTexts["message"].label, "THE CAR MAY STILL MOVE")
        XCTAssertEqual(kinds, [])
    }

    func testWithNoAddressAStopWaits() {
        launch(address: "", port: 0)
        XCTAssert(app.staticTexts["No BEVO address."].exists)
        stop.tap()
        expectState("STOP NOT SENT")
        // The Stop goes on when the operator corrects the address.
        type(address: "127.0.0.1")
        expect(app.staticTexts["alert"], "STOP CONFIRMED")
    }
}
