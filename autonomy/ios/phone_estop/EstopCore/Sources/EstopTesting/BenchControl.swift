import EstopCore
import Foundation

/// Sends commands to tools/bench_checker.py, the reference checker on this computer.
/// The simulator shares the network of the Mac, so the app's UI tests use it too.
public final class BenchControl {
    private let transport: UDPTransport

    public init(port: UInt16) throws {
        transport = try UDPTransport(address: "127.0.0.1", port: port)
    }

    /// Return when the bench has done it.
    public func callAsFunction(_ command: String) throws {
        try transport.send(Data(command.utf8))
        for _ in 0..<1000 {
            if let answer = transport.receive() {
                guard answer == Data("ok".utf8) else {
                    throw SendError(String(decoding: answer, as: UTF8.self))
                }
                return
            }
            Thread.sleep(forTimeInterval: 0.002)
        }
        throw SendError("no answer from bench_checker.py")
    }
}
