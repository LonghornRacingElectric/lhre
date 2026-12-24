import Foundation

/// What a person enters on the setup screen. The app has no default address.
struct Settings: Equatable {
    var address = ""
    var port: UInt16 = 0

    static func load() -> Settings {
        let store = UserDefaults.standard
        return Settings(
            address: store.string(forKey: "address") ?? "",
            port: UInt16(clamping: store.integer(forKey: "port")))
    }

    func save() {
        let store = UserDefaults.standard
        store.set(address, forKey: "address")
        store.set(Int(port), forKey: "port")
    }
}
