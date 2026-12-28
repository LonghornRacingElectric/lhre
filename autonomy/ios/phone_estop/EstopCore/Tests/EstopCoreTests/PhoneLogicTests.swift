import EstopCore
import Foundation
import Testing

/// What the phone sends: the first table of "What the app must do" and its list.
struct PhoneLogicTests {
    let pair = Pair()

    @Test func anOpenAppSendsHelloAt20Hz() {
        let first = pair.exchange()
        #expect(first.kind == .hello && first.challenge == Wire.noChallenge && first.holdMs == 0)
        let packets = pair.run(1000)
        #expect(packets.count == 20)
        #expect(packets.allSatisfy { $0.kind == .hello && $0.epoch == 0 && $0.action == 0 })
        #expect(packets.map(\.phoneMs) == (1...20).map { $0 * 50 })
        #expect(packets.map(\.seq) == Array(1...20))
        #expect(packets.allSatisfy { $0.holdMs == 50 && $0.session == 77 })
    }

    @Test func aLateTimerDoesNotLowerTheRate() {
        pair.run(1000)
        let before = pair.phone.due
        _ = try? pair.phone.nextPacket(at: before + .ms(9))
        #expect(pair.phone.due == before + .ms(50))
        // After a long freeze it sends one packet, not all the missing ones.
        _ = try? pair.phone.nextPacket(at: before + .ms(5000))
        #expect(pair.phone.due == before + .ms(5050))
    }

    @Test func eachPacketReturnsTheNewestChallenge() {
        pair.run(200)
        let newest = pair.phone.status!.challenge
        #expect(pair.exchange().challenge == newest)
        #expect(pair.exchange().challenge == newest + 1)
    }

    @Test func armThenHeartbeat() {
        pair.run(200)
        let epoch = pair.phone.status!.epoch
        #expect(pair.slideArm())
        let arm = pair.exchange()
        #expect(arm.kind == .arm && arm.epoch == epoch && arm.action == 1)
        #expect(pair.phone.mode == .holding)
        let packets = pair.run(500)
        #expect(packets.allSatisfy { $0.kind == .heartbeat && $0.epoch == 0 && $0.action == 1 })
        #expect(packets.count == 10)
    }

    @Test func armRepeatsWithTheEpochOfThePress() {
        pair.run(200)
        let epoch = pair.phone.status!.epoch
        #expect(pair.slideArm())
        pair.isLinked = false
        let packets = pair.run(1000)
        #expect(packets.allSatisfy { $0.kind == .arm && $0.epoch == epoch && $0.action == 1 })
        #expect(packets.count == 21)
    }

    @Test(arguments: [Kind.arm, .go])
    func aPressWithoutAnAnswerEndsAfter2Seconds(kind: Kind) {
        pair.bevo.maxAgeMs = 5000
        pair.bevo.mission = .ready
        if kind == .arm { pair.run(200); pair.slideArm() } else { pair.arm(); pair.waitForGo(); pair.pressGo() }
        pair.isLinked = false
        let kinds = pair.run(3000).map(\.kind)
        #expect(kinds.count { $0 == kind } == 41)
        #expect(Set(kinds.dropFirst(41)) == [kind == .arm ? .hello : .heartbeat])
        #expect(pair.phone.notice == .noAnswer(kind))
    }

    @Test(arguments: Refusal.allCases.filter { $0 != .none })
    func aRefusalEndsTheArm(refusal: Refusal) {
        pair.run(200)
        pair.bevo.refuseWith = refusal
        pair.slideArm()
        pair.exchange()
        #expect(pair.phone.mode == .idle)
        #expect(pair.phone.notice == .refused(.arm, refusal))
        #expect(pair.exchange().kind == .hello)
    }

    @Test func aRefusedGoKeepsTheHold() {
        pair.bevo.mission = .ready
        pair.arm()
        pair.waitForGo()
        #expect(pair.pressGo())
        pair.bevo.mission = .off  // the news is on its way
        #expect(pair.exchange().kind == .go)
        #expect(pair.phone.notice == .refused(.go, .notReady))
        #expect(pair.exchange().kind == .heartbeat)
    }

    @Test func goThenHeartbeat() {
        pair.bevo.mission = .ready
        pair.arm()
        pair.waitForGo()
        let epoch = pair.phone.status!.epoch
        #expect(pair.pressGo())
        let go = pair.exchange()
        #expect(go.kind == .go && go.epoch == epoch && go.action == 2)
        #expect(pair.phone.status?.state == .go)
        #expect(pair.exchange().kind == .heartbeat)
    }

    @Test func aStopIsABurstAndThenGoesOn() {
        pair.arm()
        pair.isLinked = false
        let start = pair.ms
        pair.phone.pressStop(at: pair.now)
        let packets = pair.run(1000)
        #expect(packets.allSatisfy { $0.kind == .stop && $0.action == 2 && $0.epoch == 0 })
        #expect(packets.prefix(12).map { Int($0.phoneMs) - start }
                == [0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 230, 280])
        #expect(pair.phone.mode == .stopping)
        pair.isLinked = true
        pair.run(100)
        #expect(pair.phone.mode == .idle)
        #expect(pair.phone.notice == .stopConfirmed(afterMs: 1030))
        #expect(pair.exchange().kind == .hello)
    }

    @Test func aPressDoesNotWaitForTheNextPeriod() {
        pair.arm()
        pair.ms += 7
        pair.phone.pressStop(at: pair.now)
        #expect(pair.phone.due == pair.now)
    }

    @Test func stopWorksInEachModeAndWithNoStatus() {
        for prepare in [{ _ in }, { $0.run(200) }, { $0.arm() }, { $0.go() }] as [(Pair) -> Void] {
            let pair = Pair()
            prepare(pair)
            pair.phone.pressStop(at: pair.now)
            #expect(pair.exchange().kind == .stop)
            #expect(pair.bevo.state == .stopped && pair.bevo.reason == .stop)
        }
    }

    @Test func aStatusFromBeforeThePressDoesNotConfirmTheStop() throws {
        pair.run(300)  // the car is stopped already
        let late = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
        pair.phone.pressStop(at: pair.now)
        pair.phone.receive(late.bytes, at: pair.now)
        #expect(pair.phone.mode == .stopping)
    }

    @Test func onlyAStoppedStateConfirmsAStop() throws {
        pair.arm()
        pair.phone.pressStop(at: pair.now)
        var status = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
        status.state = .armed
        pair.phone.receive(status.bytes, at: pair.now)
        #expect(pair.phone.mode == .stopping)
    }

    @Test func aLateRefusalOfTheLastArmDoesNotEndTheNextOne() throws {
        pair.run(200)
        pair.bevo.refuseWith = .notSteady
        pair.slideArm()
        let first = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
        pair.ms += 50
        let second = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!
        pair.phone.receive(first.bytes, at: pair.now)
        #expect(pair.phone.mode == .idle)
        #expect(pair.slideArm())
        pair.phone.receive(second.bytes, at: pair.now)
        #expect(pair.phone.mode == .arming)
    }

    @Test(arguments: StopReason.allCases)
    func whenBevoStopsTheCarTheHoldEnds(reason: StopReason) {
        pair.go()
        pair.bevo.stopCar(reason, by: "sam")
        #expect(pair.exchange().kind == .heartbeat)
        #expect(pair.phone.mode == .idle)
        #expect(pair.run(1000).allSatisfy { $0.kind == .hello })
    }

    // MARK: - The epoch of the screen

    @Test func aPressOnAnOldScreenSendsNothing() {
        pair.run(200)
        let shown = pair.phone.status!.epoch
        pair.bevo.stopCar(.stop, by: "sam")
        pair.run(50)
        let started = pair.phone.slideArm(shownEpoch: shown, at: pair.now)
        #expect(!started)
        #expect(pair.phone.notice == .screenChanged)
        #expect(pair.run(200).allSatisfy { $0.kind == .hello })
    }

    @Test func aStopFromSomebodyElseEndsAnArmOnItsWay() {
        pair.run(200)
        pair.slideArm()
        pair.bevo.stopCar(.stop, by: "sam")
        #expect(pair.exchange().epoch == pair.bevo.epoch - 1)
        #expect(pair.phone.notice == .refused(.arm, .epoch))
        #expect(pair.bevo.state == .stopped)
    }

    // MARK: - When a press is not offered

    @Test func armAndGoNeedAFreshScreen() {
        #expect(!pair.slideArm() && !pair.pressGo())
        pair.run(200)
        pair.ms += 301
        #expect(!pair.slideArm())
        pair.bevo.mission = .ready
        pair.arm()
        pair.waitForGo()
        pair.ms += 301
        #expect(!pair.pressGo())
    }

    @Test func goNeedsAReadyCar() {
        for mission in Mission.allCases where mission != .driving {
            let pair = Pair()
            pair.bevo.mission = mission
            pair.arm()
            pair.run(6000)
            #expect(pair.pressGo() == (mission == .ready), "\(mission)")
        }
    }

    // MARK: - The 5 s in READY before a Go (DD.3.2)

    /// The first status with READY starts the time, and BEVO accepts the first Go after it.
    @Test func goNeedsACarThatIsReadyFor5Seconds() {
        pair.arm()
        pair.run(6000)
        pair.bevo.mission = .ready
        #expect(pair.phone.goWait(at: pair.now) == nil, "no status showed it yet")
        pair.exchange()
        let end = pair.now + .ms(5000), epoch = pair.phone.status!.epoch
        #expect(pair.phone.goWait(at: pair.now) == .ms(5000))
        pair.run(4999)
        #expect(pair.phone.goWait(at: end - 1) == 1 && !pair.pressGo())
        let early = pair.phone.pressGo(shownEpoch: epoch, at: end - 1)
        #expect(!early && pair.run(0).isEmpty && pair.phone.mode == .holding)
        pair.ms += 1
        #expect(pair.now == end && pair.pressGo())
        #expect(pair.exchange().kind == .go)
        #expect(pair.phone.status?.state == .go)
    }

    /// Nobody knows what the car did while no status showed READY.
    @Test(arguments: ["OFF", "UNKNOWN", "NO LINK", "a new start of the app"])
    func theTimeInReadyStartsAgain(after what: String) {
        pair.bevo.mission = .ready
        pair.arm()
        pair.run(4000)
        switch what {
        case "OFF": pair.bevo.mission = .off; pair.exchange()
        case "UNKNOWN": pair.bevo.mission = .unknown; pair.exchange()
        case "NO LINK": pair.isLinked = false; pair.run(400)
        default: pair.phone = PhoneLogic(signer: Pair.signer, session: 78, now: pair.now)
        }
        #expect(pair.phone.goWait(at: pair.now) == nil)
        pair.isLinked = true
        pair.bevo.mission = .ready
        pair.exchange()
        if pair.phone.mode == .idle {
            pair.phone.pressStop(at: pair.now)
            pair.arm()
            #expect(pair.phone.goWait(at: pair.now)! >= .ms(4700))
        } else {
            #expect(pair.phone.goWait(at: pair.now) == .ms(5000))
        }
    }

    /// The rule is about the car. A Stop and a new Arm change nothing in READY, and an open
    /// relay or a short hole in the link also not.
    @Test func theTimeInReadyGoesOn() {
        pair.bevo.mission = .ready
        pair.arm()
        pair.run(1000)
        pair.isLinked = false
        pair.run(200)
        pair.isLinked = true
        pair.bevo.relay = .open
        pair.run(1000)
        #expect(pair.phone.goWait(at: pair.now) == nil && !pair.pressGo())
        pair.bevo.relay = .closed
        pair.run(50)
        let wait = pair.phone.goWait(at: pair.now)!
        #expect(wait > .ms(2400) && wait < .ms(2800))
        pair.phone.pressStop(at: pair.now)
        pair.bevo.relay = .open
        pair.run(3000)
        pair.arm()
        pair.bevo.relay = .closed
        pair.run(50)
        #expect(pair.pressGo(), "the car was READY for more than 5 s")
        #expect(pair.exchange().kind == .go && pair.phone.status?.state == .go)
    }

    /// BEVO can see a break that no status showed. The app says so and offers Go again.
    @Test func bevoCanRefuseAGoForItsOwnTime() {
        pair.bevo.mission = .ready
        pair.arm()
        pair.waitForGo()
        pair.bevo.mission = .off
        pair.bevo.mission = .ready
        #expect(pair.pressGo())
        pair.exchange()
        #expect(pair.phone.mode == .holding && pair.phone.notice == .refused(.go, .notReady))
        #expect(pair.phone.canGo(at: pair.now))
        pair.run(5000)
        #expect(pair.pressGo())
        pair.exchange()
        #expect(pair.phone.status?.state == .go)
    }

    /// The Orin can lose the Go. A drive ends the limit, also a long one.
    @Test func aGoThatStartsNoDriveEndsTheHold() {
        pair.go()
        pair.run(4900)
        #expect(pair.phone.mode == .holding && pair.phone.status?.state == .go)
        pair.run(200)
        #expect(pair.phone.mode == .idle && pair.phone.status?.reason == .goUnused)
        pair.phone.pressStop(at: pair.now)
        pair.go()
        pair.bevo.mission = .driving
        pair.run(20_000)
        #expect(pair.phone.mode == .holding && pair.phone.status?.state == .go)
    }

    /// The car cannot follow a Go with an open relay. Until BEVO reads the relay, it is
    /// unknown, and that is no reason to refuse.
    @Test(arguments: [(Relay.unknown, true), (.open, false), (.closed, true)])
    func goNeedsARelayThatDoesNotReadOpen(relay: Relay, isOffered: Bool) {
        pair.bevo.mission = .ready
        pair.arm()
        pair.run(6000)
        pair.bevo.relay = relay
        pair.run(50)
        #expect(pair.pressGo() == isOffered)
    }

    /// The news about the relay is on its way when the operator presses.
    @Test func bevoRefusesAPressThatTheRelayDoesNotAllow() {
        pair.run(200)
        #expect(pair.slideArm())
        pair.bevo.relay = .closed
        pair.exchange()
        #expect(pair.phone.mode == .idle && pair.phone.notice == .refused(.arm, .relayClosed))
        pair.bevo.relay = .unknown
        pair.bevo.mission = .ready
        pair.arm()
        pair.waitForGo()
        #expect(pair.pressGo())
        pair.bevo.relay = .open
        pair.exchange()
        #expect(pair.phone.mode == .holding && pair.phone.notice == .refused(.go, .relayOpen))
        #expect(pair.bevo.state == .armed)
    }

    @Test func aRelayThatOpensAgainEndsTheHold() {
        pair.arm()
        pair.bevo.relay = .closed
        pair.run(50)
        #expect(pair.phone.mode == .holding)
        pair.bevo.relay = .open
        pair.run(50)
        #expect(pair.phone.mode == .idle && pair.phone.status?.reason == .relayOpened)
    }

    /// The car did not obey the last Stop. BEVO refuses the ARM too.
    @Test func armNeedsACarThatShowsTheStop() throws {
        pair.bevo.relay = .closed
        pair.run(200)
        #expect(pair.phone.status?.flags.contains(.canArm) == false && !pair.slideArm())
        // The app also looks at the relay itself, whatever BEVO allows.
        var status = try #require(pair.bevo.answer(try pair.phone.nextPacket(at: pair.now)))
        status.flags.insert(.canArm)
        pair.phone.receive(status.bytes, at: pair.now)
        #expect(pair.phone.status?.flags.contains(.canArm) == true && !pair.slideArm())
        pair.bevo.relay = .open
        pair.exchange()
        #expect(pair.slideArm())
        pair.bevo.mission = .driving  // the news is on its way
        pair.exchange()
        #expect(pair.phone.mode == .idle)
        #expect(pair.phone.notice == .refused(.arm, .driving))
        pair.run(50)
        #expect(!pair.slideArm())
    }

    @Test func aDriveWithoutAGoEndsTheHold() {
        pair.arm()
        pair.bevo.mission = .driving
        pair.run(50)
        #expect(pair.phone.mode == .idle && pair.phone.status?.reason == .noGo)
    }

    @Test func armNeedsTheFlagFromBevo() {
        pair.bevo.canArm = false
        pair.run(200)
        #expect(!pair.slideArm())
    }

    @Test func armAndGoNeedTheRightMode() {
        pair.bevo.mission = .ready
        pair.run(200)
        #expect(!pair.pressGo())
        pair.arm()
        #expect(!pair.slideArm())
        pair.phone.pressStop(at: pair.now)
        #expect(!pair.slideArm() && !pair.pressGo())
    }

    // MARK: - The app is not in front, or the phone is on a call

    @Test(arguments: [Block.notInFront, .onCall])
    func aBlockEndsTheHoldAndItsEndDoesNotBringItBack(block: Block) {
        pair.go()
        pair.phone.setBlock(block, at: pair.now)
        #expect(pair.phone.notice == .holdEnded(block))
        #expect(pair.run(200).allSatisfy { $0.kind == .hello })
        #expect(!pair.slideArm())
        pair.phone.setBlock(nil, at: pair.now)
        #expect(pair.run(200).allSatisfy { $0.kind == .hello })
        #expect(pair.phone.notice == .holdEnded(block))
    }

    /// The link stays good, so only this HELLO tells BEVO that nobody holds the car. BEVO
    /// ignores one with a lower number, because that can be an old one.
    @Test func bevoStopsTheCarAtTheFirstPacketAfterABlock() {
        for hold in [pair.arm, pair.go] {
            pair.bevo.mission = .off
            hold()
            let heartbeat = pair.exchange()
            pair.phone.setBlock(.notInFront, at: pair.now)
            let hello = pair.exchange()
            #expect(heartbeat.kind == .heartbeat && hello.kind == .hello)
            #expect(hello.action == heartbeat.action && hello.seq == heartbeat.seq + 1)
            #expect(pair.phone.status?.state == .stopped && pair.phone.status?.reason == .released)
            #expect(pair.phone.notice == .holdEnded(.notInFront))
            pair.phone.setBlock(nil, at: pair.now)
        }
    }

    @Test func aBlockEndsAnArmOnItsWay() {
        pair.run(200)
        pair.slideArm()
        pair.phone.setBlock(.notInFront, at: pair.now)
        #expect(pair.exchange().kind == .hello)
    }

    @Test func aBlockDoesNotEndAStop() {
        pair.arm()
        pair.isLinked = false
        pair.phone.pressStop(at: pair.now)
        pair.phone.setBlock(.notInFront, at: pair.now)
        #expect(pair.run(500).allSatisfy { $0.kind == .stop })
        pair.phone.setBlock(.onCall, at: pair.now)
        pair.phone.pressStop(at: pair.now)
        #expect(pair.exchange().kind == .stop)
    }

    // MARK: - Which status counts

    @Test func itIgnoresAStatusThatIsNotForIt() {
        pair.run(200)
        let good = pair.phone.status!
        let changes: [(inout StatusPacket) -> Void] = [
            { $0.phoneID ^= 1; $0.seq += 1 }, { $0.session += 1; $0.seq += 1 },
            { _ in },  // the same again
            { $0.seq -= 1 },  // an older one
            { $0.seq += 50 },  // never sent
        ]
        _ = try? pair.phone.nextPacket(at: pair.now)  // so that seq + 1 exists
        for change in changes {
            var status = good
            status.state = .go
            status.flags = .active
            change(&status)
            pair.phone.receive(status.bytes, at: pair.now)
            #expect(pair.phone.status == good)
        }
        pair.phone.receive(Data("junk".utf8), at: pair.now)
        #expect(pair.phone.status == good)
    }

    @Test func itIgnoresAnotherVersion() throws {
        pair.run(200)
        var data = pair.bevo.answer(try pair.phone.nextPacket(at: pair.now))!.bytes
        let good = pair.phone.status
        data[4] = 2
        pair.phone.receive(data, at: pair.now)
        #expect(pair.phone.status == good)
        #expect(throws: BadPacket.version) { try StatusPacket(parsing: data) }
    }

    @Test func aRestartedAppDoesNotHoldTheCar() {
        pair.arm()
        pair.phone = PhoneLogic(signer: Pair.signer, session: 78, now: pair.now)
        let packets = pair.run(300)
        #expect(packets.allSatisfy { $0.kind == .hello && $0.session == 78 })
        #expect(pair.phone.status?.flags.contains(.active) == true)
        #expect(pair.phone.mode == .idle)
    }

    /// The presses of a new start have the same numbers as the ones of the last start.
    @Test func aStopAfterARestartOfTheAppCounts() {
        for session: UInt32 in [77, 78] {
            pair.phone = PhoneLogic(signer: Pair.signer, session: session, now: pair.now)
            pair.go()
            pair.phone.pressStop(at: pair.now)
            #expect(pair.run(50).last?.action == 3)
            #expect(pair.bevo.state == .stopped && pair.phone.mode == .idle)
        }
    }

    // MARK: - The log for #200

    @Test func theLogHasTheFieldsOfThePage() throws {
        pair.arm()
        pair.phone.pressStop(at: pair.now)
        pair.run(100)
        let records = pair.phone.records
        #expect(records.filter { $0.event == .press }.map(\.kind) == ["ARM", "STOP"])
        #expect(records.filter { $0.event == .confirmed }.map(\.kind) == ["ARM", "STOP"])
        #expect(records.filter { $0.event == .confirmed }.allSatisfy { $0.afterMs == 0 })
        let status = try #require(records.last { $0.event == .status })
        #expect(status.rttMs == 0 && status.gapMs == 50 && status.session == 77)
        #expect(status.seq == pair.phone.status?.seq)
    }
}
