@testable import EstopCore
import Foundation
import Testing

/// What the screen shows: the second table of "What the app must do", the table of
/// `state_by`, and the sentences that must not appear.
struct ScreenTests {
    let pair = Pair()

    // MARK: - The age of the status

    @Test func aFreshStatusShowsTheStateAndTheCar() {
        pair.bevo.mission = .ready
        pair.bevo.fault = 1
        pair.arm()
        pair.bevo.relay = .closed
        pair.run(50)
        let screen = pair.screen(after: 300)
        #expect(screen.title == "ARMED" && screen.look == .armed && !screen.isOld)
        #expect(screen.lines == ["THIS PHONE HAS CONTROL"])
        #expect(screen.values.map(\.text)
                == ["READY", "ODOM_STALE", "CLOSED", "62 ms", "12 ms"])
        #expect(screen.stopReady && screen.stopNote == "LINK OK")
    }

    @Test func anOldStatusShowsNoLink() {
        pair.arm()
        let screen = pair.screen(after: 301)
        #expect(screen.title == "NO LINK" && screen.look == .noLink)
        #expect(screen.isOld && screen.action == .none)
        #expect(screen.lines == ["LAST STATE: ARMED, 0.30\u{A0}s\u{A0}OLD"])
        #expect(!screen.stopReady && screen.stopNote == "NO LINK")
        #expect(screen.values.isEmpty, "an old FAULT NONE looks like a fact")
    }

    /// The age starts when the question left, not when the answer arrived.
    @Test func theAgeOfAStatusStartsWhenItsPacketLeft() throws {
        pair.run(200)
        let reply = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
        pair.phone.receive(reply.bytes, at: pair.now + .ms(290))
        #expect(pair.phone.isLive(at: pair.now + .ms(300)))
        #expect(!pair.phone.isLive(at: pair.now + .ms(301)))
    }

    @Test func theAgeStaysRightAfterALongTime() {
        pair.arm()
        pair.isLinked = false
        pair.run(100_000)  // longer than the phone remembers its packets
        #expect(pair.screen().lines == ["LAST STATE: ARMED, 100\u{A0}s\u{A0}OLD"])
    }

    // MARK: - BEVO has stopped the feed

    @Test func theActivePhoneKnowsWhenTheFeedIsOver() throws {
        pair.arm()
        let reply = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
        pair.phone.receive(reply.bytes, at: pair.now + .ms(100))
        // The challenge arrived 100 ms after the question left, so it is younger.
        #expect(pair.screen(after: 400).title == "NO LINK")
        #expect(pair.screen(after: 400).alert == nil)
        #expect(pair.screen(after: 401).alert == "BEVO HAS STOPPED THE FEED")
    }

    /// Another phone can hold the car, and then BEVO still feeds.
    @Test func aPhoneThatIsNotActiveNeverSaysThatTheFeedIsOver() {
        pair.run(200)
        #expect(pair.screen(after: 5000).alert == nil)
        pair.slideArm()
        pair.isLinked = false
        pair.run(1000)
        #expect(pair.phone.mode == .arming && pair.screen().title == "NO LINK")
        #expect(pair.screen().alert == nil)
        pair.bevo.hold(.go, by: "sam")
        pair.isLinked = true
        pair.run(2000)
        pair.phone.pressStop(at: pair.now)
        #expect(pair.screen(after: 5000).alert == nil)
    }

    @Test func noScreenSaysThatTheCarHasStopped() {
        pair.go()
        for wait in [0, 400, 60_000] {
            let screen = pair.screen(after: wait)
            let text = ([screen.title, screen.alert ?? ""] + screen.lines).joined(separator: " ")
            #expect(!text.contains("CAR HAS STOPPED") && !text.contains("STOPPED,"))
        }
    }

    // MARK: - Stop

    @Test func aStopIsNotConfirmedUntilBevoSaysSo() {
        pair.go()
        pair.isLinked = false
        pair.phone.pressStop(at: pair.now)
        pair.exchange()
        #expect(pair.screen().title == "STOP SENT, NOT CONFIRMED")
        #expect(pair.screen().look == .unconfirmed && pair.screen().stopNote == "NOT CONFIRMED")
        #expect(pair.screen().lines == ["BEVO SHOWS GO"])
        let late = pair.screen(after: 400)
        #expect(late.title == "STOP SENT, NOT CONFIRMED")
        #expect(late.alert == "BEVO HAS STOPPED THE FEED" && late.message == nil)
        #expect(pair.screen(after: 999).message == nil)
        #expect(pair.screen(after: 1000).message == Self.warning)
        pair.isLinked = true
        pair.run(20)
        #expect(pair.screen().title == "STOPPED" && pair.screen().lines == ["BY ana\u{A0}(YOU)"])
        #expect(pair.screen().alert == "STOP CONFIRMED" && pair.screen().message == nil)
        #expect(pair.screen(after: 400).alert == nil, "STOP CONFIRMED needs a link")
    }

    @Test func aStopThatCannotLeaveIsNotCalledSent() {
        pair.phone.pressStop(at: pair.now)
        let screen = pair.screen(sendError: "No BEVO address", sent: false)
        #expect(screen.title == "STOP NOT SENT" && screen.stopNote == "NOT SENT")
        #expect(screen.lines == ["No BEVO address."])
        #expect(screen.message == Self.warning, "BEVO cannot have it, so do not wait 1 s")
        #expect(pair.screen(sent: true).message == nil)
    }

    @Test func beforeTheFirstAnswerItShowsNoLinkAndStopIsNotReady() {
        let screen = pair.screen()
        #expect(screen.title == "NO LINK")
        #expect(screen.lines == ["BEVO has not answered. Check the address and the\u{A0}pairing."])
        #expect(!screen.stopReady && screen.values.isEmpty && screen.alert == nil)
    }

    // MARK: - Why the car stopped, and who did it

    @Test(arguments: [
        (StopReason.stop, "sam", false, 1, ["BY sam"]),
        (.stop, "ana", true, 1, ["BY ana\u{A0}(YOU)"]),
        (.stop, "sam", false, 2, ["BY sam", "2 phones pressed Stop"]),
        (.linkLost, "ana", true, 0, ["LINK WAS LOST: ana\u{A0}(YOU)"]),
        (.boot, "", false, 0, ["BEVO RESTARTED"]),
        (.clock, "", false, 0, ["CLOCK ERROR ON BEVO"]),
        (.clock, "sam", false, 1, ["CLOCK ERROR ON BEVO", "STOP ALSO BY sam"]),
        (.noGo, "", false, 0, ["THE CAR DROVE WITHOUT\u{A0}A\u{A0}GO"]),
    ])
    func theStoppedScreen(reason: StopReason, name: String, you: Bool, count: Int, lines: [String]) {
        pair.bevo.mission = .emergency
        pair.bevo.stopCar(reason, by: name)
        pair.bevo.stateByYou = you
        pair.bevo.stopCount = UInt8(count)
        pair.run(200)
        let screen = pair.screen()
        #expect(screen.title == "STOPPED" && screen.look == .stopped && screen.lines == lines)
        #expect(screen.action == .arm(epoch: pair.bevo.epoch))
    }

    // MARK: - The headline after a Stop

    static let warning = Screen.Message(title: "THE CAR MAY STILL MOVE",
                                        detail: "Use another way to stop the car.", isLoud: true)

    /// `STOPPED` is the state of BEVO, and a person reads it as "the car stands still".
    @Test(arguments: [
        (Mission.driving, Relay.unknown, "MISSION"), (.emergency, .closed, "RELAY"),
        (.unknown, .closed, "RELAY"), (.driving, .open, "MISSION"),
    ])
    func aCarThatDoesNotShowTheStopIsStopping(mission: Mission, relay: Relay, bad: String) {
        pair.go()
        (pair.bevo.mission, pair.bevo.relay) = (.driving, .closed)
        pair.run(100)
        #expect(pair.screen().values.allSatisfy { !$0.isBad })
        pair.phone.pressStop(at: pair.now)
        (pair.bevo.mission, pair.bevo.relay) = (mission, relay)
        pair.run(20)
        let screen = pair.screen()
        #expect(screen.title == "STOPPING" && screen.look == .stopping && screen.keepsAwake)
        #expect(screen.alert == "STOP CONFIRMED" && screen.message == nil)
        #expect(screen.values.first { $0.name == bad }?.isBad == true)
        #expect(screen.action == .wait("ARM WAITS FOR THE CAR") && !pair.slideArm())

        // The Stop was confirmed at 0 ms of these 1000 ms, and the car had its time.
        pair.run(960)
        #expect(pair.screen().message == nil)
        pair.run(40)
        #expect(pair.screen().message == Self.warning)
        #expect(pair.screen().alert == "STOP CONFIRMED")
        // A second Stop does not give the car a new second.
        pair.phone.pressStop(at: pair.now)
        pair.run(20)
        #expect(pair.phone.mode == .idle && pair.screen().message == Self.warning)

        (pair.bevo.mission, pair.bevo.relay) = (.emergency, .open)
        pair.run(50)
        #expect(pair.screen().title == "STOPPED" && pair.screen().message == nil)
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
    }

    /// The next STOPPED gets its own second.
    @Test func aNewDriveStartsTheTimeAgain() {
        pair.bevo.relay = .open
        pair.run(5000)
        pair.go()
        pair.bevo.relay = .closed
        pair.phone.pressStop(at: pair.now)
        pair.run(500)
        #expect(pair.screen().title == "STOPPING" && pair.screen().message == nil)
    }

    /// This is the car until its reports exist. BEVO knows nothing about it.
    @Test func whenNobodyMeasuredTheCarItSaysOnlyThatStopIsOn() {
        pair.bevo.stopCar(.stop, by: "sam")
        pair.run(200)
        #expect(pair.screen().title == "STOP IS ON" && pair.screen().look == .stopped)
        #expect(pair.screen().lines == ["BY sam", "The car does not report. Look at it."])
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
        pair.bevo.relay = .open
        pair.run(50)
        #expect(pair.screen().title == "STOPPED" && pair.screen().lines == ["BY sam"])
        #expect(pair.screen().values.first { $0.name == "RELAY" }?.isBad == false)
    }

    // MARK: - What the operator can do

    @Test func eachScreenOffersOneAction() {
        #expect(pair.screen().action == .none)
        pair.bevo.canArm = false
        pair.run(100)
        #expect(pair.screen().action == .wait("ARM WAITS FOR BEVO"))
        pair.phone.setBlock(.onCall, at: pair.now)
        #expect(pair.screen().action == .wait("END THE CALL TO ARM"))
        pair.phone.setBlock(nil, at: pair.now)
        pair.bevo.canArm = true
        pair.run(100)
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
        pair.slideArm()
        #expect(pair.screen().action == .wait("ARM SENT"))
        pair.run(50)
        #expect(pair.screen().action == .wait("GO WAITS FOR MISSION READY") && !pair.pressGo())
        pair.bevo.mission = .ready
        pair.run(50)
        #expect(pair.screen().action == .go(epoch: pair.bevo.epoch))
        pair.pressGo()
        #expect(pair.screen().action == .wait("GO SENT"))
        pair.run(50)
        #expect(pair.screen().title == "GO" && pair.screen().action == .none)
        pair.phone.pressStop(at: pair.now)
        #expect(pair.screen().action == .none)
    }

    @Test func theConfirmedStopLeavesTheScreenWhenTheStateChanges() {
        pair.phone.pressStop(at: pair.now)
        pair.run(100)
        #expect(pair.screen().alert == "STOP CONFIRMED")
        pair.bevo.hold(.armed, by: "sam")
        pair.run(100)
        #expect(pair.screen().title == "ARMED" && pair.screen().alert == nil)
    }

    @Test func itSaysWhoHoldsTheCar() {
        pair.bevo.hold(.armed, by: "sam")
        pair.run(100)
        #expect(pair.screen().lines == ["sam HAS CONTROL"])
        #expect(pair.screen().action == .none && !pair.screen().holdsCar)
        #expect(pair.screen().isArmed && !pair.screen(after: 400).isArmed)
        pair.bevo.active = true  // this phone held it before the app restarted
        pair.run(100)
        #expect(pair.screen().lines == ["THIS PHONE GAVE UP CONTROL"])
    }

    @Test func thePhoneStaysAwakeWhileTheCarCanMove() {
        pair.run(200)
        #expect(!pair.screen().keepsAwake)
        pair.bevo.hold(.go, by: "sam")
        pair.run(200)
        #expect(pair.screen().keepsAwake && !pair.screen().holdsCar)
        pair.isLinked = false
        pair.run(5000)
        #expect(pair.screen().keepsAwake)
    }

    @Test func aNoticeEndsWhenTheStateChanges() {
        pair.run(200)
        pair.bevo.refuseWith = .notSteady
        pair.slideArm()
        pair.run(500)
        #expect(pair.screen().message?.title == "ARM REFUSED: NOT_STEADY")
        pair.bevo.stopCar(.stop, by: "sam")
        pair.run(50)
        #expect(pair.screen().message == nil)
    }

    @Test func everyRefusalSaysWhatToDo() throws {
        for refusal in Refusal.allCases where refusal != .none {
            let message = try #require(Screen.message(.refused(.go, refusal)))
            #expect(message.title == "GO REFUSED: \(refusal.wireName)" && !message.detail.isEmpty)
        }
    }

    // MARK: - Words

    @Test func theFaultNamesAreTheOnesOfLhrSafety() throws {
        let header = try Repo.text(
            Repo.safety.appending(path: "include/lhr_safety/monitors.hpp"))
        let list = try #require(header.firstMatch(of: /kFaultNames = \{([^}]*)\}/)).1
        #expect(list.matches(of: /"([A-Z_]+)"/).map { String($0.1) } == Screen.faultNames)
        #expect(Screen.faultName(255) == "UNKNOWN" && Screen.faultName(12) == "CODE 12")
    }

    @Test func durations() {
        #expect(Screen.duration(.ms(301)) == "0.30 s")
        #expect(Screen.duration(.ms(42_900)) == "42 s")
        #expect(Screen.duration(.ms(600_000)) == "10 min")
    }
}
