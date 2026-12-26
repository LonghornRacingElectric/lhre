import EstopCore
import XCTest

/// Goes through each screen and state and checks that no text or button leaves its
/// place. With ESTOP_SHOTS, a folder on the Mac, it also saves a PNG of each one. Look
/// at them after a change of a view: the tests cannot see bad contrast or a cut text.
final class ScreenshotTests: AppTestCase {
    private var prefix = ""

    func testNormalText() throws { try takeAll("normal", []) }
    /// The main screen stays the same. The setup screen gets larger text and scrolls.
    func testLargestText() throws {
        try takeAll("large", ["-UIPreferredContentSizeCategoryName",
                              "UICTContentSizeCategoryAccessibilityXXXL"])
    }

    private func takeAll(_ name: String, _ more: [String]) throws {
        prefix = "\(UIDevice.current.name.replacing(" ", with: "-"))_\(name)"
        launch(address: "", port: 0, more: more)
        try shot("01_no-address")
        stop.tap()
        try shot("02_not-sent")

        bevo.setAnswers(false)
        bevo.change { $0.mission = .unknown }
        launch(conditions: "bad", more: more)
        try shot("03_never-answered_bad-phone")
        bevo.change { $0.canArm = false }
        bevo.setAnswers(true)
        expectState("Stop is on")
        try shot("04_new-link_bad-phone")

        launch(more: more)
        bevo.change { bevo in
            bevo.stopCar(.stop, by: "a-long-name-1234")
            (bevo.stopCount, bevo.canArm) = (3, true)
            (bevo.mission, bevo.fault, bevo.relay) = (.emergency, 11, .open)
        }
        XCTAssert(arm.waitForExistence(timeout: 5))
        try shot("05_stopped-by-others_fault")
        let start = arm.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5))
        func slide(_ part: Double) {
            start.press(forDuration: 0.05, thenDragTo: arm.coordinate(
                withNormalizedOffset: CGVector(dx: part, dy: 0.5)),
                        withVelocity: .fast, thenHoldForDuration: 2)
        }
        try shot("06_slide-began", during: 1.5) { slide(0.35) }
        try shot("06_slide-goes-on", during: 1.5) { slide(0.75) }
        bevo.change { $0.refuseWith = .notSteady }
        try shot("06_slide-at-the-end", during: 1.5) { slide(0.98) }
        expect(banner, "Orion did not arm.")
        try shot("07_arm-refused_fault")

        bevo.change { $0.refuseWith = .none; $0.fault = 0; $0.mission = .off }
        slideArm()
        expectState("Armed")
        // The relay closes a moment after the Arm. If it opens after that, BEVO stops the car.
        bevo.change { $0.mission = .ready; $0.relay = .open }
        expect(note, "Waiting for the relay to close.")
        try shot("08_armed_relay-open")
        bevo.change { $0.mission = .off; $0.relay = .closed }
        expect(note, "Waiting for Orion to be ready.")
        try shot("08_armed")
        bevo.change { $0.mission = .ready }
        XCTAssert(goIn.waitForExistence(timeout: 2))
        try checkFrames(isMain: true, "09_go-in-3-s")
        while goIn.exists, goIn.label != "Go in 3 s" { sleep(0.05) }
        try save(XCUIScreen.main.screenshot(), "09_go-in-3-s")
        waitForGo()
        try shot("09_go-offered")
        try shot("10_go-held", during: 0.75) { go.press(forDuration: 1.5) }
        expectState("Go")
        try shot("11_go")
        bevo.change { $0.mission = .driving }
        expectState("Driving")
        try shot("11_driving")
        bevo.change { $0.mission = .finished }
        expectState("Finished")
        try shot("11_finished")
        bevo.change { $0.mission = .emergency; $0.fault = 3 }
        expectState("Emergency")
        try shot("11_emergency")
        bevo.change { $0.mission = .driving; $0.fault = 0 }
        expectState("Driving")
        try shot("12_stop-pressed", during: 0.6) { stop.press(forDuration: 1.2) }
        expect(note, "Stop the car another way.")
        try shot("13_stopping-after-1-s")
        bevo.change { $0.mission = .emergency; $0.relay = .open }
        expectState("Stopped")
        try shot("13_stop-received")
        bevo.change { $0.mission = .finished }
        expect(detail, "Reset Orion and select its mission first.")
        XCTAssertFalse(arm.exists)
        try shot("13_stopped-after-the-run")
        bevo.change { $0.mission = .unknown; $0.relay = .unknown }
        expectState("Stop is on")
        try shot("13_stop-is-on")

        bevo.change { $0.mission = .ready }
        armAndGo()
        bevo.change { $0.mission = .driving }
        expectState("Driving")
        bevo.setAnswers(false)
        expect(detail, "Press STOP too. Orion should stop by itself, but this phone cannot see it.")
        try shot("14_no-link_feed-over")
        stop.tap()
        try shot("15_stop-sent")
        sleep(1)
        try shot("15_stop-sent-after-1-s")
        bevo.change { $0.mission = .emergency }
        bevo.setAnswers(true)
        expectState("Stopped")
        bevo.change { $0.stopCar(.linkLost, by: "ana"); $0.stateByYou = true }
        expect(line, "The link was lost. It is back now.")
        try shot("16_link-lost")
        bevo.change { $0.stopCar(.released, by: "a-long-name-1234") }
        expect(line, "a-long-name-1234's phone gave up control.")
        try shot("16_another-phone-gave-up-control")
        bevo.change { $0.hold(.armed, by: "sam"); $0.canArm = false; $0.mission = .ready }
        expectState("Armed")
        try shot("17_another-phone-armed")
        bevo.change { $0.hold(.go, by: "a-long-name-1234"); $0.mission = .driving }
        expectState("Driving")
        try shot("17_another-phone-drives")
        bevo.change { $0.stopCar(.noGo); $0.mission = .driving; $0.relay = .open }
        expectState("Stopping")
        try shot("17_drove-without-a-go")
        bevo.change { $0.stopCar(.relayOpened); $0.mission = .emergency; $0.canArm = true }
        expect(line, "The relay opened.")
        try shot("17_relay-opened")
        bevo.change { $0.stopCar(.goUnused); $0.mission = .ready }
        expect(line, "Orion did not start in time.")
        try shot("17_go-unused")
        bevo.change { $0.refuseWith = .relayClosed }
        slideArm()
        expect(banner, "Orion did not arm.")
        try shot("17_arm-refused_relay-closed")
        // BEVO accepts an Arm again when the link is steady for 2 s.
        bevo.change { bevo in
            bevo.stopCar(.clock)
            (bevo.refuseWith, bevo.canArm) = (.none, false)
            (bevo.mission, bevo.fault) = (.emergency, 200)
        }
        expect(line, "Orion had a clock error.")
        try shot("18_clock-error")
        bevo.change { $0.canArm = true }
        XCTAssert(arm.waitForExistence(timeout: 5))
        try shot("18_clock-error-after-2-s")

        launch(more: more, environment: ["ESTOP_ENDS_IN_HOURS": "0.01"])
        expectState("Stopped")
        try shot("18_app-ends")
        launch(conditions: "bad", more: more, environment: ["ESTOP_ENDS_IN_HOURS": "47"])
        expectState("Stopped")
        try shot("18_app-ends_bad-phone")

        launch(more: more, environment: ["ESTOP_NO_KEY": "1"])
        try shot("19_no-key")
        stop.tap()
        try shot("19_no-key-stop")

        launch(more: more)
        app.buttons["setup"].tap()
        try shot("20_setup")
        app.buttons["address"].tap()
        try shot("21_setup-keys")
        app.buttons["done"].tap()
        app.buttons["setup"].tap()
        for page in 1...20 {
            scrollSetup(from: 0.62, to: 0.08)
            try shot("22_setup-page-\(page < 10 ? "0" : "")\(page)")
            if isClear(app.buttons["debug"]) { break }
        }
        app.buttons["debug"].tap()
        app.buttons["measure"].tap()
        try shot("30_debug")
        app.buttons["done"].tap()
        scroll(to: app.buttons["share"])
        app.buttons["share"].tap()
        XCTAssert(app.otherElements["ActivityListView"].waitForExistence(timeout: 20))
        sleep(2)
        try shot("31_share-sheet")
    }

    private var folder: URL? {
        ProcessInfo.processInfo.environment["ESTOP_SHOTS"].map { URL(filePath: $0) }
    }

    private func shot(_ name: String) throws {
        sleep(0.5)
        if !name.hasPrefix("31") { try checkFrames(isMain: name < "20", name) }
        try save(XCUIScreen.main.screenshot(), name)
    }

    /// Take the picture while the finger is on the screen.
    private func shot(_ name: String, during delay: Double, of gesture: () -> Void) throws {
        nonisolated(unsafe) var picture: XCUIScreenshot?
        let isDone = expectation(description: name)
        DispatchQueue.global().asyncAfter(deadline: .now() + delay) {
            picture = XCUIScreen.main.screenshot()
            isDone.fulfill()
        }
        gesture()
        wait(for: [isDone], timeout: 10)
        try save(picture!, name)
    }

    private func save(_ picture: XCUIScreenshot, _ name: String) throws {
        guard let folder else { return }
        try picture.pngRepresentation.write(to: folder.appending(path: "\(prefix)_\(name).png"))
    }

    /// Everything stays inside the width of the screen, and each control at least 16
    /// points inside it. A hand that holds the phone covers its edge. The main screen does not
    /// scroll, so there everything also stays above Stop, and nothing overlaps.
    private func checkFrames(isMain: Bool, _ name: String) throws {
        let screen = app.frame, limit = stop.frame.minY
        var seen: [(label: String, frame: CGRect)] = []
        func visit(_ element: any XCUIElementSnapshot) {
            if [.staticText, .button].contains(element.elementType), element.identifier != "stop",
               !element.frame.isEmpty {
                let frame = element.frame.insetBy(dx: 0.5, dy: 0.5)
                XCTAssert(frame.minX >= 0 && frame.maxX <= screen.width,
                          "\(name): \(element.label) leaves the screen: \(frame)")
                if element.elementType == .button {
                    XCTAssert(frame.minX >= 16 && frame.maxX <= screen.width - 16,
                              "\(name): \(element.label) is too near to the edge: \(frame)")
                }
                if isMain {
                    XCTAssertLessThanOrEqual(frame.maxY, limit, "\(name): \(element.label)")
                    for other in seen where other.frame.intersects(frame) {
                        XCTFail("\(name): \(element.label) \(frame) lies over \(other.label) \(other.frame)")
                    }
                    seen.append((element.label, frame))
                }
            } else {
                element.children.forEach(visit)
            }
        }
        visit(try app.snapshot())
        if isMain { XCTAssertGreaterThan(seen.count, 1, name) }
    }
}
