@testable import EstopCore
import EstopTesting
import Foundation

/// One phone and one stand-in for BEVO with no delay. Time is in milliseconds.
final class Pair {
    static let signer = try! PhoneSigner(stored: Data(repeating: 7, count: 32))

    private(set) lazy var bevo = FakeBevo { [unowned self] in now }
    var phone = PhoneLogic(signer: Pair.signer, session: 77, now: 0)
    var ms = 0
    var isLinked = true
    var now: Nanoseconds { .ms(ms) }

    /// Send one packet at its time and give the phone the answer. Return the packet.
    @discardableResult
    func exchange() -> PhonePacket {
        ms = max(ms, Int(phone.due / .ms(1)))
        let data = try! phone.nextPacket(at: now)
        if isLinked, let reply = bevo.answer(data) { phone.receive(reply.bytes, at: now) }
        return try! PhonePacket(parsing: data)
    }

    @discardableResult
    func run(_ duration: Int) -> [PhonePacket] {
        let end = ms + duration
        var packets: [PhonePacket] = []
        while phone.due <= .ms(end) { packets.append(exchange()) }
        ms = end
        return packets
    }

    /// Lose the answers for this time, then get the first one again.
    func breakLink(_ duration: Int = 400) {
        isLinked = false
        run(duration)
        precondition(!phone.isLive(at: now))
        isLinked = true
        exchange()
    }

    @discardableResult
    func slideArm() -> Bool {
        phone.slideArm(shownEpoch: phone.status?.epoch ?? 0, at: now)
    }

    @discardableResult
    func pressGo() -> Bool {
        phone.pressGo(shownEpoch: phone.status?.epoch ?? 0, at: now)
    }

    func arm() {
        run(200)
        precondition(slideArm())
        run(50)
        precondition(phone.mode == .holding)
    }

    /// Wait until the car was READY for long enough.
    func waitForGo() {
        if bevo.relay == .open { bevo.relay = .closed }
        run(50)
        run(Int((phone.goWait(at: now)! + .ms(1) - 1) / .ms(1)))
        precondition(phone.canGo(at: now))
    }

    func go() {
        bevo.mission = .ready
        arm()
        waitForGo()
        precondition(pressGo())
        run(50)
        precondition(phone.status?.state == .go)
    }

    func screen(after wait: Int = 0, sendError: String? = nil, sent: Bool = true) -> Screen {
        Screen(phone, sendError: sendError, sentSincePress: sent,
               link: LinkNumbers(age: .ms(62), roundTrip: .ms(12)), at: now + .ms(wait))
    }
}
