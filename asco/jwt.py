"""ES256 JSON web tokens signed with openssl, so asco-kit needs nothing beyond Python's standard library.
App Store Connect and Apple Ads both take one."""
import base64
import json
import subprocess


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def der_to_raw(signature):
    """openssl signs ECDSA as DER (SEQUENCE of two INTEGERs); a JWT wants r and s, 32 bytes each."""
    def integer(at):
        if signature[at] != 0x02:
            raise RuntimeError("openssl's signature isn't an ECDSA one")
        length = signature[at + 1]
        value = signature[at + 2:at + 2 + length]
        return value.lstrip(b"\0").rjust(32, b"\0"), at + 2 + length
    r, after = integer(3 if signature[1] == 0x81 else 2)
    s, _ = integer(after)
    return r + s


def signing_input(header, claims):
    header = {"alg": "ES256", **header}
    return f"{b64(json.dumps(header).encode())}.{b64(json.dumps(claims).encode())}"


def sign(private_key, header, claims):
    """A JWT signed with the key file at `private_key` (keys in the keychain or Secure Enclave sign
    through asco.keys)."""
    text = signing_input(header, claims)
    signed = subprocess.run(["openssl", "dgst", "-sha256", "-sign", private_key],
                            input=text.encode(), capture_output=True)
    if signed.returncode:
        raise RuntimeError(f"openssl couldn't sign with {private_key}: {signed.stderr.decode().strip()}")
    return f"{text}.{b64(der_to_raw(signed.stdout))}"
