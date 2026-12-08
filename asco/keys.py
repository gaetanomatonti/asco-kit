"""Where private keys are and how they sign. accounts.toml names a key by reference, never by its bytes:

    key = "se:myteam-ads"         a Secure Enclave key (Apple Ads): made on this Mac, never leaves it
    key = "keychain:myteam-developer"     an imported .p8 (App Store Connect), non-extractable in the login keychain
    key = "touchid:myteam-app-manager"    a .p8 sealed by a Secure Enclave key: every signature asks Touch ID
    private_key = "~/path/AuthKey.p8"   a key file; still read, but `asco doctor` asks to move it into the keychain

Keys are named `<account>-<role>` (`asco setup-asc`), `<account>-ads` for Apple Ads. Signing goes through
bin/asco-signer (signer/asco-signer.swift, built and signed by install.sh), through openssl for a file.
"""
import os
import secrets
import subprocess

from . import config, jwt

SIGNER = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "asco-signer")


def signer(*arguments, data=None, env=None):
    if not os.path.exists(SIGNER):
        raise RuntimeError(f"{SIGNER} isn't built: run install.sh")
    done = subprocess.run([SIGNER, *arguments], input=data, capture_output=True,
                          env={**os.environ, **(env or {})})
    if done.returncode:
        raise RuntimeError(done.stderr.decode().strip() or f"asco-signer {arguments[0]} failed")
    return done.stdout.decode().strip()


def confirm(reason):
    """Asks the person at this Mac to confirm with Touch ID or the login password; raises when they don't.
    `reason` completes the system's sentence "asco-signer is trying to …"."""
    signer("confirm", reason)


def reference(settings):
    """("se" | "keychain" | "file", name or path) for an account's settings."""
    if settings.get("key"):
        kind, _, name = settings["key"].partition(":")
        if kind not in ("se", "keychain", "touchid") or not name:
            raise RuntimeError(f"key {settings['key']!r}: expected se:<name>, keychain:<name> or touchid:<name>")
        return kind, name
    if settings.get("private_key"):
        return "file", os.path.expanduser(settings["private_key"])
    raise RuntimeError("no key: set key = \"se:…\" or \"keychain:…\"")


def enclave_dir():
    return config.path("keys")


def sign(settings, header, claims):
    kind, name = reference(settings)
    if kind == "file":
        return jwt.sign(name, header, claims)
    signing_input = jwt.signing_input(header, claims)
    arguments = {"se": ("se-sign", name, enclave_dir()), "touchid": ("tid-sign", name, enclave_dir()),
                 "keychain": ("kc-sign", name)}[kind]
    return f"{signing_input}.{signer(*arguments, data=signing_input.encode())}"


def check(settings):
    """Raises unless the key can be used; returns a warning for a key kept in a file."""
    kind, name = reference(settings)
    if kind == "file":
        if not os.path.exists(name):
            raise RuntimeError(f"private key {name} doesn't exist")
        return f"key in a file ({name}): import it with `asco setup-asc … --p8` and delete the file"
    if kind == "se":
        signer("se-public", name, enclave_dir())
    elif kind == "touchid":
        # Opening it would ask for Touch ID: only that it's there.
        if not os.path.exists(os.path.join(enclave_dir(), f"{name}.tid")):
            raise RuntimeError(f"no Touch ID key {name} in {enclave_dir()}")
    else:
        signer("kc-has", name)
    return None


def create_enclave_key(name):
    os.makedirs(enclave_dir(), mode=0o700, exist_ok=True)
    return signer("se-create", name, enclave_dir())


def import_touchid(name, p8_path):
    """Seals a .p8 so that every signature with it asks for Touch ID. The PEM goes to the signer through a
    pipe, never another file."""
    with open(os.path.expanduser(p8_path), "rb") as file:
        pem = file.read()
    os.makedirs(enclave_dir(), mode=0o700, exist_ok=True)
    signer("tid-import", name, enclave_dir(), data=pem)


def remove(name):
    """Removes a key by name wherever asco-kit could have put it (keychain item, Touch ID seal)."""
    signer("kc-delete", name)
    sealed = os.path.join(enclave_dir(), f"{name}.tid")
    if os.path.exists(sealed):
        os.remove(sealed)


def readable(p8_path):
    """Raises unless the file is a private key openssl can read."""
    done = subprocess.run(["openssl", "pkey", "-in", os.path.expanduser(p8_path), "-noout"], capture_output=True)
    if done.returncode:
        raise RuntimeError(f"{p8_path} isn't a private key openssl can read: {done.stderr.decode().strip()}")


def import_p8(name, p8_path):
    """Imports a .p8 into the keychain, non-extractable. macOS imports a private key only wrapped with a
    passphrase: openssl wraps it in memory with a random one (3DES and SHA-1, the PKCS#8 scheme the
    keychain reads), which the signer gets through its environment. Nothing new is written to disk."""
    passphrase = secrets.token_hex(24)
    wrapped = subprocess.run(["openssl", "pkcs8", "-topk8", "-v2", "des3", "-v2prf", "hmacWithSHA1",
                              "-in", os.path.expanduser(p8_path), "-passout", "env:ASCO_IMPORT_PASSPHRASE"],
                             capture_output=True, env={**os.environ, "ASCO_IMPORT_PASSPHRASE": passphrase})
    if wrapped.returncode:
        raise RuntimeError(f"openssl couldn't read {p8_path}: {wrapped.stderr.decode().strip()}")
    signer("kc-import", name, data=wrapped.stdout, env={"ASCO_IMPORT_PASSPHRASE": passphrase})

