import EstopCore
import EstopTesting
import XCTest

/// The app in the simulator and a stand-in for BEVO in this test process.
@MainActor
class AppTestCase: XCTestCase {
    let app = XCUIApplication()
    private(set) var bevo: FakeBevoServer!

    var stop: XCUIElement { app.buttons["stop"] }
    var state: XCUIElement { app.staticTexts["state"] }
    var arm: XCUIElement { app.buttons["arm"] }
    var go: XCUIElement { app.buttons["go"] }
    /// The place of the Go before the car was Ready for 5 s.
    var goIn: XCUIElement { app.staticTexts["go_in"] }
    /// Why the car is in this state.
    var line: XCUIElement { app.staticTexts["line"] }
    /// What to do now, if there is nothing to slide or to hold.
    var note: XCUIElement { app.staticTexts["note"] }
    var detail: XCUIElement { app.staticTexts["note_detail"] }
    /// What happened to the last press.
    var banner: XCUIElement { app.staticTexts["banner"] }

    override func setUp() async throws {
        continueAfterFailure = false
        bevo = try FakeBevoServer()
        bevo.change { $0.mission = .off }
    }

    func launch(address: String = "127.0.0.1", port: UInt16? = nil, conditions: String = "good",
                more: [String] = [], environment: [String: String] = [:]) {
        // iOS lets launch arguments stand in for saved settings.
        app.launchArguments = ["-address", address, "-port", "\(port ?? bevo.port)"] + more
        app.launchEnvironment = environment.merging(["ESTOP_CONDITIONS": conditions]) { $1 }
        app.launch()
    }

    /// Start with no address and enter it by hand, so that the app saves it.
    func enterAddress() {
        launch(address: "", port: 0)
        expectState("No link")
        type(address: "127.0.0.1")
        expectState("Stopped")
    }

    func type(address: String) {
        app.buttons["setup"].tap()
        app.buttons["address"].tap()
        for key in address { app.buttons["key \(key)"].tap() }
        app.buttons["port"].tap()
        for key in "\(bevo.port)" { app.buttons["key \(key)"].tap() }
        app.buttons["save"].tap()
        app.buttons["done"].tap()
    }

    func expectState(_ text: String, within seconds: Double = 5, line: UInt = #line) {
        expect(state, text, within: seconds, line: line)
    }

    func expect(_ element: XCUIElement, _ text: String, within seconds: Double = 5,
                line: UInt = #line) {
        XCTAssert(element.wait(for: \.label, toEqual: text, timeout: seconds),
                  "expected \(text), got \(element.exists ? element.label : "nothing")", line: line)
    }

    /// The line below STOP: what BEVO said about it, or whether it can arrive.
    func expectStopNote(_ text: String, within seconds: Double = 5, line: UInt = #line) {
        let end = Date.now + seconds
        while stop.value as? String != text, Date.now < end { sleep(0.05) }
        XCTAssertEqual(stop.value as? String, text, line: line)
    }

    /// Slide the thumb this part of the way.
    func slideArm(_ part: Double = 1) {
        XCTAssert(arm.waitForExistence(timeout: 5))
        let start = arm.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5))
        let end = arm.coordinate(withNormalizedOffset: CGVector(dx: 0.1 + 0.88 * part, dy: 0.5))
        start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .fast,
                    thenHoldForDuration: 0.05)
    }

    /// Whether an operator can see and tap it. XCUITest also calls a button hittable
    /// that lies behind STOP, because STOP is in its own window. The tap then hits STOP.
    func isClear(_ element: XCUIElement) -> Bool {
        element.isHittable && element.frame.maxY <= stop.frame.minY
    }

    /// Move the setup screen in small steps until the element is free. The screen
    /// goes on a little after each step, so it can go past the element and back.
    func scroll(to element: XCUIElement, line: UInt = #line) {
        let top = app.scrollViews.firstMatch.frame.minY
        for _ in 0..<40 where !isClear(element) {
            let isAbove = element.exists && element.frame.minY < top
            scrollSetup(from: isAbove ? 0.3 : 0.6, to: isAbove ? 0.6 : 0.2)
        }
        XCTAssert(isClear(element), "cannot reach \(element) in \(app.debugDescription)", line: line)
    }

    /// The list goes on behind Stop, so begin well above it. Drag at the edge of the
    /// screen, where there is no button.
    func scrollSetup(from: Double, to: Double) {
        let list = app.scrollViews.firstMatch
        list.coordinate(withNormalizedOffset: CGVector(dx: 0.01, dy: from))
            .press(forDuration: 0.05, thenDragTo: list.coordinate(
                withNormalizedOffset: CGVector(dx: 0.01, dy: to)),
                   withVelocity: .fast, thenHoldForDuration: 0.2)
    }

    /// The app offers Go when the car was Ready for 5 s.
    func waitForGo(line: UInt = #line) {
        XCTAssert(go.waitForExistence(timeout: 9), line: line)
    }

    func armAndGo() {
        bevo.change { $0.mission = .ready }
        slideArm()
        expectState("Armed")
        waitForGo()
        go.press(forDuration: 1.4)
        expectState("Go")
    }

    /// The kinds of the packets that BEVO got, without repeats.
    var kinds: [Kind] {
        bevo.change { $0.received }.map(\.kind).reduce(into: []) { kinds, kind in
            if kinds.last != kind { kinds.append(kind) }
        }
    }

    func sleep(_ seconds: Double) { Thread.sleep(forTimeInterval: seconds) }
}
