import json
import pathlib
import time
import unittest

from lhre_machines import contract

EXAMPLES = pathlib.Path(__file__).parent / "testdata"


def example(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


class Secrets(unittest.TestCase):
    def test_the_value_of_a_secret_is_hidden(self):
        for command, text in [
            (["psql", "--password=a b"], "psql --password=***"),
            (["env", "API_TOKEN=abc", "x"], "env API_TOKEN=*** x"),
            (["curl", "-H", "Authorization: Bearer abc"], "curl -H 'Authorization: Bearer ***'"),
            ("curl --token abc -v", "curl --token *** -v"),
            ("x --api-key 'a b' y", "x --api-key *** y"),
            ("echo password: abc", "echo password: ***"),
            ("psql postgres://ada:abc@db:5432/x", "psql postgres://ada:***@db:5432/x"),
            ("sshpass -p abc ssh hil", "sshpass -p *** ssh hil"),
            (["sshpass", "-p", "a b", "ssh", "hil"], "sshpass -p *** ssh hil"),
            (["bash", "-c", "export API_TOKEN='a b'; x"], "bash -c 'export API_TOKEN=***; x'"),
            (["bash", "-c", 'x --password "a \\" b" && y'], "bash -c 'x --password *** && y'"),
            (["x", "--password", "'a'"], "x --password ***"),
            (["x", "--token", "--abc", "-v"], "x --token *** -v"),
            ("x --token -abc -v", "x --token *** -v"),
            (["curl", "-d", '{"password": "abc", "n": 1}'], "curl -d '{\"password\": *** \"n\": 1}'"),
            ("curl -d {'api_key':'abc'}", "curl -d {'api_key':***}"),
            ("curl -u ada:abc http://x", "curl -u ada:*** http://x"),
            (["curl", "--user", "ada:a b", "http://x"], "curl --user ada:*** http://x"),
            ("curl -H 'Authorization: Basic abc='", "curl -H 'Authorization: Basic ***'"),
            (["x", "--key", "abc"], "x --key ***"),
            (["sshpass", "-pabc", "ssh", "-p", "22", "hil"], "sshpass -p*** ssh -p *** hil"),
            (["/usr/bin/sshpass", "-p", "abc", "ssh"], "/usr/bin/sshpass -p *** ssh"),
            (["curl", "-d", "user=a&password=ab&cd"], "curl -d 'user=a&password=***'"),
            (["sh", "-c", 'curl "x?password=ab&cd" && y'], "sh -c 'curl \"x?password=***\" && y'"),
            ("TOKEN=abc&& y", "TOKEN=***&& y"),
            (["git", "clone", "https://ghp_0123456789abcdefghijkl@github.com/x"], "git clone https://***@github.com/x"),
            ("PRIVATE_KEY=abc x", "PRIVATE_KEY=*** x"),
            ("PGPASS=abc x", "PGPASS=*** x"),
            ("x --passphrase=abc", "x --passphrase=***"),
            ("echo TOKEN='abc", "echo TOKEN=***"),
        ]:
            with self.subTest(command):
                self.assertEqual(contract.hide_secrets(command), text)

    def test_other_words_stay(self):
        for command in ["python token.py --n 20", "run --token --verbose", "bash tokenize.sh input",
                        "curl http://db:5432/a@b", "docker run -p 80:80 image", "docker run -u 1000:1000 image",
                        "train.py --passes 3 --keys a,b --monkey=x", "ssh -i ~/.ssh/id_key hil", "make keyboard=us",
                        "git clone ssh://git@github.com/x"]:
            with self.subTest(command):
                self.assertEqual(contract.hide_secrets(command), command)


class Kind(unittest.TestCase):
    def test_the_same_work_has_the_same_kind(self):
        kinds = {contract.kind_of(c) for c in ["bash ~/agents/a1/run.sh 5", "bash /home/x/run.sh 12"]}
        self.assertEqual(kinds, {"bash run.sh #"})

    def test_other_work_has_another_kind(self):
        self.assertNotEqual(contract.kind_of("bash run.sh orion"), contract.kind_of("bash run.sh lite"))
        self.assertEqual(contract.kind_of("/usr/bin/python3 ~/a/b.py out/ /"), "python# b.py out/ /")

    def test_a_very_long_command_takes_no_time(self):
        for command in ("a" * 200_000, "token" * 40_000, "token-" * 40_000, "a/" * 100_000, "token " * 40_000,
                        "--token=" * 30_000, "bearer " * 30_000, "://a:" * 40_000, "token=\"" * 30_000, " " * 200_000, "-u a:" * 40_000,
                        "'" * 200_000, "token='" * 30_000, "token=\\" * 30_000, "authorization: " * 20_000, "key" * 60_000,
                        "-u " * 60_000, "a b " * 50_000):
            with self.subTest(command=command[:10]):
                start = time.process_time()
                contract.kind_of(command)
                contract.hide_secrets([command])
                self.assertLess(time.process_time() - start, 1)

    def test_a_long_secret_is_hidden(self):
        self.assertEqual(contract.hide_secrets(f"run --token {'x' * 5000} -v"), "run --token *** -v")
        self.assertEqual(contract.hide_secrets(f"{'x' * 5000}_TOKEN={'y' * 5000}"), f"{'x' * 80}...{'x' * 74}_TOKEN=***")


class Records(unittest.TestCase):
    def test_the_examples_keep_the_contract(self):
        for job in example("now.json")["jobs"] + [example("job.json"), example("job_failed.json")]:
            with self.subTest(job["id"]):
                contract.check_job(job)
        for machine in example("now.json")["machines"]:
            if machine["sample"]:
                contract.check_sample(machine["sample"])

    def test_a_record_that_breaks_the_contract_is_refused(self):
        good = example("job.json")
        for change in [{"title": ""}, {"person": None}, {"state": "done"}, {"state": "finished"},
                       {"ended_at": 5}, {"notes": ["late"]}, {"end": {"kind": "soon"}}]:
            with self.subTest(change), self.assertRaises(contract.Invalid):
                contract.check_job({**good, **change})
        with self.assertRaises(contract.Invalid):
            contract.check_job({k: v for k, v in good.items() if k != "used"})

    def test_the_owners_of_the_load_add_up(self):
        sample = example("sample.json")
        sample["cpu"]["by_owner"]["unfiled"] += 1
        with self.assertRaises(contract.Invalid):
            contract.check_sample(sample)

    def test_a_new_job_shares_nothing_with_the_next_one(self):
        contract.new_job()["notes"].append("stalled")
        contract.new_job()["needs"]["threads"] = 4
        self.assertEqual(contract.new_job()["notes"], [])
        self.assertIsNone(contract.new_job()["needs"]["threads"])


if __name__ == "__main__":
    unittest.main()
