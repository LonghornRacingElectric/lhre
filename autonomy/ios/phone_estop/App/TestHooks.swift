import EstopCore
import Foundation

/// What the UI tests can do to the app. A build for a phone has none of it.
@MainActor
enum TestHooks {
#if targetEnvironment(simulator)
    private static let environment = ProcessInfo.processInfo.environment
    private static var holdBegan: Nanoseconds?

    /// The simulator has no battery and no heat.
    static let conditions: Conditions? = environment["ESTOP_CONDITIONS"].map { name in
        name == "bad"
            ? Conditions(battery: 12, heat: .critical, isLowPower: true)
            : Conditions(battery: 82, isGuidedAccess: true, hasTailscale: true)
    }

    /// The build ends this many hours after the start of the app.
    static let expiry = environment["ESTOP_ENDS_IN_HOURS"].flatMap(Double.init)
        .map { Date.now.addingTimeInterval($0 * 3600) }

    /// The keychain or the Secure Enclave does not give the key.
    static func failKey() throws {
        if environment["ESTOP_NO_KEY"] != nil { throw SendError("keychain\u{A0}-25308") }
    }

    /// Block the main thread for 3 s, one second after the phone took the car.
    static func freeze(while holdsCar: Bool) {
        guard environment["ESTOP_FREEZE"] != nil, holdsCar else { return }
        let now = PhoneLink.clock()
        guard let began = holdBegan else { return holdBegan = now }
        if now - began > .ms(1000), now - began < .ms(1100) { Thread.sleep(forTimeInterval: 3) }
    }
#else
    static let conditions: Conditions? = nil
    static let expiry: Date? = nil
    static func failKey() throws {}
    static func freeze(while holdsCar: Bool) {}
#endif
}
