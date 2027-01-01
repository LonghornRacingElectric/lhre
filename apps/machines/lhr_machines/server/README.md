# Server of the machines tool

The server takes the records of all machines, keeps them in one SQLite file,
and answers the site, the agents and the machines. It runs on the telemetry
server, which is a production machine. So it has no packages to install, no
other database and one process. [CONTRACT.md](../../CONTRACT.md) has the
records and the API.

| File | What it does |
| --- | --- |
| `listen.py` | The two HTTP servers: the site with its API, and `/ingest` |
| `access.py` | The check of the Cloudflare Access signature |
| `ingest.py` | The token, the sizes and the fields of a batch |
| `store.py` | The SQLite file, its coarser load rows and what it drops |
| `view.py` | The answers of the API |
| `marks.py` | The mark that holds, and how somebody claims a computer on the site |
| `attention.py` | What needs a look, as one list of rules |
| `outside.py` | Who is online (Tailscale) and the CI runs (GitHub) |

## Run it

```bash
python3 -m lhr_machines.server token hil                     # a token for one machine
python3 -m lhr_machines.server serve /etc/lhr/server.toml
```

[testdata/server.toml](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/testdata/server.toml)
is an example config. `[tokens]` needs a token of its own for each machine and
for the bot, which has the name `bot`. `[[machine]]` describes a machine without
a collector. The others describe themselves with `about`. A computer that people
sit at needs an entry with `yields = true` too. What a machine says about itself
gives it no rights. Restart the server after a change of the config.

The site listens on loopback, behind the Cloudflare tunnel. The address for
`ingest` is the tailnet address. The user of the server needs no rights. It can
run `tailscale status --json` without root. `site` is the address that people
open, such as `https://jobs.example.org`. Without it, the server does not start.

### On your own computer

`--development` turns the sign-in off. It works only when:

- The site listens on loopback.
- The file `~/.lhr-development-machine` holds the name of this computer.
- The request did not come through a proxy or a tunnel, and asks for
  `localhost`.

Never write that file on the telemetry server.

## Who may read

Each request to the site needs a valid `Cf-Access-Jwt-Assertion`, also from
loopback. The server checks the signature, the audience, the team and the
times. It ignores the plain email header, because anybody on the machine can
send that. It asks Cloudflare for the keys each hour, and at most once a minute
for a key that it does not know.

`who` in `__main__.py` is the only place that says who asks. A sign-in with
GitHub would replace it.

## Who may claim a computer

Each member who signed in can claim a computer with `yields`, and give back what
they claimed. This is the only thing that the site changes. Another web site
cannot do it in their name, because the server takes a `POST` only as JSON and
only with our own address in `Origin`.

- A claim never takes the computer from a person. The answer is 409 with their
  name.
- An exclusive job and a paused queue do not stop a claim. After the claim, the
  machine is open, also when the queue was paused before.
- The name comes from `[people]` in the config, else from the members of Slack,
  else from the email before the `@`. A claim can carry the name from the config
  or the one from Slack. Both belong to the same person, and `/me` shows them in
  `names`.

The bot sends the members of Slack with their emails. The emails stay in the
database and its backups. They are in no answer and no log. Only `/me` shows a
person their own.

## What a batch may do

- A batch can come two times. The first sample of a time stays, and the job
  with the highest `rev` stays.
- A bad record does not stop the others. The answer names it in `refused`, and
  the log of the server too. `push` then deletes it.
- A machine can send only its own records. Only a mark may name another
  machine.
- A record more than 5 minutes in the future is refused. It would stay the
  newest one.
- The token of a computer that people sit at can mark only that computer,
  because anybody there can read it.

## What it keeps

| Data | Kept |
| --- | --- |
| Load each 10 s, by owner and by job | 2 days |
| Load each 1 min | 30 days |
| Load each 10 min | 1 year |
| Work groups, one each minute | 7 days |
| Jobs with the last 64 kB of log, and marks | forever |
| Events | 1 year |

`/api/v1/machines/hil?at=1798483440` gives the work groups at that time.

Each coarse row holds the mean and the maximum. A new sample updates its minute
and its ten minutes at once, so a late sample needs no special care. A time
without samples stays a gap. Over 2 GB, the oldest load goes first, and never a
job.

Once a night, the server copies the whole file into the folder `backup` beside
it, and keeps the last 7 copies. With one year of data (see below), a copy has
329 MB, all 7 have 2.3 GB, and one takes 3.4 s. Nobody waits for it. To go back to one, stop the server, delete
`machines.sqlite-wal` and `machines.sqlite-shm`, copy the backup over
`machines.sqlite`, and start the server. The machines do not send old records
again.

A test on hil (Dec 31, 2026) had one year of synthetic data: three machines, 10
jobs a day and a full log for each job. The file had 329 MB. 10 people, 20
agents and 3 machines made 6 calls a second. The server used 67 MB of memory
and 17% of one thread, most of it for charts of a whole year. `/api/v1/now` is
made at most each 3 s.

## Test

```bash
cd apps/machines && python3 -m unittest discover -s lhr_machines/server -t . -p "*_test.py"
```

`access_test_key.json` is a throwaway key that OpenSSL made for the tests. It
opens nothing.
