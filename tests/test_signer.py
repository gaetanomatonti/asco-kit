"""The real asco-signer against this Mac's Secure Enclave and login keychain. Skipped until install.sh has
built it. Keychain keys made here are named "asco-kit: test-…" and deleted at the end."""
import base64
import os
import subprocess
import unittest

from asco import keys
from support import Home


def unb64(part):
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def der(raw):
    """r||s back to the DER openssl verifies."""
    def integer(value):
        value = value.lstrip(b"\0") or b"\0"
        if value[0] & 0x80:
            value = b"\0" + value
        return b"\x02" + bytes([len(value)]) + value
    body = integer(raw[:32]) + integer(raw[32:])
    return b"\x30" + bytes([len(body)]) + body


@unittest.skipUnless(os.path.exists(keys.SIGNER), "asco-signer isn't built (install.sh)")
class Signer(Home):
    def verify(self, token, public_pem):
        """True when openssl, holding only the public key, accepts the JWT's signature."""
        header, claims, signature = token.split(".")
        public = os.path.join(self.home, "public.pem")
        with open(public, "w") as file:
            file.write(public_pem + "\n")
        signature_file = os.path.join(self.home, "signature.der")
        with open(signature_file, "wb") as file:
            file.write(der(unb64(signature)))
        return subprocess.run(["openssl", "dgst", "-sha256", "-verify", public, "-signature", signature_file],
                              input=f"{header}.{claims}".encode(), capture_output=True).returncode == 0

    def tampered(self, token):
        header, claims, signature = token.split(".")
        raw = bytearray(unb64(signature))
        raw[10] ^= 1
        return f"{header}.{claims}.{base64.urlsafe_b64encode(bytes(raw)).rstrip(b'=').decode()}"

    def test_secure_enclave_key_signs_and_leaves_only_a_handle(self):
        public = keys.create_enclave_key("test-se")
        self.assertTrue(public.startswith("-----BEGIN PUBLIC KEY-----"))
        settings = {"key": "se:test-se"}
        token = keys.sign(settings, {"kid": "k"}, {"sub": "x"})
        self.assertTrue(self.verify(token, public))
        self.assertFalse(self.verify(self.tampered(token), public))
        handle = os.path.join(self.home, "keys", "test-se.se")
        self.assertEqual(oct(os.stat(handle).st_mode & 0o777), "0o600")
        # The handle isn't a key: openssl can't read it, and a new key never replaces an old one.
        self.assertNotEqual(subprocess.run(["openssl", "pkey", "-in", handle], capture_output=True).returncode, 0)
        with self.assertRaisesRegex(RuntimeError, "exists"):
            keys.create_enclave_key("test-se")

    def test_keychain_key_signs_and_cannot_be_exported(self):
        name = f"test-kc-{os.getpid()}"
        self.addCleanup(keys.signer, "kc-delete", name)
        p8 = os.path.join(self.home, "AuthKey_TEST.p8")
        subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", p8],
                       check=True, capture_output=True)
        expected = subprocess.run(["openssl", "ec", "-in", p8, "-pubout"], capture_output=True, text=True).stdout.strip()
        keys.import_p8(name, p8)
        settings = {"key": f"keychain:{name}"}
        token = keys.sign(settings, {"kid": "k"}, {"iss": "y"})
        self.assertTrue(self.verify(token, expected))
        self.assertFalse(self.verify(self.tampered(token), expected))
        # The keychain itself refuses to hand the key out, raw or wrapped.
        self.assertEqual(keys.signer("kc-exportable", name), "no")
        with self.assertRaisesRegex(RuntimeError, "already has"):
            keys.import_p8(name, p8)

    def test_a_touch_id_key_is_sealed_and_never_on_disk_in_the_clear(self):
        # Never signed here: that would ask for Touch ID. Only that importing asks nothing and keeps no key.
        p8 = os.path.join(self.home, "AuthKey_TID.p8")
        subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", p8],
                       check=True, capture_output=True)
        try:
            keys.import_touchid("test-tid", p8)
        except RuntimeError as error:
            # The enclave won't make a presence-guarded key while the Mac is locked (-25308): not this code's fault.
            if "-25308" in str(error):
                self.skipTest("the Mac is locked: the Secure Enclave makes Touch ID keys only while it's unlocked")
            raise
        sealed = os.path.join(self.home, "keys", "test-tid.tid")
        self.assertEqual(oct(os.stat(sealed).st_mode & 0o777), "0o600")
        with open(sealed, "rb") as file:
            content = file.read()
        with open(p8, "rb") as file:
            body = b"".join(file.read().splitlines()[1:-1])
        self.assertNotIn(b"PRIVATE KEY", content)
        self.assertNotIn(body[:24], content)
        self.assertIsNone(keys.check({"key": "touchid:test-tid"}))
        with self.assertRaisesRegex(RuntimeError, "exists"):
            keys.import_touchid("test-tid", p8)
        # Not a P-256 key: nothing is kept.
        bad = os.path.join(self.home, "bad.p8")
        with open(bad, "w") as file:
            file.write("-----BEGIN PRIVATE KEY-----\nnope\n-----END PRIVATE KEY-----\n")
        with self.assertRaises(RuntimeError):
            keys.import_touchid("test-bad", bad)
        self.assertFalse(os.path.exists(os.path.join(self.home, "keys", "test-bad.tid")))


if __name__ == "__main__":
    unittest.main()
