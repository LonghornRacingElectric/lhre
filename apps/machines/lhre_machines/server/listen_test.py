"""The site as a browser and the tunnel see it."""

import gzip
import http.client
import json
import pathlib
import re
import tempfile
import threading
import unittest

from lhre_machines.server import listen
from lhre_machines.server.access import Refused
from lhre_machines.server.for_tests import SITE, Clock, Running, example, job


def site_folder(test):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    web = pathlib.Path(folder.name) / "web"
    for name, text in {"web/index.html": "<p>Machines</p>", "web/now.js": "let a;" * 300, "web/fonts/a.woff2": "font",
                       "web/logic.test.js": "test", "web/notes.py": "code", "secret.txt": "outside"}.items():
        path = pathlib.Path(folder.name) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return web


def who(headers):
    """Lets in who has the right word. access_test.py has the real check."""
    if headers.get("Cf-Access-Jwt-Assertion") != "good":
        raise Refused("no Cloudflare Access signature")
    return "ada@example.org"


class Site(unittest.TestCase):
    def setUp(self):
        self.running = Running(self, who=who, files=listen.read_site(site_folder(self)))

    def ask(self, path, method="GET", body=None, **headers):
        headers = {"Cf-Access-Jwt-Assertion": "good", **{k.replace("_", "-"): v for k, v in headers.items()}}
        return self.running.ask(self.running.site, method, path, body, headers)

    def test_nothing_answers_without_the_signature(self):
        for path in ("/", "/now.js", "/api/v1/now", "/api/v1/me", "/nothing"):
            for headers in ({}, {"Cf-Access-Authenticated-User-Email": "ada@example.org"}, {"Cf-Access-Jwt-Assertion": "bad"}):
                with self.subTest(path=path, headers=headers):
                    status, _, body = self.running.ask(self.running.site, "GET", path, headers=headers)
                    self.assertEqual((status, json.loads(body)["error"]), (403, "no Cloudflare Access signature"))

    def test_a_post_without_the_signature_changes_nothing(self):
        for what in ("claim", "release"):
            status, _, body = self.running.ask(self.running.site, "POST", f"/api/v1/machines/red-mesa/{what}", b"{}", {
                "Content-Type": "application/json", "Origin": SITE, "Cf-Access-Authenticated-User-Email": "ada@example.org"})
            self.assertEqual((status, json.loads(body)["error"]), (403, "no Cloudflare Access signature"))

    def test_me_is_the_person_of_the_signature(self):
        body = self.ask("/api/v1/me", Cf_Access_Authenticated_User_Email="eve@example.org")[2]
        self.assertEqual(json.loads(body), {"email": "ada@example.org", "person": "Ada Park", "names": ["Ada Park"]})

    def test_pages_and_files(self):
        for path in ("/", "/jobs", "/how", "/use", "/jobs?state=failed", "/m/hil", "/j/hil-430", "/index.html"):
            with self.subTest(path):
                status, headers, body = self.ask(path)
                self.assertEqual((status, headers["Content-Type"], body), (200, "text/html; charset=utf-8", b"<p>Machines</p>"))
        status, headers, body = self.ask("/fonts/a.woff2")
        self.assertEqual((status, headers["Content-Type"], body), (200, "font/woff2", b"font"))

    def test_no_path_leads_out_of_the_site(self):
        for path in ("/../secret.txt", "/..%2fsecret.txt", "/%2e%2e/secret.txt", "//secret.txt", "/fonts/../../secret.txt", "/..\\secret.txt",
                     "/m/../../secret.txt", "/%00", "/C:/Windows/win.ini", "/etc/passwd", "/notes.py", "/logic.test.js", "/fonts", "/fonts/", "/x"):
            with self.subTest(path):
                status, _, body = self.ask(path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"outside", body)

    def test_each_answer_has_the_security_headers(self):
        calls = [self.ask("/"), self.ask("/api/v1/now"), self.ask("/nothing"), self.ask("/", "DELETE"), self.ask("/", "POST", b"x"),
                 self.running.ask(self.running.site, "GET", "/")]
        for status, headers, _ in calls:
            with self.subTest(status):
                policy = headers["Content-Security-Policy"]
                self.assertIn("default-src 'none'", policy)
                self.assertIn("frame-ancestors 'none'", policy)
                self.assertNotIn("unsafe", policy)
                self.assertEqual((headers["X-Content-Type-Options"], headers["Referrer-Policy"]), ("nosniff", "no-referrer"))
        self.assertTrue(all("private" in headers["Cache-Control"] for status, headers, _ in calls[:3]))
        self.assertEqual([status for status, *_ in calls], [200, 200, 404, 501, 415, 403])

    def test_gzip_and_etag(self):
        status, headers, packed = self.ask("/now.js", Accept_Encoding="gzip, br")
        self.assertEqual((headers["Content-Encoding"], gzip.decompress(packed)), ("gzip", b"let a;" * 300))
        self.assertIsNone(self.ask("/now.js")[1]["Content-Encoding"])
        for tag in (headers["ETag"], headers["ETag"].removeprefix("W/"), f'"x", {headers["ETag"]}'):
            status, again, body = self.ask("/now.js", If_None_Match=tag)
            self.assertEqual((status, body, again["ETag"]), (304, b"", headers["ETag"]))
        self.assertEqual(self.ask("/now.js", If_None_Match='W/"old"')[0], 200)

    def test_an_unchanged_job_is_not_sent_again_and_a_changed_one_is(self):
        self.running.send("job", job(3, started_at=None, state="queued"))
        tag = self.ask("/api/v1/jobs/hil-3")[1]["ETag"]
        self.assertEqual(self.ask("/api/v1/jobs/hil-3", If_None_Match=tag)[0], 304)
        self.running.send("job", job(3, started_at=None, state="queued", rev=8, title="new"))
        self.assertEqual(self.ask("/api/v1/jobs/hil-3", If_None_Match=tag)[0], 200)

    def test_an_error_is_never_a_304(self):
        tag = self.ask("/api/v1/jobs/none")[1]["ETag"]
        self.assertEqual(self.ask("/api/v1/jobs/none", If_None_Match=tag)[0], 404)

    def test_one_connection_serves_many_requests(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.running.site.server_port, timeout=10)
        self.addCleanup(connection.close)
        etag = None
        for path in ("/", "/api/v1/now", "/nothing", "/now.js", "/now.js", "/api/v1/me"):
            connection.request("GET", path, headers={"Cf-Access-Jwt-Assertion": "good", **({"If-None-Match": etag} if etag else {})})
            answer = connection.getresponse()
            etag = answer.headers["ETag"]
            answer.read()
            self.assertIsNotNone(connection.sock)

    def test_a_get_with_a_body_cannot_hide_a_second_request(self):
        hidden = b"GET /api/v1/me HTTP/1.1\r\nHost: x\r\n\r\n"
        status, headers, _ = self.ask("/", body=hidden)
        self.assertEqual((status, headers["Connection"]), (400, "close"))

    def test_text_from_a_machine_stays_data(self):
        self.running.send("job", job(3, title="<script>alert(1)</script>"))
        _, headers, body = self.ask("/api/v1/jobs/hil-3")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(body)["title"], "<script>alert(1)</script>")

    def test_a_fault_of_the_server_says_so_and_the_next_call_works(self):
        self.running.view.me = lambda email: 1 / 0
        handle, self.running.site.handle_error = self.running.site.handle_error, lambda *_: None
        self.addCleanup(setattr, self.running.site, "handle_error", handle)
        status, _, body = self.ask("/api/v1/me")
        self.assertEqual(status, 500)
        self.assertNotIn(b"division", body)
        self.assertEqual(self.ask("/api/v1/now")[0], 200)


class RealSite(unittest.TestCase):
    def test_the_files_of_the_site_need_nothing_that_the_policy_forbids(self):
        files = listen.read_site()
        for path, answer in files.items():
            if answer.kind.startswith("text/html"):
                with self.subTest(path):
                    text = answer.body.decode()
                    self.assertNotRegex(text, r"(?i)<style|\sstyle=|\son\w+=|<script(?![^>]*\ssrc=)|(src|href)=\"(https?:)?//")
                    for name in re.findall(r'(?:src|href)="(/[^"#?]*\.\w+)"', text):
                        self.assertIn(name, files)


class Overview(unittest.TestCase):
    def test_many_calls_in_three_seconds_make_one_answer(self):
        clock, built = Clock(0), []
        cached = listen.Cached(lambda: built.append(1) or len(built), 3, clock)
        threads = [threading.Thread(target=cached.get) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((cached.get(), len(built)), (1, 1))
        clock.now = 2.9
        self.assertEqual(cached.get(), 1)
        clock.now = 3
        self.assertEqual(cached.get(), 2)

    def test_now_is_kept_for_three_seconds(self):
        self.assertEqual(listen.overview_of(None).seconds, 3)
        self.assertEqual(set(example("now.json")) - {"schema", "at", "machines", "jobs", "attention", "ci"}, set())


if __name__ == "__main__":
    unittest.main()
