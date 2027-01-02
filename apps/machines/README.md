# Team machines

This tool shows what runs on the computers of the team, and it starts and
queues work on them. Use it in one of these ways:

| You want to | Read |
| --- | --- |
| Run a simulation, a build or a test on a team machine | The [run-on-team-machines](../../docs/skills/run-on-team-machines/SKILL.md) skill |
| See what runs now, or claim the Beam machine | The site, at the address in the topic of `#jobs-log` |
| Add a machine, take one out, update or repair the tool | [deploy](deploy/README.md) |
| Change it | This page, then [CONTRACT.md](CONTRACT.md) |

## Why

Agents and people started work over ssh with `nohup`. Nobody saw whose it was,
when it would end, or that two timing runs disturbed each other. The tool
before this one could start only three fixed kinds of work, from a form in a
browser. But agents start nearly all of our work, and each time it is another
script. So:

- Any command can be a job. The command line starts it, not the site.
- The site also shows work that nobody filed, because it uses the machine too.
- Load is measured. Who may use a machine is declared. The tool never mixes the
  two: a busy machine is not closed, and a closed machine can be idle.
- A program of ours can stop, and the jobs go on. systemd owns them.

[ADR-049](../../docs/architecture/049-team-machines.md) has the decision.

## Parts

```text
each machine                                telemetry server
 agentd (root, no network)                   server (site, API, SQLite)
   measures load, runs the queue               |            |
   writes records to a folder                  |            Cloudflare Access -> browser
 push (own user, network, no rights) --------> ingest
 lhre (the command)                             bot -> #jobs-log, #beam-machine
```

| Folder | What it has |
| --- | --- |
| [`lhre_machines/sample`](lhre_machines/sample/README.md) | The collector: load, and who causes it |
| [`lhre_machines/jobs`](lhre_machines/jobs/README.md) | The queue, and the start and the end of a job |
| `lhre_machines/agentd.py`, `push.py` | The two programs on a machine |
| [`lhre_machines/server`](lhre_machines/server/README.md) | The server |
| [`lhre_machines/web`](lhre_machines/web/README.md) | The site |
| [`lhre_machines/cli`](lhre_machines/cli/README.md) | The `lhre` command |
| `lhre_machines/bot` | The Slack bot |
| [`beam`](beam/README.md) | The Windows program for a computer that people sit at |
| [`deploy`](deploy/README.md) | Install, update and remove |
| [`testdata`](https://github.com/LonghornRacingElectric/lhre/tree/main/apps/machines/testdata) | One example of each record and config. The tests of all parts read them |

Python 3.12 and its standard library are the only need. The machines have
different systems, and one of them is the computer of a car. A package that we
do not install cannot break there.

## Security

- The part with all rights (`agentd`) has no network. The part with the network
  (`push`) has no rights.
- The server and the site hold no key to any machine. So a person who breaks
  into the server can read, and cannot start anything.
- Each machine has a token of its own, which never leaves it. The server has only the
  SHA-256. A machine can send only its own records, and can make only itself leave.
- A person who can use `lhre` can already use ssh to the same machine. The tool
  gives nobody new rights. A job runs as the Linux user that filed it.
- All members see each command, folder and log. `lhre` hides the values of
  secrets that it knows by their name. It cannot know each one. Do not put a
  secret in a command.

## Test

```bash
cd apps/machines
python3 -m unittest discover -p "*_test.py"      # Linux. Needs no root
node --test lhre_machines/web/*.test.mjs          # Node 22.7 or newer
```

Some tests need systemd or a Linux kernel. They skip themselves on other
systems, so a green run on Windows does not prove much.
