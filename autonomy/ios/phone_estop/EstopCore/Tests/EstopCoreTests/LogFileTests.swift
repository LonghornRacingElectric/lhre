@testable import EstopCore
import Foundation
import Testing

struct LogFileTests {
    let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)

    @Test func oneRecordInEachLineWithTheNamesOfThePage() throws {
        let file = try LogFile(folder: folder, name: "2026-01-02")
        var record = LogRecord(.status, at: 5)
        record.session = 7
        record.rttMs = 46.5
        file.append([record, LogRecord(.sendFailed, at: 6, text: "No route")])
        file.append([LogRecord(.press, at: 9)])
        file.flush()
        let lines = try Repo.text(file.url).split(separator: "\n")
        #expect(lines == [
            #"{"event":"status","rtt_ms":46.5,"session":7,"t_ns":5}"#,
            #"{"event":"send_failed","t_ns":6,"text":"No route"}"#,
            #"{"event":"press","t_ns":9}"#,
        ])
    }

    @Test func itKeepsTheNewestFilesAndNeverWritesOverOne() throws {
        for day in 1...5 { _ = try LogFile(folder: folder, name: "2026-01-0\(day)", keep: 3) }
        #expect(LogFile.files(in: folder).map(\.lastPathComponent)
                == ["2026-01-05.jsonl", "2026-01-04.jsonl", "2026-01-03.jsonl"])
        #expect(throws: (any Error).self) { try LogFile(folder: folder, name: "2026-01-05") }
    }
}
