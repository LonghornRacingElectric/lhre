import Foundation

/// One line of the phone's half of the #200 log. The protocol page has the fields.
public struct LogRecord: Encodable, Equatable, Sendable {
    public enum Event: String, Encodable, Sendable {
        case start, status, press, confirmed
        case holdEnded = "hold_ended"
        case sendFailed = "send_failed"
        case conditions
    }

    /// On the phone's own monotonic clock. No record needs a common clock.
    public var tNs: Nanoseconds
    public var event: Event
    public var session: UInt32?
    public var seq: UInt32?
    public var rttMs: Double?
    public var gapMs: Double?
    public var state: String?
    public var reason: String?
    public var epoch: UInt32?
    public var refusal: String?
    public var ageMs: UInt16?
    public var kind: String?
    public var action: UInt32?
    public var afterMs: Double?
    public var text: String?

    public init(_ event: Event, at now: Nanoseconds, text: String? = nil) {
        self.event = event
        tNs = now
        self.text = text
    }

    public var line: Data {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        // A record has only numbers and text, so this cannot fail.
        return ((try? encoder.encode(self)) ?? Data()) + Data("\n".utf8)
    }
}

/// Writes records to one file for each start of the app, on its own queue. A slow
/// disk must not delay a packet.
public final class LogFile: Sendable {
    public let url: URL
    private let queue = DispatchQueue(label: "phone-estop-log", qos: .utility)

    /// Keep the newest `keep` files, this one included.
    public init(folder: URL, name: String, keep: Int = 30) throws {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        for old in Self.files(in: folder).dropFirst(keep - 1) {
            try? FileManager.default.removeItem(at: old)
        }
        url = folder.appending(path: name + ".jsonl")
        try Data().write(to: url, options: .withoutOverwriting)
    }

    public func append(_ records: [LogRecord]) {
        guard !records.isEmpty else { return }
        queue.async { [url] in
            guard let file = try? FileHandle(forWritingTo: url) else { return }
            defer { try? file.close() }
            _ = try? file.seekToEnd()
            try? file.write(contentsOf: records.reduce(into: Data()) { $0 += $1.line })
        }
    }

    /// Wait until the disk has everything, before a person shares the file.
    public func flush() {
        queue.sync {}
    }

    /// The log files in a folder, newest first. The names begin with the date.
    public static func files(in folder: URL) -> [URL] {
        let all = try? FileManager.default.contentsOfDirectory(
            at: folder, includingPropertiesForKeys: [.fileSizeKey])
        return (all ?? []).filter { $0.pathExtension == "jsonl" }
            .sorted { $0.lastPathComponent > $1.lastPathComponent }
    }
}
