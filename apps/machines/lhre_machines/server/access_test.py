import base64
import hashlib
import hmac
import json
import pathlib
import unittest

from lhre_machines.server.access import SHA256_PREFIX, Access, Refused

KEY = json.loads((pathlib.Path(__file__).parent / "access_test_key.json").read_text(encoding="utf-8"))
N, E, D = int(KEY["n"], 16), KEY["e"], int(KEY["d"], 16)
NOW = 1798483440
CLAIMS = {"aud": ["0123456789abcdef"], "email": "ada@example.org", "exp": NOW + 60, "nbf": NOW - 60,
          "iss": "https://example.cloudflareaccess.com"}


def text(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def number(value):
    return text(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def certs(*names, n=N):
    """The answer of Cloudflare, with our test key under these ids."""
    return json.dumps({"keys": [{"kid": name, "kty": "RSA", "alg": "RS256", "use": "sig", "e": number(E), "n": number(n)}
                                for name in names]}).encode()


def block(message, fill=b"\xff", kind=1, between=b"\x00", prefix=SHA256_PREFIX, rest=b""):
    """The padded hash, as RFC 8017 section 9.2 says. The arguments make it wrong."""
    end = between + prefix + hashlib.sha256(message).digest() + rest
    return b"\x00" + bytes([kind]) + fill * (256 - 2 - len(end)) + end


def token(claims=None, header=None, padded=block, **changes):
    head = text(json.dumps(header or {"alg": "RS256", "kid": "key-1"}).encode())
    body = text(json.dumps({**(claims or CLAIMS), **changes}).encode())
    signature = pow(int.from_bytes(padded(f"{head}.{body}".encode()), "big"), D, N).to_bytes(256, "big")
    return f"{head}.{body}.{text(signature)}"


class Clock:
    now = NOW

    def __call__(self):
        return self.now


class Tokens(unittest.TestCase):
    def setUp(self):
        self.access = Access("example", "0123456789abcdef", fetch=lambda: certs("key-1"), clock=lambda: NOW)

    def refused(self, token, why):
        with self.assertRaisesRegex(Refused, why):
            self.access.check(token)

    def test_a_token_that_openssl_signed_is_good(self):
        self.assertEqual(self.access.check(KEY["token"])["email"], "ada@example.org")

    def test_a_changed_token_is_refused(self):
        head, body, signature = KEY["token"].split(".")
        other = text(json.dumps({**CLAIMS, "email": "eve@example.org"}).encode())
        self.refused(f"{head}.{other}.{signature}", "signature is wrong")
        last = "A" if signature[9] != "A" else "B"
        self.refused(f"{head}.{body}.{signature[:9]}{last}{signature[10:]}", "signature is wrong")

    def test_a_signature_with_a_wrong_padding_is_refused(self):
        self.access.check(token())
        cases = {
            "short padding with room behind the hash": lambda m: b"\x00\x01" + b"\xff" * 8 + b"\x00" + SHA256_PREFIX
            + hashlib.sha256(m).digest() + b"\x01" * (256 - 11 - len(SHA256_PREFIX) - 32),
            "other fill": lambda m: block(m, fill=b"\xfe"),
            "encryption padding": lambda m: block(m, kind=2),
            "no zero": lambda m: block(m, between=b"\xff"),
            "no hash name": lambda m: block(m, prefix=b""),
            "name of SHA-512": lambda m: block(m, prefix=bytes.fromhex("3051300d060960864801650304020305000440")),
        }
        for name, padded in cases.items():
            with self.subTest(name):
                self.refused(token(padded=padded), "signature is wrong")

    def test_a_signature_of_another_length_or_over_the_modulus_is_refused(self):
        head, body, signature = token().split(".")
        raw = base64.urlsafe_b64decode(signature + "==")
        for changed in (raw[:-1], raw + b"\x00", b"\x00" + raw, (int.from_bytes(raw, "big") + N).to_bytes(257, "big")):
            self.refused(f"{head}.{body}.{text(changed)}", "signature is wrong")
        # The same signature plus the modulus has the same power. About one in two still has 256 bytes.
        for serial in range(100):
            head, body, signature = token(sub=serial).split(".")
            larger = int.from_bytes(base64.urlsafe_b64decode(signature + "=="), "big") + N
            if larger < 1 << 2048:
                return self.refused(f"{head}.{body}.{text(larger.to_bytes(256, 'big'))}", "signature is wrong")
        self.fail("no signature was small enough")

    def test_the_token_cannot_choose_the_check(self):
        body = text(json.dumps(CLAIMS).encode())
        for alg in ("none", "None", "", "RS512", None):
            head = text(json.dumps({"alg": alg, "kid": "key-1"}).encode())
            self.refused(f"{head}.{body}.AAAA", "not signed with RS256")
            self.refused(f"{head}.{body}.", "not signed with RS256")
        # The public key is known to all. It must not work as a shared secret.
        head = text(json.dumps({"alg": "HS256", "kid": "key-1"}).encode())
        for secret in (certs("key-1"), N.to_bytes(256, "big"), number(N).encode()):
            signature = hmac.digest(secret, f"{head}.{body}".encode(), "sha256")
            self.refused(f"{head}.{body}.{text(signature)}", "not signed with RS256")
        self.refused(token(header={"alg": "RS256", "kid": "key-1", "crit": ["exp"]}), "not signed with RS256")

    def test_the_claims_must_be_for_us_and_for_now(self):
        for changes, why in [
            ({"aud": ["other"]}, "another application"), ({"aud": "other"}, "another application"),
            ({"aud": []}, "another application"), ({"aud": None}, "another application"),
            ({"iss": "https://evil.cloudflareaccess.com"}, "another team"), ({"iss": None}, "another team"),
            ({"exp": NOW}, "expired"), ({"exp": None}, "expired"), ({"exp": str(NOW + 60)}, "expired"),
            ({"nbf": NOW + 61}, "not valid yet"),
        ]:
            with self.subTest(changes):
                self.refused(token(**changes), why)
        for changes in ({"aud": "0123456789abcdef"}, {"aud": ["x", "0123456789abcdef"]}, {"exp": NOW + 1}, {"nbf": NOW + 60}):
            with self.subTest(changes):
                self.access.check(token(**changes))

    def test_what_is_not_a_token_is_refused(self):
        good = token()
        for bad in (None, "", "abc", "a.b", "a.b.c", good + ".x", good + "=", good.replace(".", " ", 1), "ada@example.org",
                    f"{text(b'[]')}.{text(b'{}')}.AAAA", f"{text(b'{' * 9000)}.{text(b'{}')}.AAAA"):
            with self.subTest(str(bad)[:20]), self.assertRaises(Refused):
                self.access.check(bad)


class Keys(unittest.TestCase):
    def setUp(self):
        self.clock, self.asked, self.answer = Clock(), 0, certs("key-1")
        self.access = Access("example", "0123456789abcdef", fetch=self.fetch, clock=self.clock)

    def fetch(self):
        self.asked += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def token(self, kid):
        return token(header={"alg": "RS256", "kid": kid}, exp=NOW + 10**6)

    def test_a_new_key_works_soon_and_an_old_one_stops(self):
        self.access.check(self.token("key-1"))
        self.access.check(self.token("key-1"))
        self.assertEqual(self.asked, 1)
        self.answer = certs("key-2")
        self.clock.now += 61
        self.access.check(self.token("key-2"))
        with self.assertRaisesRegex(Refused, "key is unknown"):
            self.access.check(self.token("key-1"))

    def test_an_unknown_key_asks_cloudflare_at_most_once_a_minute(self):
        self.access.check(self.token("key-1"))
        for _ in range(50):
            self.clock.now += 1
            with self.assertRaisesRegex(Refused, "key is unknown"):
                self.access.check(self.token("made-up"))
        self.assertEqual(self.asked, 1)
        self.clock.now += 11
        with self.assertRaises(Refused):
            self.access.check(self.token("made-up"))
        self.assertEqual(self.asked, 2)

    def test_a_dropped_key_stops_after_an_hour_also_without_new_keys_in_use(self):
        self.access.check(self.token("key-1"))
        self.answer = certs("key-2")
        self.clock.now += 3601
        with self.assertRaises(Refused):
            self.access.check(self.token("key-1"))

    def test_the_keys_stay_while_cloudflare_does_not_answer(self):
        self.access.check(self.token("key-1"))
        for answer in (OSError("down"), b"<html>", b"{}", b'{"keys": [{}]}'):
            self.answer = answer
            self.clock.now += 3601
            self.access.check(self.token("key-1"))
        self.assertEqual(self.asked, 5)

    def test_without_any_keys_nobody_gets_in(self):
        self.answer = OSError("down")
        with self.assertRaisesRegex(Refused, "key is unknown"):
            self.access.check(self.token("key-1"))

    def test_a_short_key_is_not_used(self):
        self.answer = certs("key-1", n=N >> 1024)
        with self.assertRaisesRegex(Refused, "key is unknown"):
            self.access.check(self.token("key-1"))


if __name__ == "__main__":
    unittest.main()
