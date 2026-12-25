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
        pair.bevo.fault = 3
        pair.arm()
        pair.bevo.relay = .closed
        pair.run(50)
        let screen = pair.screen(after: 300)
        #expect(screen.title == "Armed" && screen.look == .armed)
        #expect(screen.line == "This phone has control.")
        #expect(screen.values.map(\.name) == ["Mission", "Relay"])
        #expect(screen.values.map(\.text) == ["Ready", "Closed"])
        #expect(screen.fault == Screen.Fault("The LiDAR sends no data", "LIDAR_STALE"))
        #expect(screen.link.map(\.text) == ["62 ms", "12 ms", "LIDAR_STALE"])
        #expect(screen.stopReady && screen.stopNote == "Connected to Orion" && !screen.stopNoteIsBad)
    }

    @Test func anOldStatusShowsNoLink() {
        pair.bevo.fault = 3
        pair.arm()
        let screen = pair.screen(after: 301)
        #expect(screen.title == "No link" && screen.look == .noLink)
        #expect(screen.line == "Last seen armed, 1\u{A0}s ago.")
        #expect(!screen.stopReady && screen.stopNote == "May not reach Orion" && screen.stopNoteIsBad)
        #expect(screen.values.map(\.text) == ["Unknown", "Unknown"], "an old value looks like a fact")
        #expect(screen.fault == nil && screen.link.isEmpty)
    }

    /// The last state, and what to do when nobody can see the car.
    @Test func withoutALinkItSaysWhatItLastSaw() {
        func check(_ line: String, _ note: Screen.Message, sourceLocation: SourceLocation = #_sourceLocation) {
            let screen = pair.screen(after: 2400)
            #expect(screen.line == "Last seen \(line), 3\u{A0}s ago.", sourceLocation: sourceLocation)
            #expect(screen.note == note, sourceLocation: sourceLocation)
        }
        let quiet = Screen.Message("STOP may not get through.", "If the car moves, stop it another way.")
        let loud = Screen.Message("Stop the car another way.", "STOP may not get through.", isLoud: true)
        let press = Screen.Message("Stop the car another way.", "Press STOP too. It may not get through.",
                                   isLoud: true)
        pair.bevo.mission = .emergency
        pair.run(200)
        check("with Stop on", quiet)
        pair.bevo.relay = .closed
        pair.run(50)
        check("stopping", loud)
        for (state, mission, words) in [(CarState.armed, Mission.ready, "armed"), (.go, .ready, "in Go"),
                                        (.go, .driving, "driving"), (.go, .finished, "finished"),
                                        (.go, .emergency, "in emergency")] {
            pair.bevo.hold(state, by: "sam")
            pair.bevo.mission = mission
            pair.run(50)
            check(words, press)
        }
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
        #expect(pair.screen().line == "Last seen armed, 100\u{A0}s ago.")
    }

    // MARK: - A link that comes back

    /// On a bad link, the screen would change several times in each second.
    @Test func afterABreakTheStateWaitsForOneSecond() {
        pair.arm()
        #expect(pair.screen(after: 300).title == "Armed")
        #expect(pair.screen(after: 301).title == "No link", "the bad news does not wait")
        pair.breakLink()
        #expect(pair.phone.isLive(at: pair.now) && pair.screen().title == "No link")
        pair.run(950)
        #expect(pair.screen(after: 49).title == "No link")
        #expect(pair.screen(after: 50).title == "Armed")
        pair.run(2000)
        #expect(pair.screen(after: 300).title == "Armed" && pair.screen(after: 301).title == "No link")
    }

    @Test func aNewBreakStartsTheSecondAgain() {
        pair.run(200)
        pair.breakLink()
        for _ in 0..<5 {
            pair.run(400)
            #expect(pair.screen().title == "No link")
            pair.breakLink(350)
        }
        // A hole that is shorter than the age limit is no break.
        pair.isLinked = false
        pair.run(200)
        pair.isLinked = true
        pair.run(750)
        #expect(pair.screen().title == "No link")
        pair.run(50)
        #expect(pair.screen().title == "Stop is on")
    }

    /// The first answer shows at once, also after a long wait and also if it is a slow one.
    @Test(arguments: [false, true])
    func theFirstLinkDoesNotWait(isSlow: Bool) throws {
        pair.isLinked = false
        pair.run(5000)
        if isSlow {
            let reply = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
            pair.phone.receive(reply.bytes, at: pair.now + .ms(400))
            pair.ms += 400
            #expect(pair.screen().title == "No link")
        }
        pair.isLinked = true
        pair.exchange()
        #expect(pair.screen().title == "Stop is on" && pair.screen().stopReady)
    }

    /// In this second, no part of the screen says that there is a link, and the words are the
    /// ones of the break. So nothing changes on the screen while the link comes and goes.
    @Test(arguments: [CarState.stopped, .armed, .go], Mission.allCases)
    func theWholeScreenWaitsTogether(state: CarState, mission: Mission) {
        pair.run(200)
        if state != .stopped { pair.bevo.hold(state, by: "sam") }
        pair.bevo.mission = mission
        pair.bevo.fault = 3
        pair.run(200)
        let live = pair.screen()
        #expect(live.look != .noLink && live.stopReady && !live.link.isEmpty)
        let inTheBreak = pair.screen(after: 350)
        pair.breakLink()
        for _ in 0..<20 {
            #expect(pair.screen() == inTheBreak)
            pair.run(50)
        }
        let screen = inTheBreak
        #expect(screen.look == .noLink && !screen.stopReady && screen.stopNoteIsBad)
        #expect(screen.stopNote == "May not reach Orion" && screen.line.hasPrefix("Last seen "))
        #expect(screen.values.map(\.text) == ["Unknown", "Unknown"])
        #expect(screen.fault == nil && screen.link.isEmpty && screen.hint == nil && !screen.isArmed)
        #expect(screen.note != nil, "there is no slider and no Go")
        // A car that can move is loud, so the wait hides no danger.
        #expect(screen.note?.isLoud == (state != .stopped || mission == .driving))
        #expect(pair.screen().title == live.title && pair.screen().action != screen.action)
    }

    /// The phone does its work in this second. Only the screen waits.
    @Test func thePhoneHoldsTheCarWhileTheScreenWaits() {
        pair.go()
        pair.breakLink()
        #expect(pair.run(500).allSatisfy { $0.kind == .heartbeat })
        #expect(pair.screen().title == "No link" && pair.screen().holdsCar && pair.screen().isArmed)
        pair.bevo.stopCar(.linkLost, by: "ana")
        #expect(pair.run(50).allSatisfy { $0.kind == .heartbeat })
        #expect(pair.exchange().kind == .hello)
        #expect(pair.screen().title == "No link")
        #expect(pair.screen().line == "Last seen with Stop on, 1\u{A0}s ago.")
    }

    /// A press of STOP shows at once, and so does its answer.
    @Test func aStopDoesNotWait() {
        pair.go()
        pair.breakLink()
        pair.run(300)
        #expect(pair.screen().title == "No link")
        pair.phone.pressStop(at: pair.now)
        #expect(pair.screen().title == "Stop sent" && pair.screen().note == Screen.Message(
            "Watch the car.", "This phone repeats STOP until Orion answers."))
        #expect(pair.exchange().kind == .stop)
        #expect(pair.screen().title == "Stopped" && pair.screen().stopNote == "Stop received")
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch) && pair.screen().stopReady)
    }

    /// The answer can end a break, and it can be too old for the screen.
    @Test(arguments: [false, true])
    func theAnswerToAStopEndsTheWait(isSlow: Bool) throws {
        pair.go()
        pair.isLinked = false
        pair.run(1000)
        pair.phone.pressStop(at: pair.now)
        pair.run(500)
        if isSlow {
            let reply = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
            pair.phone.receive(reply.bytes, at: pair.now + .ms(400))
            pair.ms += 400
            #expect(pair.phone.mode == .idle && pair.screen().title == "No link")
        }
        pair.isLinked = true
        pair.exchange()
        #expect(pair.screen().title == "Stopped" && pair.screen().stopNote == "Stop received")
        // The next break is a new one.
        pair.breakLink()
        #expect(pair.screen().title == "No link")
    }

    // MARK: - BEVO has stopped the feed

    static let feedIsOver = Screen.Message(
        "Stop the car another way.",
        "Press STOP too. Orion should stop by itself, but this phone cannot see it.", isLoud: true)
    static let feedIsOverAfterStop = Screen.Message(
        "Stop the car another way.", "Orion should stop by itself, but this phone cannot see it.",
        isLoud: true)

    @Test func theActivePhoneKnowsWhenTheFeedIsOver() throws {
        pair.arm()
        let reply = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
        pair.phone.receive(reply.bytes, at: pair.now + .ms(100))
        // The challenge arrived 100 ms after the question left, so it is younger.
        #expect(pair.screen(after: 400).title == "No link")
        #expect(pair.screen(after: 400).note?.detail
            == "Press STOP too. It may not get through.")
        #expect(pair.screen(after: 401).note == Self.feedIsOver)
    }

    /// Another phone can hold the car, and then BEVO still feeds.
    @Test func aPhoneThatIsNotActiveNeverSaysThatTheFeedIsOver() {
        pair.run(200)
        #expect(pair.screen(after: 5000).note != Self.feedIsOver)
        pair.slideArm()
        pair.isLinked = false
        pair.run(1000)
        #expect(pair.phone.mode == .arming && pair.screen().title == "No link")
        #expect(![Self.feedIsOver, Self.feedIsOverAfterStop].contains(pair.screen().note))
        pair.bevo.hold(.go, by: "sam")
        pair.isLinked = true
        pair.run(2000)
        pair.phone.pressStop(at: pair.now)
        #expect(![Self.feedIsOver, Self.feedIsOverAfterStop].contains(pair.screen(after: 5000).note))
    }

    @Test func noScreenSaysThatTheCarStandsStill() {
        pair.go()
        for wait in [0, 400, 60_000] {
            let screen = pair.screen(after: wait)
            let text = [screen.title, screen.line, screen.note?.title ?? "", screen.note?.detail ?? "",
                        screen.stopNote].joined(separator: " ").lowercased()
            for word in ["stopped", "still.", "stands", "safe"] {
                #expect(!text.contains(word), "\(text)")
            }
        }
    }

    // MARK: - Stop

    @Test func aStopIsNotConfirmedUntilBevoSaysSo() {
        pair.go()
        pair.isLinked = false
        pair.phone.pressStop(at: pair.now)
        pair.exchange()
        #expect(pair.screen().title == "Stop sent" && pair.screen().look == .unconfirmed)
        #expect(pair.screen().line == "Orion has not confirmed it.")
        #expect(pair.screen().stopNote == "Not confirmed" && pair.screen().stopNoteIsBad)
        #expect(pair.screen().values.map(\.text) == ["Ready", "Unknown"])
        #expect(pair.screen().note == Screen.Message(
            "Watch the car.", "This phone repeats STOP until Orion answers."))
        let late = pair.screen(after: 400)
        #expect(late.title == "Stop sent" && late.note == Self.feedIsOverAfterStop)
        #expect(pair.screen(after: 999).note == Self.feedIsOverAfterStop)
        #expect(pair.screen(after: 1000).note == Self.warning)
        pair.isLinked = true
        pair.run(20)
        #expect(pair.screen().title == "Stopped" && pair.screen().line == "You pressed STOP.")
        #expect(pair.screen().stopNote == "Stop received" && !pair.screen().stopNoteIsBad)
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
        #expect(pair.screen(after: 400).stopNote == "May not reach Orion", "it needs a link")
    }

    /// With a link, BEVO has 1 s to confirm before the screen warns.
    @Test func aSlowConfirmationWarnsAfterOneSecond() {
        pair.go()
        pair.phone.pressStop(at: pair.now)
        #expect(pair.screen().note?.isLoud == false)
        #expect(pair.screen(after: 200).note?.isLoud == false)
        #expect(pair.screen(after: 1000).note == Self.warning)
    }

    @Test func aStopThatCannotLeaveIsNotCalledSent() {
        pair.phone.pressStop(at: pair.now)
        let screen = pair.screen(sendError: "No address for Orion", sent: false)
        #expect(screen.title == "Not sent" && screen.stopNote == "STOP did not leave this phone")
        #expect(screen.line == "No address for Orion." && screen.stopNoteIsBad)
        #expect(screen.note == Self.warning, "BEVO cannot have it, so do not wait 1 s")
        #expect(pair.screen(sent: true).note?.isLoud == false)
        #expect(pair.screen(sent: false).line == "This phone tries again.")
    }

    @Test func aPhoneThatCannotSendSaysWhyBeforeAnybodyPresses() {
        var screen = pair.screen(sendError: "No address for Orion")
        #expect(screen.title == "No link" && screen.line == "No address for Orion.")
        #expect(screen.stopNote == "This phone cannot send a STOP")
        #expect(screen.note?.title == "Enter the address of Orion.")
        screen = pair.screen(sendError: "This phone has no key")
        #expect(screen.line == "This phone has no key." && screen.note == Screen.Message(
            "Stop the car another way.", "Start the app again.", isLoud: true))
        pair.arm()
        screen = pair.screen(after: 1000, sendError: "Network is down")
        #expect(screen.line == "Network is down. Last seen armed, 1\u{A0}s ago.")
        #expect(screen.note == Screen.Message(
            "Stop the car another way.", "Check the network of this phone.", isLoud: true))
    }

    @Test func beforeTheFirstAnswerItShowsNoLinkAndStopIsNotReady() {
        let screen = pair.screen()
        #expect(screen.title == "No link" && screen.line == "Orion has not answered yet.")
        #expect(screen.note?.title == "Check the address and the key.")
        #expect(!screen.stopReady && screen.stopNoteIsBad)
    }

    // MARK: - Why the car stopped, and who did it

    @Test(arguments: [
        (StopReason.stop, "sam", false, 1, "sam pressed STOP."),
        (.stop, "ana", true, 1, "You pressed STOP."),
        (.stop, "sam", false, 2, "sam and 1 more phone pressed STOP."),
        (.stop, "sam", false, 3, "sam and 2 more phones pressed STOP."),
        (.stop, "ana", true, 3, "You and 2 more phones pressed STOP."),
        (.linkLost, "ana", true, 0, "The link was lost. It is back now."),
        (.linkLost, "sam", false, 0, "sam lost the link."),
        (.released, "ana", true, 0, "Your phone gave up control."),
        (.released, "sam", false, 0, "sam's phone gave up control."),
        (.boot, "", false, 0, "The computer on Orion restarted."),
        (.boot, "sam", false, 1, "The computer on Orion restarted. sam also pressed STOP."),
        (.boot, "a-long-name-1234", false, 3, "Orion restarted. a-long-name-1234 and 2 more also pressed STOP."),
        (.clock, "", false, 0, "Orion had a clock error."),
        (.clock, "sam", false, 1, "Orion had a clock error. sam also pressed STOP."),
        (.clock, "sam", false, 3, "Orion had a clock error. sam and 2 more also pressed STOP."),
        (.noGo, "", false, 0, "Orion drove without a Go from a phone."),
        (.relayOpened, "", false, 0, "The relay opened."),
        (.goUnused, "", false, 0, "Orion did not start in time."),
    ])
    func theStoppedScreen(reason: StopReason, name: String, you: Bool, count: Int, line: String) {
        pair.bevo.mission = .emergency
        pair.bevo.stopCar(reason, by: name)
        pair.bevo.stateByYou = you
        pair.bevo.stopCount = UInt8(count)
        pair.run(200)
        let screen = pair.screen()
        #expect(screen.title == "Stopped" && screen.look == .stopped && screen.line == line)
        #expect(screen.action == .arm(epoch: pair.bevo.epoch))
        #expect(screen.hint == "Reset Orion before you arm.")
        #expect(screen.values.map(\.isBad) == [true, false])
        // The same reason, and a car that does not show the Stop.
        pair.bevo.relay = .closed
        pair.run(50)
        // Two lines have no space for the other phones too, and the operator knows the own press.
        let why = switch reason {
        case .boot: "The computer on Orion restarted. "
        case .clock: "Orion had a clock error. "
        case .stop where you && count == 1: ""
        default: line + " "
        }
        #expect(pair.screen().line == (reason == .relayOpened
            ? "The relay opened, then closed again." : why + "The relay is still closed."))
        #expect(pair.screen().title == "Stopping" && pair.screen().action == .note(Self.watch))
        #expect(pair.screen().hint == nil, "there is no slider")
    }

    /// A car that became silent after the Go can have started, and a late start is a drive.
    @Test func aGoThatStartedNoDrive() {
        pair.go()
        pair.bevo.mission = .unknown
        pair.bevo.relay = .unknown
        pair.run(5100)
        #expect(pair.screen().title == "Stop is on")
        #expect(pair.screen().line == "Orion reported no start in time. Look at the car.")
        pair.bevo.mission = .driving
        pair.run(50)
        #expect(pair.screen().title == "Stopping" && pair.screen().look == .stopping)
        #expect(pair.screen().line == "Orion did not start in time, but now it reports driving.")
        pair.bevo.mission = .ready
        pair.run(50)
        #expect(pair.screen().title == "Stopped" && pair.screen().line == "Orion did not start in time.")
    }

    /// The line says what BEVO did, and the banner says why. No link was lost.
    @Test func aBlockShowsWhoGaveUpControlAndWhy() {
        pair.arm()
        pair.bevo.mission = .off
        pair.phone.setBlock(.notInFront, at: pair.now)
        pair.run(50)
        #expect(pair.screen().title == "Stopped" && pair.screen().line == "Your phone gave up control.")
        #expect(pair.screen().banner == Screen.Message("Your control ended.", "The app was not in front."))
    }

    // MARK: - The headline after a Stop

    static let warning = Screen.Message("Stop the car another way.", "The car may still move.",
                                        isLoud: true)
    static let watch = Screen.Message("Watch the car.", "If it keeps going, stop it another way.")

    /// `STOPPED` is the state of BEVO, and a person reads it as "the car stands still".
    @Test(arguments: [
        (Mission.driving, Relay.unknown, "Mission"), (.emergency, .closed, "Relay"),
        (.unknown, .closed, "Relay"), (.driving, .open, "Mission"),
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
        #expect(screen.title == "Stopping" && screen.look == .stopping && screen.keepsAwake)
        #expect(screen.line == (mission == .driving
            ? "Orion still reports driving." : "The relay is still closed."))
        #expect(screen.stopNote == "Stop received" && screen.action == .note(Self.watch))
        #expect(screen.values.first { $0.name == bad }?.isBad == true)
        #expect(!pair.slideArm())

        // The Stop was confirmed at 0 ms of these 1000 ms, and the car had its time.
        pair.run(960)
        #expect(pair.screen().note == Self.watch)
        pair.run(40)
        #expect(pair.screen().note == Self.warning && pair.screen().stopNote == "Stop received")
        // A second Stop does not give the car a new second.
        pair.phone.pressStop(at: pair.now)
        pair.run(20)
        #expect(pair.phone.mode == .idle && pair.screen().note == Self.warning)

        (pair.bevo.mission, pair.bevo.relay) = (.emergency, .open)
        pair.run(50)
        #expect(pair.screen().title == "Stopped")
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
        #expect(pair.screen().title == "Stopping" && pair.screen().note == Self.watch)
    }

    /// This is the car until its reports exist. BEVO knows nothing about it.
    @Test func whenNobodyMeasuredTheCarItSaysOnlyThatStopIsOn() {
        pair.bevo.stopCar(.stop, by: "sam")
        pair.run(200)
        #expect(pair.screen().title == "Stop is on" && pair.screen().look == .stopped)
        #expect(pair.screen().line == "sam pressed STOP. Orion does not report. Look at the car.")
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
        #expect(pair.screen().hint == "Look at Orion before you arm.")
        pair.bevo.relay = .open
        pair.run(50)
        #expect(pair.screen().title == "Stopped" && pair.screen().line == "sam pressed STOP.")
        #expect(pair.screen().hint == nil)
        #expect(pair.screen().values.map(\.isBad) == [false, false])
    }

    /// The long texts leave out words, but never who pressed and never what to do.
    @Test func aLongReasonStillSaysToLookAtTheCar() {
        for (reason, count, line) in [
            (StopReason.boot, 0, "The computer on Orion restarted. Look at the car."),
            (.stop, 1, "a-long-name-1234 pressed STOP. Look at the car."),
            (.stop, 3, "a-long-name-1234 and 2 more phones pressed STOP. Look at the car."),
            (.released, 0, "a-long-name-1234's phone gave up control. Look at the car."),
        ] {
            pair.bevo.stopCar(reason, by: "a-long-name-1234")
            pair.bevo.stopCount = UInt8(count)
            pair.run(200)
            #expect(pair.screen().title == "Stop is on" && pair.screen().line == line)
        }
    }

    // MARK: - What the operator can do

    /// The mission manager leaves FINISHED only after a reset, or for EMERGENCY when the Stop
    /// reaches it. BEVO accepts an Arm in FINISHED, but the car could not start.
    @Test func aFinishedRunOffersNoArm() {
        pair.go()
        pair.bevo.mission = .finished
        pair.run(50)
        #expect(pair.screen().title == "Finished" && pair.screen().note?.title == "Press STOP.")
        pair.phone.pressStop(at: pair.now)
        pair.bevo.relay = .open
        pair.run(200)
        #expect(pair.phone.canArm(at: pair.now), "BEVO accepts it")
        #expect(pair.screen().title == "Stopped" && pair.screen().hint == nil)
        #expect(pair.screen().note == Screen.Message("You cannot arm yet.",
                                                     "Reset Orion and select its mission first."))
        pair.bevo.mission = .off
        pair.run(50)
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
    }

    /// A car that needs no reset gets no hint, and a screen with no slider also not.
    @Test func theHintIsOnlyForAnArmThatNeedsMore() {
        for mission in [Mission.off, .ready] {
            pair.bevo.mission = mission
            pair.run(200)
            #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch) && pair.screen().hint == nil)
        }
        pair.bevo.mission = .emergency
        pair.run(50)
        #expect(pair.screen().hint == "Reset Orion before you arm.")
        pair.bevo.canArm = false
        pair.run(50)
        #expect(pair.screen().hint == nil)
        pair.bevo.canArm = true
        pair.arm()
        #expect(pair.screen().title == "Emergency" && pair.screen().hint == nil)
    }

    /// One reason, and the right one. A car that drives has its own screen.
    @Test func itSaysWhyTheOperatorCannotArm() {
        func why() -> String? {
            pair.run(50)
            #expect(pair.screen().note?.title == "You cannot arm yet.")
            return pair.screen().note?.detail
        }
        let link = "The link must be steady for 2 s first."
        pair.bevo.canArm = false
        pair.run(200)
        #expect(why() == link, "BEVO never had a report of the mission")
        pair.bevo.mission = .emergency
        #expect(why() == link)
        pair.bevo.mission = .driving
        pair.run(50)
        #expect(pair.screen().title == "Stopping")
        pair.bevo.mission = .unknown  // BEVO still counts the last report
        #expect(why() == "At its last report, Orion was driving. It must report again.")
        pair.phone.setBlock(.notInFront, at: pair.now)
        #expect(why() == "This app is not in front.")
        pair.phone.setBlock(nil, at: pair.now)
        pair.bevo.mission = .off
        #expect(why() == link)
        // After a clock error, BEVO only waits for a steady link.
        pair.bevo.stopCar(.clock)
        #expect(why() == link)
        pair.bevo.canArm = true
        pair.run(50)
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
    }

    @Test func eachScreenOffersOneAction() {
        pair.bevo.canArm = false
        pair.run(100)
        #expect(pair.screen().note?.title == "You cannot arm yet.")
        pair.phone.setBlock(.onCall, at: pair.now)
        #expect(pair.screen().note?.title == "End the call to arm.")
        pair.phone.setBlock(nil, at: pair.now)
        pair.bevo.canArm = true
        pair.run(100)
        #expect(pair.screen().action == .arm(epoch: pair.bevo.epoch))
        pair.slideArm()
        #expect(pair.screen().note?.title == "Waiting for Orion to arm.")
        pair.run(50)
        #expect(pair.screen().note?.title == "Waiting for Orion to be ready." && !pair.pressGo())
        pair.bevo.mission = .ready
        pair.exchange()
        #expect(pair.screen().action == .goIn(seconds: 5))
        pair.run(5000)
        #expect(pair.screen().action == .go(epoch: pair.bevo.epoch))
        pair.pressGo()
        #expect(pair.screen().note?.title == "Waiting for Orion to start.")
        pair.run(50)
        #expect(pair.screen().title == "Go" && pair.screen().look == .go)
        #expect(pair.screen().note?.title == "Orion can drive off now.")
        pair.phone.pressStop(at: pair.now)
        #expect(pair.screen().note?.title == "Watch the car.")
    }

    /// The time that is left, rounded up. 0 is the Go itself.
    @Test func itCountsTheSecondsToTheGo() {
        pair.arm()
        pair.bevo.mission = .ready
        pair.exchange()
        let start = pair.ms
        for (ms, seconds) in [(0, 5), (1, 5), (999, 5), (1000, 4), (2001, 3), (4000, 1), (4999, 1)] {
            pair.run(start + ms - pair.ms)
            #expect(pair.screen().action == .goIn(seconds: seconds), "after \(ms) ms")
            #expect(pair.screen().title == "Armed" && pair.screen().line == "This phone has control.")
        }
        #expect(pair.screen(after: 1).action == .go(epoch: pair.bevo.epoch))
        // Without a link, the screen counts nothing.
        #expect(pair.screen(after: 400).title == "No link" && pair.screen(after: 400).note != nil)
        // More than time is missing.
        pair.bevo.relay = .open
        pair.run(50)
        #expect(pair.screen().note?.title == "Waiting for the relay to close.")
        pair.bevo.relay = .unknown
        pair.bevo.mission = .off
        pair.run(50)
        #expect(pair.screen().note == Screen.Message(
            "Waiting for Orion to be ready.", "You can start it 5 s after the mission is Ready."))
    }

    /// The car cannot follow a Go with an open relay. Until BEVO reads the relay, it is
    /// unknown, and then the operator can still start the car.
    @Test(arguments: [(Relay.unknown, true), (.open, false), (.closed, true)])
    func goNeedsARelayThatIsNotOpen(relay: Relay, isOffered: Bool) {
        pair.bevo.mission = .ready
        pair.arm()
        pair.run(6000)
        pair.bevo.relay = relay
        pair.run(50)
        #expect(pair.screen().values[1].isBad == !isOffered)
        if isOffered {
            #expect(pair.screen().action == .go(epoch: pair.bevo.epoch))
        } else {
            #expect(pair.screen().note?.title == "Waiting for the relay to close.")
        }
    }

    /// The state stays GO until a Stop, so the words come from the mission.
    @Test(arguments: [
        (Mission.ready, "Go", Screen.Look.go, "Waiting for Orion to drive.", "Orion can drive off now."),
        (.driving, "Driving", .go, "This phone has control.", "Keep this app open."),
        (.unknown, "Go", .go, "Orion does not report. Look at the car.", "Keep this app open."),
        (.finished, "Finished", .finished, "Orion reports the end of the run.",
         "Press STOP."),
    ])
    func afterAGo(mission: Mission, title: String, look: Screen.Look, line: String, note: String) {
        pair.go()
        pair.bevo.mission = mission
        pair.run(50)
        let screen = pair.screen()
        #expect(screen.title == title && screen.look == look && screen.line == line)
        #expect(screen.note?.title == note && screen.holdsCar)
        #expect(mission != .finished
                || screen.note?.detail == "Orion can still move until you do. "
                + "It needs a reset before the next run.")
    }

    @Test func anEmergencyIsNeverArmedOrDriving() {
        pair.go()
        pair.bevo.mission = .emergency
        pair.bevo.fault = 3
        pair.run(50)
        var screen = pair.screen()
        #expect(screen.title == "Emergency" && screen.look == .emergency && screen.values[0].isBad)
        #expect(screen.line == "The LiDAR sends no data. Fault\u{A0}LIDAR_STALE." && screen.fault == nil)
        #expect(screen.note == Screen.Message("Press STOP.", "Orion needs a reset before the next run."))
        pair.bevo.hold(.armed, by: "sam")
        pair.bevo.fault = 0
        pair.run(50)
        screen = pair.screen()
        #expect(screen.look == .emergency && !screen.holdsCar)
        #expect(screen.line == "Orion reports an emergency, but no fault.")
        #expect(screen.note?.detail == "sam has control. Orion needs a reset before the next run.")
    }

    @Test func theReceivedStopLeavesTheScreenWhenTheStateChanges() {
        pair.phone.pressStop(at: pair.now)
        pair.run(100)
        #expect(pair.screen().stopNote == "Stop received")
        pair.bevo.hold(.armed, by: "sam")
        pair.run(100)
        #expect(pair.screen().title == "Armed" && pair.screen().stopNote == "Connected to Orion")
    }

    @Test func itSaysWhoHoldsTheCar() {
        pair.bevo.hold(.armed, by: "sam")
        pair.run(100)
        #expect(pair.screen().line == "sam has control." && !pair.screen().holdsCar)
        #expect(pair.screen().note == Screen.Message(
            "Watch the car.", "Another phone can start it. You can press STOP at any time."))
        #expect(pair.screen().isArmed && !pair.screen(after: 400).isArmed)
        pair.bevo.mission = .driving
        pair.run(50)
        #expect(pair.screen().values[0].isBad, "it drives before a Go")
        pair.bevo.hold(.go, by: "sam")
        pair.run(50)
        #expect(pair.screen().title == "Driving" && pair.screen().line == "sam has control.")
        #expect(pair.screen().values[0].isBad == false)
        pair.bevo.active = true  // this phone held it before the app restarted
        pair.run(100)
        #expect(pair.screen().line == "This phone gave up control.")
        #expect(pair.screen().note?.detail == "Orion should stop soon. If it does not, press STOP.")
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
        #expect(pair.screen().banner?.title == "Orion did not arm.")
        pair.bevo.stopCar(.stop, by: "sam")
        pair.run(50)
        #expect(pair.screen().banner == nil)
    }

    @Test func everyRefusalSaysWhatToDo() throws {
        for refusal in Refusal.allCases where refusal != .none {
            let banner = try #require(Screen.banner(.refused(.go, refusal)))
            #expect(banner.title == "Orion did not start." && !banner.detail.isEmpty)
        }
        #expect(Screen.banner(.refused(.arm, .relayClosed)) == Screen.Message(
            "Orion did not arm.", "The relay is still closed. Look at the car."))
        #expect(Screen.banner(.refused(.go, .relayOpen)) == Screen.Message(
            "Orion did not start.", "The relay is still open. Wait, then try again."))
        #expect(Screen.banner(.refused(.go, .notReady)) == Screen.Message(
            "Orion did not start.", "The mission was not Ready for 5 s."))
    }

    /// BEVO can have the Go. Only its answer is missing.
    @Test func aMissingAnswerIsNotCalledARefusal() throws {
        let banner = try #require(Screen.banner(.noAnswer(.go)))
        #expect(banner == Screen.Message(
            "Orion did not answer.", "Your Go ended after 2 s. Look at the car."))
    }

    // MARK: - Words

    @Test func theFaultNamesAreTheOnesOfLhrSafety() throws {
        let header = try Repo.text(
            Repo.safety.appending(path: "include/lhr_safety/monitors.hpp"))
        let list = try #require(header.firstMatch(of: /kFaultNames = \{([^}]*)\}/)).1
        #expect(list.matches(of: /"([A-Z_]+)"/).map { String($0.1) } == Screen.faults.map(\.0))
        #expect(Screen.faultName(255) == "UNKNOWN" && Screen.fault(255) == nil && Screen.fault(0) == nil)
        #expect(Screen.fault(200)?.sentence == "Orion reports an unknown fault. Fault\u{A0}200.")
        #expect(Screen.faults.dropFirst().allSatisfy { !$0.1.isEmpty })
    }

    /// iOS does not open the app after the end of its build.
    @Test(arguments: [
        (48.1, nil), (48, "App ends Sat"), (24, "App ends Fri"), (12.1, "App ends Fri"),
        (11.9, "App ends today"), (0.1, "App ends today"), (0, "Update the app"), (-100, "Update the app"),
    ])
    func theMainScreenWarns2DaysBeforeTheEndOfTheBuild(hours: Double, text: String?) {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .gmt
        calendar.locale = Locale(identifier: "de_DE")
        let noon = Date(timeIntervalSince1970: 1_798_113_600)  // Thursday, 2026-12-24 12:00
        #expect(Screen.appEnds(noon + hours * 3600, now: noon, calendar: calendar) == text)
    }

    /// An old state never looks newer than it is.
    @Test func durations() {
        #expect(Screen.duration(.ms(301)) == "1\u{A0}s")
        #expect(Screen.duration(.ms(42_000)) == "42\u{A0}s" && Screen.duration(.ms(42_001)) == "43\u{A0}s")
        #expect(Screen.duration(.ms(600_000)) == "10\u{A0}min")
        #expect(Screen.duration(.ms(600_001)) == "11\u{A0}min")
    }
}

extension Screen {
    var note: Message? { if case .note(let note) = action { note } else { nil } }
}
