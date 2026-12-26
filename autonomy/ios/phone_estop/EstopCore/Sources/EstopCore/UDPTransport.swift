import Foundation

/// One non-blocking UDP socket to the address of BEVO.
///
/// It is a plain socket and not `NWConnection`, because that class queues packets
/// while there is no network. Here a packet leaves now or the send fails now.
public final class UDPTransport: Transport {
    private let target: sockaddr_in
    private let queue: DispatchQueue
    private let onReadable: () -> Void
    private var descriptor: Int32 = -1
    private var source: (any DispatchSourceRead)?

    /// Larger than a status, so a long datagram is never cut to a correct length.
    private var buffer = [UInt8](repeating: 0, count: 2048)

    /// `onReadable` runs on `queue` when a datagram waits.
    public init(address: String, port: UInt16, queue: DispatchQueue = .main,
                onReadable: @escaping () -> Void = {}) throws(SendError) {
        guard let ip = Self.ipv4(address), port != 0 else {
            throw SendError("Wrong BEVO address")
        }
        target = sockaddr_in(sin_len: UInt8(MemoryLayout<sockaddr_in>.size),
                             sin_family: sa_family_t(AF_INET), sin_port: port.bigEndian,
                             sin_addr: ip, sin_zero: (0, 0, 0, 0, 0, 0, 0, 0))
        self.queue = queue
        self.onReadable = onReadable
        open()
    }

    deinit { close() }

    /// Only a numeric IPv4 address. A name needs a server, and a lookup can block.
    public static func ipv4(_ text: String) -> in_addr? {
        var ip = in_addr()
        return inet_pton(AF_INET, text, &ip) == 1 && ip.s_addr != 0 ? ip : nil
    }

    /// iOS can take the socket of an app that was suspended, so make a new one.
    public func reopen() {
        close()
        open()
    }

    public func send(_ data: Data) throws {
        if descriptor < 0 { open() }
        let count = data.withUnsafeBytes { bytes in
            withUnsafePointer(to: target) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    sendto(descriptor, bytes.baseAddress, bytes.count, 0, $0,
                           socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
        guard count != data.count else { return }
        let error = SendError(String(cString: strerror(errno)))
        close()  // the next send opens a new socket
        throw error
    }

    /// Return a datagram from BEVO's address and port. Skip every other sender.
    public func receive() -> Data? {
        var from = sockaddr_in()
        for _ in 0..<PhoneLink.maxDatagrams {
            var length = socklen_t(MemoryLayout<sockaddr_in>.size)
            let count = withUnsafeMutablePointer(to: &from) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    recvfrom(descriptor, &buffer, buffer.count, 0, $0, &length)
                }
            }
            guard count >= 0 else { return nil }
            if from.sin_addr.s_addr == target.sin_addr.s_addr, from.sin_port == target.sin_port {
                return Data(buffer.prefix(count))
            }
        }
        return nil
    }

    private func open() {
        descriptor = socket(AF_INET, SOCK_DGRAM, 0)
        guard descriptor >= 0 else { return }
        _ = fcntl(descriptor, F_SETFL, O_NONBLOCK)
        let source = DispatchSource.makeReadSource(fileDescriptor: descriptor, queue: queue)
        source.setEventHandler { [onReadable] in onReadable() }
        source.setCancelHandler { [descriptor] in Darwin.close(descriptor) }
        source.activate()
        self.source = source
    }

    private func close() {
        source?.cancel()  // the cancel handler closes the descriptor
        source = nil
        descriptor = -1
    }
}
