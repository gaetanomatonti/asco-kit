// asco-signer: signs asco-kit's tokens with keys nobody can read, not even the person whose Mac it is.
//
// - Apple Ads keys are made inside the Secure Enclave and never leave it. What's kept in keys/<name>.se is
//   the enclave's own encrypted handle, useless on any other Mac.
// - App Store Connect keys (.p8, made by Apple and downloaded) are imported into the login keychain as
//   non-extractable: they sign, they can't be exported again.
// - A key that writes is sealed by a Secure Enclave key that asks for Touch ID on every use.
//
// Every signature is ES256 over stdin, printed as base64url of r||s, ready to end a JWT.
//
//     asco-signer se-create <name> <dir>       makes the key, prints its public key (PEM)
//     asco-signer se-public <name> <dir>
//     asco-signer se-sign <name> <dir>
//     asco-signer tid-import <name> <dir>      stdin: a .p8 (PEM); sealed so that every use asks for Touch ID
//     asco-signer tid-sign <name> <dir>        asks for Touch ID, then signs
//     asco-signer kc-import <name>             stdin: the .p8 as encrypted PKCS#8, passphrase in $ASCO_IMPORT_PASSPHRASE
//     asco-signer kc-sign <name>
//     asco-signer kc-delete <name>
//     asco-signer kc-has <name>                exit 0 if the key is there
//     asco-signer kc-exportable <name>         "no" when the keychain refuses to export it (a check, prints no key)
import CryptoKit
import Foundation
import LocalAuthentication
import Security

struct Failure: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

func message(_ status: OSStatus) -> String {
    (SecCopyErrorMessageString(status, nil) as String?) ?? "OSStatus \(status)"
}

func base64url(_ data: Data) -> String {
    data.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
}

func readStdin() -> Data { FileHandle.standardInput.readDataToEndOfFile() }

// MARK: Secure Enclave

func enclaveFile(_ name: String, _ directory: String) -> URL {
    URL(fileURLWithPath: directory).appendingPathComponent("\(name).se")
}

func enclaveKey(_ name: String, _ directory: String) throws -> SecureEnclave.P256.Signing.PrivateKey {
    let file = enclaveFile(name, directory)
    guard let blob = try? Data(contentsOf: file) else { throw Failure("No Secure Enclave key \(name) (\(file.path))") }
    return try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: blob)
}

func enclaveCreate(_ name: String, _ directory: String) throws -> String {
    guard SecureEnclave.isAvailable else { throw Failure("This Mac has no Secure Enclave") }
    let file = enclaveFile(name, directory)
    if FileManager.default.fileExists(atPath: file.path) { throw Failure("\(file.path) exists: delete it first to make a new key") }
    // Usable once the Mac has been unlocked after starting, with no prompt: daily tracking runs unattended.
    var error: Unmanaged<CFError>?
    guard let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                                                       .privateKeyUsage, &error) else {
        throw Failure("access control: \(error!.takeRetainedValue())")
    }
    let key = try SecureEnclave.P256.Signing.PrivateKey(accessControl: access)
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
                                            attributes: [.posixPermissions: 0o700])
    FileManager.default.createFile(atPath: file.path, contents: key.dataRepresentation, attributes: [.posixPermissions: 0o600])
    return key.publicKey.pemRepresentation
}

// MARK: Touch ID

// A .p8 that may only sign after Touch ID (keys that write): sealed with AES-GCM under a key agreed with a
// Secure Enclave key whose access control asks for the person's presence. Sealing needs only the enclave
// key's public half, so importing asks nothing; opening needs its private half, so every signature asks.
// keys/<name>.tid holds the enclave's handle, the ephemeral public key and the sealed box: on any other Mac,
// or without the person, it opens nothing.

struct Sealed: Codable {
    var enclave: Data
    var ephemeral: Data
    var box: Data
}

func sealedFile(_ name: String, _ directory: String) -> URL {
    URL(fileURLWithPath: directory).appendingPathComponent("\(name).tid")
}

func symmetric(_ shared: SharedSecret) -> SymmetricKey {
    shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data("asco-kit touchid".utf8), sharedInfo: Data(),
                                   outputByteCount: 32)
}

func touchIDImport(_ name: String, _ directory: String) throws {
    guard SecureEnclave.isAvailable else { throw Failure("This Mac has no Secure Enclave") }
    let file = sealedFile(name, directory)
    if FileManager.default.fileExists(atPath: file.path) { throw Failure("\(file.path) exists: delete it first") }
    let pem = String(decoding: readStdin(), as: UTF8.self)
    _ = try P256.Signing.PrivateKey(pemRepresentation: pem)  // a .p8 that signs, or nothing is kept
    var error: Unmanaged<CFError>?
    guard let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
                                                       [.privateKeyUsage, .userPresence], &error) else {
        throw Failure("access control: \(error!.takeRetainedValue())")
    }
    let enclave = try SecureEnclave.P256.KeyAgreement.PrivateKey(accessControl: access)
    let ephemeral = P256.KeyAgreement.PrivateKey()
    let key = symmetric(try ephemeral.sharedSecretFromKeyAgreement(with: enclave.publicKey))
    guard let box = try AES.GCM.seal(Data(pem.utf8), using: key).combined else { throw Failure("sealing failed") }
    let sealed = Sealed(enclave: enclave.dataRepresentation, ephemeral: ephemeral.publicKey.x963Representation, box: box)
    try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
                                            attributes: [.posixPermissions: 0o700])
    FileManager.default.createFile(atPath: file.path, contents: try JSONEncoder().encode(sealed),
                                   attributes: [.posixPermissions: 0o600])
}

func touchIDSign(_ name: String, _ directory: String, _ data: Data) throws -> Data {
    let file = sealedFile(name, directory)
    guard let bytes = try? Data(contentsOf: file) else { throw Failure("No Touch ID key \(name) (\(file.path))") }
    let sealed = try JSONDecoder().decode(Sealed.self, from: bytes)
    let enclave = try SecureEnclave.P256.KeyAgreement.PrivateKey(dataRepresentation: sealed.enclave)
    // This is where Touch ID is asked for; a cancel or a wrong finger throws, and nothing is signed.
    let shared = try enclave.sharedSecretFromKeyAgreement(with: P256.KeyAgreement.PublicKey(x963Representation: sealed.ephemeral))
    let pem = try AES.GCM.open(AES.GCM.SealedBox(combined: sealed.box), using: symmetric(shared))
    let key = try P256.Signing.PrivateKey(pemRepresentation: String(decoding: pem, as: UTF8.self))
    return try key.signature(for: data).rawRepresentation
}

// MARK: Keychain

func label(_ name: String) -> String { "asco-kit: \(name)" }

func keychainKey(_ name: String) throws -> SecKey {
    var found: CFTypeRef?
    let status = SecItemCopyMatching([kSecClass: kSecClassKey, kSecAttrLabel: label(name),
                                      kSecAttrKeyClass: kSecAttrKeyClassPrivate, kSecReturnRef: true] as CFDictionary, &found)
    guard status == errSecSuccess, let found else { throw Failure("No keychain key \(name): \(message(status))") }
    return found as! SecKey
}

func keychainImport(_ name: String) throws {
    if (try? keychainKey(name)) != nil { throw Failure("The keychain already has \(name): kc-delete it first") }
    guard let passphrase = ProcessInfo.processInfo.environment["ASCO_IMPORT_PASSPHRASE"] else {
        throw Failure("ASCO_IMPORT_PASSPHRASE isn't set")
    }
    var format = SecExternalFormat.formatWrappedPKCS8
    var type = SecExternalItemType.itemTypePrivateKey
    var parameters = SecItemImportExportKeyParameters()
    parameters.version = UInt32(SEC_KEY_IMPORT_EXPORT_PARAMS_VERSION)
    parameters.passphrase = Unmanaged.passRetained(passphrase as CFString)
    parameters.keyUsage = Unmanaged.passRetained([kSecAttrCanSign] as CFArray)
    // Permanent, and without kSecAttrIsExtractable: the keychain refuses to export it from now on.
    parameters.keyAttributes = Unmanaged.passRetained([kSecAttrIsPermanent] as CFArray)
    var keychain: SecKeychain?
    SecKeychainCopyDefault(&keychain)
    var items: CFArray?
    let status = SecItemImport(readStdin() as CFData, nil, &format, &type, [], &parameters, keychain, &items)
    guard status == errSecSuccess, let key = (items as? [SecKey])?.first else { throw Failure("import: \(message(status))") }
    let named = SecItemUpdate([kSecClass: kSecClassKey, kSecValueRef: key] as CFDictionary,
                              [kSecAttrLabel: label(name)] as CFDictionary)
    guard named == errSecSuccess else { throw Failure("naming the key: \(message(named))") }
}

func keychainSign(_ name: String, _ data: Data) throws -> Data {
    var error: Unmanaged<CFError>?
    guard let der = SecKeyCreateSignature(try keychainKey(name), .ecdsaSignatureMessageX962SHA256, data as CFData, &error) as Data? else {
        throw Failure("sign: \(error!.takeRetainedValue())")
    }
    return try P256.Signing.ECDSASignature(derRepresentation: der).rawRepresentation
}

/// "no" when the keychain refuses both a raw and a wrapped export. Never prints the key: what an export
/// returns is dropped.
func keychainExportable(_ name: String) throws -> String {
    let key = try keychainKey(name)
    var error: Unmanaged<CFError>?
    let raw = SecKeyCopyExternalRepresentation(key, &error) != nil
    var parameters = SecItemImportExportKeyParameters()
    parameters.version = UInt32(SEC_KEY_IMPORT_EXPORT_PARAMS_VERSION)
    parameters.passphrase = Unmanaged.passRetained("asco-kit export check" as CFString)
    var exported: CFData?
    let wrapped = SecItemExport(key, .formatWrappedPKCS8, [], &parameters, &exported) == errSecSuccess
    return raw || wrapped ? "yes" : "no"
}

func keychainDelete(_ name: String) throws {
    let status = SecItemDelete([kSecClass: kSecClassKey, kSecAttrLabel: label(name)] as CFDictionary)
    guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure("delete: \(message(status))") }
}

// MARK: Confirmation

/// Asks the person at this Mac to confirm with Touch ID (or the login password): for writes made with a key
/// that doesn't ask by itself. `reason` completes the system's sentence "asco-signer is trying to …".
func confirm(_ reason: String) throws {
    let context = LAContext()
    var failure: NSError?
    guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &failure) else {
        throw Failure("confirm: this Mac can't ask (\(failure?.localizedDescription ?? "no authentication"))")
    }
    let done = DispatchSemaphore(value: 0)
    var problem: Error?
    context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) { ok, error in
        if !ok { problem = error ?? Failure("not confirmed") }
        done.signal()
    }
    done.wait()
    if let problem { throw Failure("confirm: \(problem.localizedDescription)") }
}

// MARK: Main

let arguments = Array(CommandLine.arguments.dropFirst())
do {
    guard arguments.count >= 2 else { throw Failure("usage: asco-signer <command> <name> [dir] (see the source's header)") }
    let (command, name) = (arguments[0], arguments[1])
    let directory = arguments.count > 2 ? arguments[2] : ""
    switch command {
    case "se-create": print(try enclaveCreate(name, directory))
    case "se-public": print(try enclaveKey(name, directory).publicKey.pemRepresentation)
    case "se-sign": print(base64url(try enclaveKey(name, directory).signature(for: readStdin()).rawRepresentation))
    case "tid-import": try touchIDImport(name, directory)
    case "tid-sign": print(base64url(try touchIDSign(name, directory, readStdin())))
    case "kc-import": try keychainImport(name)
    case "kc-sign": print(base64url(try keychainSign(name, readStdin())))
    case "kc-delete": try keychainDelete(name)
    case "kc-has": _ = try keychainKey(name)
    case "kc-exportable": print(try keychainExportable(name))
    case "confirm": try confirm(name)
    default: throw Failure("unknown command \(command)")
    }
} catch {
    FileHandle.standardError.write(Data("asco-signer: \(error)\n".utf8))
    exit(1)
}
