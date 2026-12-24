import UIKit

/// What the phone itself reports. Heat matters most: iOS suspends the app when the
/// phone is too hot, and then nobody holds the car.
struct Conditions: Equatable {
    /// Percent, or nil in the simulator.
    var battery: Int?
    var isCharging = false
    var heat = ProcessInfo.ThermalState.nominal
    var isLowPower = false
    var isGuidedAccess = false
    var hasTailscale = false
    var isOnCall = false

    @MainActor static func read(isOnCall: Bool) -> Conditions {
        let device = UIDevice.current, process = ProcessInfo.processInfo
        return Conditions(
            battery: device.batteryLevel < 0 ? nil : Int((device.batteryLevel * 100).rounded()),
            isCharging: device.batteryState == .charging || device.batteryState == .full,
            heat: process.thermalState, isLowPower: process.isLowPowerModeEnabled,
            isGuidedAccess: UIAccessibility.isGuidedAccessEnabled,
            hasTailscale: tunnelIsUp(), isOnCall: isOnCall)
    }

    var batteryText: String { battery.map { "\($0)%" } ?? "?" }
    var batterySymbol: String {
        "battery.\(((battery ?? 0) + 12) / 25 * 25)percent"
    }
    var batteryIsLow: Bool { battery.map { $0 < 30 && !isCharging } ?? false }
    var heatText: String {
        switch heat {
        case .nominal: "HEAT OK"
        case .fair: "WARM"
        case .serious: "HOT"
        case .critical: "TOO HOT"
        @unknown default: "HEAT ?"
        }
    }
    var isHot: Bool { heat == .serious || heat == .critical }

    /// For the log. It leaves out the battery, which changes too often.
    var summary: String {
        var parts = [heatText, hasTailscale ? "tunnel" : "no tunnel"]
        if isLowPower { parts.append("low power mode") }
        if isGuidedAccess { parts.append("guided access") }
        if isOnCall { parts.append("on a call") }
        return parts.joined(separator: ", ")
    }

    /// Whether a VPN tunnel has an address of a tailnet, 100.64.0.0/10. This shows
    /// that Tailscale is on. It does not show that BEVO is there.
    private static func tunnelIsUp() -> Bool {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { return false }
        defer { freeifaddrs(list) }
        return sequence(first: list, next: { $0?.pointee.ifa_next }).contains { item in
            guard let item = item?.pointee, let address = item.ifa_addr,
                  String(cString: item.ifa_name).hasPrefix("utun"),
                  address.pointee.sa_family == sa_family_t(AF_INET) else { return false }
            let ip = address.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
                UInt32(bigEndian: $0.pointee.sin_addr.s_addr)
            }
            return ip >> 22 == 0x6440_0000 >> 22
        }
    }
}
