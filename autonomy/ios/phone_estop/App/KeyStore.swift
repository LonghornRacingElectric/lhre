import EstopCore
import Foundation
import Security

/// Keeps the phone's key between starts of the app.
///
/// On a phone the keychain holds only a blob that this phone's Secure Enclave can
/// read. The item cannot move to another phone and is in no backup.
enum KeyStore {
    private static var query: [CFString: Any] {
        [kSecClass: kSecClassGenericPassword, kSecAttrService: "phone-estop-key"]
    }

    /// The key of this phone. The first start makes it.
    @MainActor static func signer() -> any PacketSigner {
        do {
            try TestHooks.failKey()
            if let stored = try read() { return try PhoneSigner(stored: stored) }
            let signer = try PhoneSigner()
            try add(signer.stored)
            return signer
        } catch {
            // Do not make a new key here: BEVO would not know it, and the operator
            // would not know why. The screen shows the error.
            let why = (error as? SendError)?.text ?? "\(error)"
            return NoKey(why: "This phone has no key. Start the app again (\(why))")
        }
    }

    private static func read() throws -> Data? {
        var result: CFTypeRef?
        let all = query.merging([kSecReturnData: true]) { $1 }
        let status = SecItemCopyMatching(all as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw SendError("keychain\u{A0}\(status)") }
        return result as? Data
    }

    private static func add(_ data: Data) throws {
        let all = query.merging([
            kSecValueData: data,
            // Also on a locked phone, so that the Action Button can sign a Stop.
            kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]) { $1 }
        let status = SecItemAdd(all as CFDictionary, nil)
        guard status == errSecSuccess else { throw SendError("keychain\u{A0}\(status)") }
    }
}

/// Stands in for a key that the phone could not make or read. Each packet fails, so
/// the screen shows why and never says that a Stop was sent.
private struct NoKey: PacketSigner {
    let why: String
    let publicKey = Data()
    let stored = Data()
    func sign(_ data: Data) throws -> Data { throw SendError(why) }
}
