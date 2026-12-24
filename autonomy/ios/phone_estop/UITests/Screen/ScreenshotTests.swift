import EstopCore
import XCTest

/// Goes through each screen and state and checks that no text or button leaves its
/// place. With ESTOP_SHOTS, a folder on the Mac, it also saves a PNG of each one. Look
/// at them after a change of a view: the tests cannot see bad contrast or a cut text.
final class ScreenshotTests: AppTestCase {
    private var prefix = ""

    func testBlack() throws { try takeAll("black", []) }
    func testWhite() throws { try takeAll("white", ["-isLight", "YES"]) }
    func testLargestText() throws {
        try takeAll("black-large", ["-UIPreferredContentSizeCategoryName",
                                    "UICTContentSizeCategoryAccessibilityXXXL"])
    }

    private func takeAll(_ theme: String, _ more: [String]) throws {
        prefix = "\(UIDevice.current.name.replacing(" ", with: "-"))_\(theme)"
        launch(address: "", port: 0, more: more)
        try shot("01_no-address")
        stop.tap()
        try shot("02_stop-not-sent")

        bevo.setAnswers(false)
        bevo.change { $0.mission = .unknown }
        launch(conditions: "bad", more: more)
        try shot("03_never-answered_bad-phone")
        bevo.change { $0.canArm = false }
        bevo.setAnswers(true)
        expectState("STOP IS ON")
        try shot("04_new-link_bad-phone")

        launch(more: more)
        bevo.change { bevo in
            bevo.stopCar(.stop, by: "a-long-name-1234")
            (bevo.stopCount, bevo.canArm) = (3, true)
            (bevo.mission, bevo.fault, bevo.relay) = (.emergency, 11, .open)
        }
        XCTAssert(arm.waitForExistence(timeout: 5))
        try shot("05_stopped-by-others")
        let start = arm.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5))
        let end = arm.coordinate(withNormalizedOffset: CGVector(dx: 0.98, dy: 0.5))
        bevo.change { $0.refuseWith = .stale }
        try shot("06_slide-at-the-end", during: 1.5) {
            start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .fast,
                        thenHoldForDuration: 2)
        }
        expect(app.staticTexts["message"], "ARM REFUSED: STALE")
        try shot("07_arm-refused")

        bevo.change { $0.refuseWith = .none; $0.fault = 0; $0.mission = .off }
        slideArm()
        expectState("ARMED")
        bevo.change { $0.relay = .closed }
        try shot("08_armed")
        bevo.change { $0.mission = .ready }
        XCTAssert(go.waitForExistence(timeout: 5))
        try shot("09_go-offered")
        try shot("10_go-held", during: 0.75) { go.press(forDuration: 1.5) }
        expectState("GO")
        bevo.change { $0.mission = .driving }
        try shot("11_go")
        try shot("12_stop-pressed", during: 0.6) { stop.press(forDuration: 1.2) }
        expect(app.staticTexts["message"], "THE CAR MAY STILL MOVE")
        try shot("13_stopping-after-1-s")
        bevo.change { $0.mission = .emergency; $0.relay = .open }
        expectState("STOPPED")
        try shot("13_stop-confirmed")
        bevo.change { $0.mission = .unknown; $0.relay = .unknown }
        expectState("STOP IS ON")
        try shot("13_stop-is-on")

        bevo.change { $0.mission = .ready }
        armAndGo()
        bevo.change { $0.mission = .driving }
        sleep(0.5)
        bevo.setAnswers(false)
        XCTAssert(app.staticTexts["alert"].waitForExistence(timeout: 5))
        try shot("14_no-link_feed-over")
        stop.tap()
        try shot("15_stop-not-confirmed")
        expect(app.staticTexts["message"], "THE CAR MAY STILL MOVE")
        try shot("15_stop-not-confirmed-after-1-s")
        bevo.change { $0.mission = .emergency }
        bevo.setAnswers(true)
        expectState("STOPPED")
        bevo.change { $0.stopCar(.linkLost, by: "ana"); $0.stateByYou = true }
        sleep(0.5)
        try shot("16_link-lost")
        bevo.change { $0.hold(.go, by: "a-long-name-1234"); $0.canArm = false }
        expectState("GO")
        try shot("17_another-phone-holds")
        bevo.change { $0.stopCar(.noGo); $0.mission = .driving; $0.relay = .open }
        expectState("STOPPING")
        try shot("17_drove-without-a-go")
        bevo.change { $0.mission = .emergency }
        bevo.change { $0.stopCar(.clock); $0.fault = 200 }
        sleep(0.5)
        try shot("18_clock-error")

        launch(more: more, environment: ["ESTOP_NO_KEY": "1"])
        try shot("19_no-key")
        stop.tap()
        try shot("19_no-key-stop")

        launch(more: more)
        app.buttons["setup"].tap()
        try shot("20_setup")
        app.buttons["ADDRESS"].tap()
        try shot("21_setup-keys")
        app.buttons["done"].tap()
        app.buttons["setup"].tap()
        for page in 1...20 {
            scrollSetup(from: 0.62, to: 0.08)
            try shot("22_setup-page-\(page < 10 ? "0" : "")\(page)")
            if app.buttons["debug"].isHittable { break }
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

    /// Everything stays inside the width of the screen. The main screen does not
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
                if isMain {
                    XCTAssertLessThanOrEqual(frame.maxY, limit, "\(name): \(element.label)")
                    for other in seen where other.frame.intersects(frame) {
                        XCTFail("\(name): \(element.label) lies over \(other.label)")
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
