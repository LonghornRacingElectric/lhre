import EstopCore
import Foundation

/// Files of this repo that the app must agree with. The tests read them in place,
/// so nobody has to keep a copy up to date.
enum Repo {
    static let autonomy = URL(filePath: #filePath)  // autonomy/ios/phone_estop/EstopCore/Tests/...
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    static let reference = autonomy.appending(path: "ros2/src/lhr_phone_estop")
    static let safety = autonomy.appending(path: "ros2/src/lhr_safety")
    static let tools = autonomy.appending(path: "ios/phone_estop/tools")

    static func text(_ url: URL) throws -> String {
        try String(contentsOf: url, encoding: .utf8)
    }
}

extension Data {
    init(hex: String) {
        precondition(hex.count.isMultiple(of: 2))
        let digits = Array(hex.utf8)
        self = Data(stride(from: 0, to: digits.count, by: 2).map {
            UInt8(String(decoding: digits[$0..<$0 + 2], as: UTF8.self), radix: 16)!
        })
    }
}

extension CaseIterable where Self: WireNamed {
    /// The case with this name on the protocol page.
    init(wire name: String) {
        self = Self.allCases.first { $0.wireName == name }!
    }
}
