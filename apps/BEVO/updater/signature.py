"""Verify the Ed25519 signature that proves who published a BEVO release.

The Pi has only the Python standard library, which has no public-key
signature check. This file follows RFC 8032, section 5.1.7. It only verifies,
so it never holds a secret.
"""

import hashlib

# The public keys that can approve a release. Each one is 32 bytes in hex.
# An empty tuple refuses every install. There is no option to skip the check.
# The README says how to make a key and how to change it.
TRUSTED_KEYS = (
    # The CI release key, made 2026-12-23. Its private half is the `release` secret BEVO_RELEASE_SIGNING_KEY.
    "a2cef0ef3803d939459e79fb6e8a511e7a0e9aa2c16f1e7991ff0649a01da4a0",
)

ANNOTATION = "org.longhornracingelectric.bevo.signature"

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, -1, P) % P


def tag(manifest):
    """Name the registry tag that holds the signature of these manifest bytes."""
    return "sig-" + hashlib.sha256(manifest).hexdigest()


def trusted(manifest, signature):
    """Say if a pinned key made this hex signature over these exact bytes."""
    try:
        raw = bytes.fromhex(signature)
    except (TypeError, ValueError):
        return False
    return any(verify(bytes.fromhex(key), manifest, raw) for key in TRUSTED_KEYS)


def verify(key, message, signature):
    if len(key) != 32 or len(signature) != 64:
        return False
    point = decompress(key)
    scalar = int.from_bytes(signature[32:], "little")
    if point is None or scalar >= L:
        return False
    x, y, z, t = point
    challenge = hash_scalar(signature[:32], key, message)
    expected = add(multiply(scalar, BASE), multiply(challenge, (P - x, y, z, P - t)))
    return compress(expected) == signature[:32]


def hash_scalar(*parts):
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little") % L


# Points use the extended coordinates (X, Y, Z, T) of RFC 8032, section 5.1.4.
def add(left, right):
    a = (left[1] - left[0]) * (right[1] - right[0]) % P
    b = (left[1] + left[0]) * (right[1] + right[0]) % P
    c = 2 * left[3] * right[3] * D % P
    d = 2 * left[2] * right[2] % P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % P, g * h % P, f * g % P, e * h % P


def multiply(scalar, point):
    result = (0, 1, 1, 0)
    while scalar:
        if scalar & 1:
            result = add(result, point)
        point = add(point, point)
        scalar >>= 1
    return result


def compress(point):
    inverse = pow(point[2], -1, P)
    x, y = point[0] * inverse % P, point[1] * inverse % P
    return (y | (x & 1) << 255).to_bytes(32, "little")


def decompress(data):
    encoded = int.from_bytes(data, "little")
    sign, y = encoded >> 255, encoded & (2**255 - 1)
    if y >= P:
        return None
    square = (y * y - 1) * pow(D * y * y + 1, -1, P) % P
    x = pow(square, (P + 3) // 8, P)
    if (x * x - square) % P:
        x = x * pow(2, (P - 1) // 4, P) % P
    if (x * x - square) % P or (x == 0 and sign):
        return None
    if x & 1 != sign:
        x = P - x
    return x, y, 1, x * y % P


BASE = decompress((4 * pow(5, -1, P) % P).to_bytes(32, "little"))
