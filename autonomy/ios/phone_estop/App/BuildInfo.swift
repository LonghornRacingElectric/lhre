import EstopCore
import Foundation

/// Which build this is and when it ends.
@MainActor
enum BuildInfo {
    static var version: String {
        let info = Bundle.main.infoDictionary ?? [:]
        let version = info["CFBundleShortVersionString"] as? String ?? "?"
        let build = info["CFBundleVersion"] as? String ?? "?"
        return "\(version) (\(build))"
    }

    /// The build script of the app target writes this file.
    static var date: Date? {
        guard let url = Bundle.main.url(forResource: "build-date", withExtension: "txt"),
              let text = try? String(contentsOf: url, encoding: .utf8) else { return nil }
        return try? Date(text.trimmingCharacters(in: .whitespacesAndNewlines), strategy: .iso8601)
    }

    /// When iOS stops opening this build.
    ///
    /// A build from Xcode carries a profile with the exact date: 7 days with a free
    /// team, one year with a paid one. TestFlight gives a build 90 days from its
    /// upload and tells the app nothing, so the app counts from the build date.
    static let expiry: (date: Date, isExact: Bool)? = {
        if let date = TestHooks.expiry ?? profileExpiry { return (date, true) }
        return date.map { ($0.addingTimeInterval(90 * 86_400), false) }
    }()

    private static var profileExpiry: Date? {
        guard let url = Bundle.main.url(forResource: "embedded", withExtension: "mobileprovision"),
              let data = try? Data(contentsOf: url),
              // The profile is a signed envelope around a property list.
              let start = data.range(of: Data("<?xml".utf8)),
              let end = data.range(of: Data("</plist>".utf8)) else { return nil }
        let list = try? PropertyListSerialization.propertyList(
            from: data[start.lowerBound..<end.upperBound], format: nil) as? [String: Any]
        return list?["ExpirationDate"] as? Date
    }
}

extension LogFile {
    static var folder: URL { URL.documentsDirectory.appending(path: "logs") }
}
