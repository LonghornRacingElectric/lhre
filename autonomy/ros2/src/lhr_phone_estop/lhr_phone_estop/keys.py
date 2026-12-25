"""
Public keys, phone IDs and signatures of the phone e-stop.

A key is the 65-byte ANSI X9.63 form (04, X, Y), CryptoKit's
x963Representation. A signature is the 64-byte raw form (r, s), CryptoKit's
rawRepresentation. The key list is a text file with one phone in each line:
a name, spaces, and the key in hex. A # starts a comment. The other phones show
the name after a Stop.
"""

import hashlib
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

KEY_BYTES = 65
SIGNATURE_BYTES = 64
NAME = re.compile(r'[A-Za-z0-9_-]{1,16}')  # it must fit the status packet

# The phone IDs of the published test keys in vectors/. Everybody has their
# private halves, so a key list with one of them lets anybody arm the car.
TEST_KEY_IDS = frozenset({
    bytes.fromhex('b18b86ce1389e46d'),  # RFC 6979, A.2.5
    bytes.fromhex('320e65a0432b88f3'),  # RFC 5903, 8.1, initiator
})


def phone_id(key: bytes) -> bytes:
    """Return the first 8 bytes of SHA-256 of the 65-byte public key."""
    return hashlib.sha256(key).digest()[:8]


class PublicKey:
    """One phone's public key. It raises ValueError if the point is not on P-256."""

    def __init__(self, key: bytes):
        if len(key) != KEY_BYTES or key[0] != 4:
            raise ValueError('a public key is 65 bytes and starts with 04')
        self.id = phone_id(key)
        self._key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), key)

    def verify(self, signature: bytes, data: bytes) -> bool:
        """Return whether the raw signature of data is correct. A high s is correct too."""
        if len(signature) != SIGNATURE_BYTES:
            return False
        der = encode_dss_signature(int.from_bytes(signature[:32], 'big'),
                                   int.from_bytes(signature[32:], 'big'))
        try:
            self._key.verify(der, data, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            return False
        return True


def check_name(name: str):
    """Raise ValueError if the status packet cannot carry this phone name."""
    if not NAME.fullmatch(name):
        raise ValueError(f'{name!r} is not 1 to 16 letters, digits, - or _')


def parse_key_list(text: str) -> dict:
    """Return {name: 65-byte key}, or raise ValueError that names the line."""
    phones = {}
    ids = set()
    for number, line in enumerate(text.splitlines(), 1):
        words = line.split('#', 1)[0].split()
        if not words:
            continue
        try:
            name, key_hex = words
            check_name(name)
            key = PublicKey(bytes.fromhex(key_hex))
        except ValueError as error:
            raise ValueError(f'key list line {number}: {error}') from None
        if name in phones or key.id in ids:
            raise ValueError(f'key list line {number}: the name or the key is there twice')
        if key.id in TEST_KEY_IDS:
            raise ValueError(f'key list line {number}: this is a published test key')
        ids.add(key.id)
        phones[name] = bytes.fromhex(key_hex)
    return phones
