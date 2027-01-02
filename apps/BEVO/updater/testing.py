"""Sign test releases with a throwaway key. Production never trusts this key."""

import hashlib
import zipfile

from apps.BEVO.updater.signature import BASE, L, compress, hash_scalar, multiply


class SigningKey:
    """RFC 8032 signing, for tests only. It is not constant-time."""

    def __init__(self, seed):
        digest = hashlib.sha512(seed).digest()
        self.scalar = int.from_bytes(digest[:32], "little") & ((1 << 254) - 8) | (1 << 254)
        self.prefix = digest[32:]
        self.public = compress(multiply(self.scalar, BASE))

    def sign(self, message):
        nonce = hash_scalar(self.prefix, message)
        commitment = compress(multiply(nonce, BASE))
        response = (nonce + hash_scalar(commitment, self.public, message) * self.scalar) % L
        return commitment + response.to_bytes(32, "little")


TEST_KEY = SigningKey(hashlib.sha256(b"lhre BEVO updater test key").digest())


def trust_test_key(updater, output):
    """Copy the real updater archive and change only the key that it trusts."""
    with zipfile.ZipFile(updater) as source, zipfile.ZipFile(output, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "apps/BEVO/updater/signature.py":
                data += f"\nTRUSTED_KEYS = ({TEST_KEY.public.hex()!r},)\n".encode()
            target.writestr(name, data)
    return output
