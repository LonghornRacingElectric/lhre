@testable import EstopCore
import Foundation
import Testing

/// What the screen shows: the second table of "What the app must do", the table of
/// `stopped_by`, and the sentences that must not appear.
struct ScreenTests {
    let pair = Pair()

    // MARK: - The age of the status

    @Test func aFreshStatusShowsTheStateAndTheCar() {
        pair.bevo.mission = .ready
        pair.bevo.fault = 1
        pair.bevo.relay = .closed
        pair.arm()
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
        pair.bevo.stopCar(.stop, by: "sam")
        pair.bevo.state = .go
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
        #expect(pair.screen(after: 1000).message?.title == "NO ANSWER TO STOP")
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
    }

    @Test func beforeTheFirstAnswerItShowsNoLinkAndStopIsNotReady() {
        let screen = pair.screen()
        #expect(screen.title == "NO LINK" && screen.lines == ["BEVO has not answered."])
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
    ])
    func theStoppedScreen(reason: StopReason, name: String, you: Bool, count: Int, lines: [String]) {
        pair.bevo.stopCar(reason, by: name)
        pair.bevo.stoppedByYou = you
        pair.bevo.stopCount = UInt8(count)
        pair.run(200)
        let screen = pair.screen()
        #expect(screen.title == "STOPPED" && screen.look == .stopped && screen.lines == lines)
        #expect(screen.action == .arm(epoch: pair.bevo.epoch))
    }

    @Test func aStoppedCarThatStillDrivesIsAWarning() {
        pair.go()
        pair.bevo.mission = .driving
        pair.run(100)
        let mission = { self.pair.screen().values.first { $0.name == "MISSION" } }
        #expect(mission()?.isBad == false)
        pair.phone.pressStop(at: pair.now)
        pair.run(100)
        #expect(pair.screen().title == "STOPPED" && mission()?.isBad == true)
        pair.bevo.mission = .finished
        pair.run(100)
        #expect(mission()?.isBad == false)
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
        #expect(pair.screen().action == .wait("GO WAITS FOR MISSION READY"))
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
        pair.bevo.state = .armed  // by another phone
        pair.bevo.epoch += 1
        pair.run(100)
        #expect(pair.screen().title == "ARMED" && pair.screen().alert == nil)
    }

    @Test func itSaysWhoHoldsTheCar() {
        pair.bevo.state = .armed
        pair.run(100)
        #expect(pair.screen().lines == ["ANOTHER PHONE HAS CONTROL"])
        #expect(pair.screen().action == .none && !pair.screen().holdsCar)
        #expect(pair.screen().isArmed && !pair.screen(after: 400).isArmed)
        pair.bevo.active = true  // this phone held it before the app restarted
        pair.run(100)
        #expect(pair.screen().lines == ["THIS PHONE GAVE UP CONTROL"])
    }

    @Test func thePhoneStaysAwakeWhileTheCarCanMove() {
        pair.run(200)
        #expect(!pair.screen().keepsAwake)
        pair.bevo.state = .go  // held by another phone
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
