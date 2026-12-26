@testable import EstopCore
import EstopTesting
import Foundation
import Testing

/// The link on a scripted transport, then on real sockets of this computer.
struct LinkTests {
    final class Script: Transport {
        var sent: [PhonePacket] = []
        var waiting: [Data] = []
        var error: SendError?
        func send(_ data: Data) throws {
            if let error { throw error }
            sent.append(try PhonePacket(parsing: data))
        }
        func receive() -> Data? { waiting.isEmpty ? nil : waiting.removeFirst() }
    }

    final class Clock {
        var now: Nanoseconds = 1_000_000
    }

    let script = Script()
    let clock = Clock()
    let link: PhoneLink

    init() {
        link = PhoneLink(signer: Pair.signer, session: 5, transport: script,
                         clock: { [clock] in clock.now })
    }

    @Test func aStopLeavesInTheSameCallAsThePress() {
        link.tick()
        clock.now += .ms(3)
        link.tick()
        #expect(script.sent.map(\.kind) == [.hello])
        link.pressStop()
        #expect(script.sent.map(\.kind) == [.hello, .stop])
        #expect(link.screen().title == "Stop sent")
    }

    /// The heartbeat comes from `tick`. A frozen thread calls no `tick`.
    @Test func withoutATickThereIsNoPacket() {
        link.tick()
        clock.now += .ms(5000)
        #expect(script.sent.count == 1)
        link.tick()
        link.tick()
        #expect(script.sent.count == 2)
    }

    @Test func aFailedSendIsNotCalledSent() {
        script.error = SendError("Network is down")
        link.pressStop()
        #expect(link.screen().title == "Not sent")
        #expect(link.screen().line == "Network is down.")
        script.error = nil
        clock.now += .ms(20)
        link.tick()
        #expect(link.screen().title == "Stop sent")
        #expect(link.takeRecords().map(\.event) == [.press, .sendFailed])
    }

    @Test func withNoAddressEachSendFails() {
        let link = PhoneLink(signer: Pair.signer, session: 5, transport: NoTransport())
        link.tick()
        #expect(link.screen().title == "No link")
        #expect(link.screen().line == "No address for Orion.")
        #expect(link.screen().note?.title == "Enter the address of Orion.")
        link.pressStop()
        #expect(link.screen().title == "Not sent")
    }

    /// The screen shows the worst numbers of a second, and changes once in a second.
    @Test func theLinkNumbersAreTheWorstOfASecond() {
        let bevo = FakeBevo()
        var shown: [LinkNumbers] = []
        for step in 0..<400 {
            clock.now += .ms(10)
            link.tick()
            // The answers take 10 ms. For a short time there are none.
            let isLost = (150..<158).contains(step)
            if let packet = script.sent.last, !isLost {
                script.waiting = [bevo.answer(packet.signedBytes + Data(count: 64))!.bytes]
            }
            if let worst = link.worst, worst != shown.last { shown.append(worst) }
        }
        #expect((3...5).contains(shown.count), "\(shown)")
        #expect(shown.contains { $0.age >= .ms(90) } && shown.last!.age <= .ms(70), "\(shown)")
    }

    @Test func aFloodDoesNotHoldTheThread() {
        script.waiting = Array(repeating: Data("junk".utf8), count: 1000)
        link.tick()
        #expect(script.waiting.count == 1000 - PhoneLink.maxDatagrams)
        #expect(script.sent.count == 1)
    }

    // MARK: - Real sockets

    @Test func realUDP() throws {
        let server = try FakeBevoServer()
        server.change { $0.mission = .off }
        let transport = try UDPTransport(address: "127.0.0.1", port: server.port)
        let link = PhoneLink(signer: Pair.signer, session: 6, transport: transport)
        run(link, until: { link.screen().title == "Stopped" })
        link.slideArm(shownEpoch: link.logic.status!.epoch)
        run(link, until: { link.logic.mode == .holding })
        transport.reopen()  // a new port, as after a change of network
        run(link, until: { link.logic.status!.seq > 10 })
        #expect(link.logic.mode == .holding)
        link.pressStop()
        run(link, until: { link.logic.mode == .idle })
        #expect(server.change { $0.state } == .stopped)
    }

    @Test func itReadsOnlyFromBevoAndNeverCutsADatagram() throws {
        let bevo = try Peer(), stranger = try Peer()
        let phone = try UDPTransport(address: "127.0.0.1", port: bevo.port)
        try phone.send(Data([1]))
        let port = try #require(bevo.receive()?.port)
        stranger.send(Data([9]), to: port)
        bevo.send(Data(repeating: 2, count: 65), to: port)
        stranger.send(Data([9]), to: port)
        bevo.send(Data(repeating: 3, count: 64), to: port)
        Thread.sleep(forTimeInterval: 0.05)
        #expect(phone.receive() == Data(repeating: 2, count: 65))
        #expect(phone.receive() == Data(repeating: 3, count: 64))
        #expect(phone.receive() == nil)
    }

    @Test(arguments: ["", "bevo", "1.2.3", "1.2.3.4.5", "256.1.1.1", "0.0.0.0", "::1", " 1.2.3.4"])
    func itTakesOnlyANumericAddress(text: String) {
        #expect(throws: SendError.self) { try UDPTransport(address: text, port: 1) }
        #expect(throws: SendError.self) { try UDPTransport(address: "1.2.3.4", port: 0) }
    }

    private func run(_ link: PhoneLink, until done: () -> Bool) {
        let end = Date(timeIntervalSinceNow: 5)
        while !done(), Date() < end {
            link.tick()
            Thread.sleep(forTimeInterval: 0.002)
        }
        #expect(done())
    }
}

/// A plain socket on localhost.
private final class Peer {
    let descriptor = socket(AF_INET, SOCK_DGRAM, 0)
    let port: UInt16

    init() throws {
        var address = Self.localhost(port: 0)
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        withUnsafeMutablePointer(to: &address) { [descriptor] in
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                _ = bind(descriptor, $0, length)
                _ = getsockname(descriptor, $0, &length)
            }
        }
        port = UInt16(bigEndian: address.sin_port)
        var limit = timeval(tv_sec: 2, tv_usec: 0)
        setsockopt(descriptor, SOL_SOCKET, SO_RCVTIMEO, &limit,
                   socklen_t(MemoryLayout<timeval>.size))
    }

    deinit { close(descriptor) }

    static func localhost(port: UInt16) -> sockaddr_in {
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = port.bigEndian
        address.sin_addr.s_addr = in_addr_t(INADDR_LOOPBACK).bigEndian
        return address
    }

    func send(_ data: Data, to port: UInt16) {
        var address = Self.localhost(port: port)
        data.withUnsafeBytes { bytes in
            withUnsafePointer(to: &address) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    _ = sendto(descriptor, bytes.baseAddress, bytes.count, 0, $0,
                               socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
    }

    func receive() -> (data: Data, port: UInt16)? {
        var buffer = [UInt8](repeating: 0, count: 2048)
        var from = sockaddr_in()
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let count = withUnsafeMutablePointer(to: &from) { [descriptor] in
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                recvfrom(descriptor, &buffer, buffer.count, 0, $0, &length)
            }
        }
        return count < 0 ? nil : (Data(buffer.prefix(count)), UInt16(bigEndian: from.sin_port))
    }
}
