"""The check of the signature that Cloudflare Access puts on each request.

Access signs a token for each person that it lets through. The server believes only this token.
Anybody on the machine can send the plain email header, also past Cloudflare, so nothing reads it.
"""

import base64
import hashlib
import json
import re
import sys
import threading
import time
import urllib.request

KEYS_KEPT = 3600
# A wrong key id must not make the server ask Cloudflare for each request.
ASK_AGAIN = 60
CLOCK_ERROR = 60
# RFC 8017, section 9.2: these bytes say "a SHA-256 hash follows".
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class Refused(Exception):
    """The request has no valid signature. The text says why."""


def _decode(part):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", part) or len(part) % 4 == 1:
        raise Refused("the token is not base64url")
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _object(part):
    try:
        value = json.loads(_decode(part))
    except (ValueError, RecursionError) as error:
        raise Refused("the token is not JSON") from error
    if not isinstance(value, dict):
        raise Refused("the token is not a JSON object")
    return value


def signed_by(key, message, signature):
    """True if `signature` is the RS256 signature of `message` by `key`, which is (n, e)."""
    n, e = key
    size = (n.bit_length() + 7) // 8
    number = int.from_bytes(signature, "big")
    if len(signature) != size or number >= n:
        return False
    digest = SHA256_PREFIX + hashlib.sha256(message).digest()
    # Compare all bytes with the one right padding. A parser that skips over the padding
    # accepts forged signatures.
    right = b"\x00\x01" + b"\xff" * (size - 3 - len(digest)) + b"\x00" + digest
    return pow(number, e, n).to_bytes(size, "big") == right


def read_keys(text):
    """{key id: (n, e)} from the answer of Cloudflare."""
    keys = {}
    for key in json.loads(text)["keys"]:
        if key["kty"] == "RSA" and key["alg"] == "RS256":
            n, e = (int.from_bytes(_decode(key[part]), "big") for part in ("n", "e"))
            if n.bit_length() >= 2048 and e >= 65537:
                keys[key["kid"]] = (n, e)
    return keys


class Access:
    def __init__(self, team, audience, fetch=None, clock=time.time):
        self.issuer = f"https://{team}.cloudflareaccess.com"
        self.audience = audience
        self.fetch = fetch or self._fetch
        self.clock = clock
        self.keys, self.asked_at = {}, None
        self.lock = threading.Lock()

    def _fetch(self):
        with urllib.request.urlopen(f"{self.issuer}/cdn-cgi/access/certs", timeout=5) as answer:
            return answer.read(1 << 20)

    def _key(self, kid):
        """The key `kid`. Cloudflare changes its keys every few weeks, so ask again now and then."""
        with self.lock:
            age = None if self.asked_at is None else self.clock() - self.asked_at
            if age is None or age > KEYS_KEPT or (kid not in self.keys and age > ASK_AGAIN):
                self.asked_at = self.clock()
                try:
                    self.keys = read_keys(self.fetch())
                except (OSError, ValueError, KeyError, TypeError, Refused) as error:
                    # The keys that we have stay good while Cloudflare does not answer.
                    print(f"cannot read the Access keys: {error}", file=sys.stderr, flush=True)
            if kid not in self.keys:
                raise Refused("the signing key is unknown")
            return self.keys[kid]

    def check(self, token):
        """The claims of a valid token. Raise Refused for each other one."""
        if not token:
            raise Refused("no Cloudflare Access signature")
        parts = token.split(".")
        if len(parts) != 3:
            raise Refused("the token does not have three parts")
        header = _object(parts[0])
        # The token must not choose how we check it.
        if header.get("alg") != "RS256" or "crit" in header or not isinstance(header.get("kid"), str):
            raise Refused("the token is not signed with RS256")
        if not signed_by(self._key(header["kid"]), f"{parts[0]}.{parts[1]}".encode(), _decode(parts[2])):
            raise Refused("the signature is wrong")
        claims, now = _object(parts[1]), self.clock()
        audience = claims.get("aud")
        if self.audience not in (audience if isinstance(audience, list) else [audience]):
            raise Refused("the token is for another application")
        if claims.get("iss") != self.issuer:
            raise Refused("the token is from another team")
        expires, starts = claims.get("exp"), claims.get("nbf", 0)
        if not isinstance(expires, (int, float)) or not expires > now:
            raise Refused("the token has expired")
        if not isinstance(starts, (int, float)) or starts > now + CLOCK_ERROR:
            raise Refused("the token is not valid yet")
        return claims
