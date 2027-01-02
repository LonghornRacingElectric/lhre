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
| `ingest.py` | The token, the size of a batch, and who may send which record |
| `fields.py` | Each field of each record, with its type, range and length |
| `store.py` | The SQLite file, its coarser load rows, who may send, and what it drops |
| `view.py` | The answers of the API |
| `marks.py` | The mark that holds, and how somebody claims a computer on the site |
| `use.py` | How much of the time the machines are online and in use |
| `attention.py` | What needs a look, as one list of rules |
| `outside.py` | Who is online (Tailscale) and the CI runs (GitHub) |

## Run it

```bash
python3 -m lhre_machines.server serve /etc/lhre/server.toml
python3 -m lhre_machines.server add blue-hill SHA256          # a machine joins. `deploy.py --join` calls this
python3 -m lhre_machines.server end blue-hill                 # a machine is gone and could not say so
python3 -m lhre_machines.server token bot                     # a token for [tokens]
```

[testdata/server.toml](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/testdata/server.toml)
is an example config. `[tokens]` needs a token of its own for the bot, which has the
name `bot`, and for a computer that people sit at. `[[machine]]` describes a machine
without a collector. The others describe themselves with `about`. A computer that people
sit at needs an entry with `yields = true` too, and with `caps` if its queue has
limits, because Windows does not know them. What a machine says about itself
gives it no rights. Restart the server after a change of the config.

The site listens on loopback, behind the Cloudflare tunnel. The address for
`ingest` is the tailnet address. The user of the server needs no rights. It can
run `tailscale status --json` without root. `site` is the address that people
open, such as `https://jobs.example.org`. Without it, the server does not start.

### On your own computer

`--development` turns the sign-in off. It works only when:

- The site listens on loopback.
- The file `~/.lhre-development-machine` holds the name of this computer.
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

## Who may send

Each machine sends with a token of its own. The table `token` has the SHA-256 of it,
and never the token, so a copy of the database opens nothing. `[tokens]` in the config
still counts too. The server looks at the table for each batch. So a machine joins and
leaves without a restart, and `add` and `end` work while the server runs.

- A token that ended opens nothing, also if it is still in `[tokens]`. It never counts
  again.
- `add` refuses a second token for a name. Else a person with a typing error would
  replace a machine.
- A machine has left when it had a token and has none that counts. It is then in no
  answer, also if `[[machine]]` names it, and nobody can mark it. Its jobs, its load and
  its events stay in the file as long as those of each other machine.
- When a machine leaves, its jobs without an end become `lost`, and its mark becomes
  `open`. Else the next machine with this name would be closed.

`add` and `end` refuse a database of another version, because only the server changes
the tables. Run them as `lhre-server` or as root.

## What a batch may do

- A batch can come two times. The first sample of a time stays, and the job
  with the highest `rev` stays.
- A bad record does not stop the others. The answer names it in `refused`, and
  the log of the server names the first ten. `push` then deletes it. A bad
  `about` does not stop the records.
- The table in `fields.py` has each field. If you add a field to the contract, add
  it there. A field that is not there is dropped. A text that is too long is cut. A
  wrong type refuses the record. A number out of its range, or one that JSON cannot
  carry to a browser, such as `1e999`, becomes null.
- Only `id`, `machine`, `state` and `filed_at` can refuse a job. The record that
  says that a job ended comes once. So each other wrong value becomes null, and an
  end more than 2 years away becomes `unknown`. A mark with such an end is refused.
- A sample older than 2 days is refused, and work older than 7 days.
- A batch has at most 2,000 records and 8 MB. For more, the answer is 413.
- At most 48 connections are open, and 4 for each token. A machine has 10 s to
  send its token, and then 60 s for the body. When all 48 are open, the server
  closes the oldest one without a valid token, and takes the new one. All users
  and containers of a machine share its address, so an address gives no right. The
  site does the same with its 64 connections and the sign-in.
- A machine can send only its own records. Only a mark may name another
  machine.
- A record more than 5 minutes in the future is refused. It would stay the
  newest one.
- The token of a computer that people sit at can mark only that computer,
  because anybody there can read it. For the same reason, it cannot send `leave`.

## What it keeps

| Data | Kept |
| --- | --- |
| Load each 10 s, by owner and by job | 2 days |
| Load each 1 min | 30 days |
| Load each 10 min | 1 year |
| Work groups, one each minute | 7 days |
| Jobs with the last 64 kB of log | 2 years, at most 20,000 for each machine |
| Marks | The last 5,000 for each machine |
| Events | 1 year, at most 10,000 for each machine |
| What Tailscale said about each machine | 1 year, one row for each change |

`/api/v1/machines/hil?at=1798483440` gives the work groups at that time.

Each coarse row holds the mean and the maximum. A new sample updates its minute
and its ten minutes at once, so a late sample needs no special care. A time
without samples stays a gap.

No machine can push out the records of another one. Each one holds at most 250 MB
of logs, 100 MB of jobs and 100 MB of work groups. Then its own oldest ones go.
Old logs go before the jobs. Over 2 GB in all, the machine that holds the most
gives first: its oldest load and work, and then its logs.

`/api/v1/now` is what each machine gets back each 10 s, and `agentd` reads at most
8 MB. So it has at most 200 jobs and 400 kB of jobs for each machine. What runs
comes first, then the line, then jobs with a failure. `more` of a machine counts
the others. A list of jobs has the first 400 letters of a command. The page of one
job has all of it.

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

## Online and in use

`/api/v1/use` and `week` in `/now` count the time in three ways:

- **Watched:** samples came, or Tailscale answered. Only this time counts for
  `online`. While the server is down, nobody watches, until samples that waited
  come later.
- **Online:** samples came, or Tailscale said so.
- **Measured:** samples came. Only this time counts for `in_use` and `load`. So a
  collector that is silent does not make a machine idle.

Each row of the load says how many seconds its samples cover, and in how many of
them the machine was in use. The mean load of ten minutes could not tell it any
more. A sample covers the time since the one before, but at most 2 minutes, so a
machine that slept was not online. Once a minute, the server keeps what Tailscale
says, as one row for each time without a change.

A day is a day in Austin. A day that ended more than 2 days ago cannot change, so
the server counts it once and remembers it until it stops.

`up_since` comes from the event `boot`. Without one, it is the first sample with a
new `boot_id`. A machine that started before its collector came has null until its
next start.

## A change of the tables

The file has a version. At its start, the server changes an older file to the new
version, one version after the other. Each step is one transaction, so a stop in the
middle changes nothing. Before each step, it copies the file to
`backup/before-version-4.sqlite`, with the number of the new version. An older server
refuses the new file. To go back, use that copy, as with each backup.

If you change the tables again, write a real file of the old version into a test
first, as `version_2.sql` and `version_3.sql` are. Then add the step to `CHANGES`.

## Test

```bash
cd apps/machines && python3 -m unittest discover -s lhre_machines/server -t . -p "*_test.py"
```

`access_test_key.json` is a throwaway key that OpenSSL made for the tests. It
opens nothing.
