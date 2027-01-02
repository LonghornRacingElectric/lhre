# The `lhre` command

`lhre` files, watches and stops work on the team's machines. This page is for a
person who writes a script around it or changes its code. To use it, read the
[run-on-team-machines](../../../../docs/skills/run-on-team-machines/SKILL.md)
skill or type `lhre --help`.

## How it works

On a machine, `lhre` sends each request to the socket of `agentd`
([CONTRACT.md](../../CONTRACT.md#socket-calls)). `agentd` has the queue and
the rules. The command only checks what you typed.

On a laptop, `lhre --on hil ...` runs `lhre` on hil over your own ssh. ssh joins
the words of a remote command, and a shell on hil splits them again. That loses
quotes. So the remote command is always `lhre _there`, and your words go to it as
JSON on stdin. `lhre shell` needs stdin for the terminal, so there the JSON goes
as one word in base64.

The laptop needs Python, ssh and no other package. It sends its saved name
(`~/.config/lhre/me`), the name of the tool that calls, and the files of
`--send`. It does not send its environment variables. All clock times are made
on the machine, because Python on Windows has no time zones.

`lhre run --on any` first asks one machine for all machines and all jobs, and takes the
one where the job starts first. This is a forecast, because the queue there decides. If
somebody is faster, the job waits in line.

`lhre leave` runs on the machine that leaves, and waits there for the last job. Then it
calls `install.sh leave` with `sudo`, and that calls `lhre _left` as root, which tells
the server. If you stop `lhre leave` while it waits, nothing of it goes on, and the
machine stays closed.

| File | What it has |
| ---- | ----------- |
| `words.py` | The flags, and the errors that show the correct command |
| `laptop.py`, `ssh.py` | The laptop's side, and the connection |
| `choose.py` | Which machine `--on any` takes, and what the others lack |
| `machine.py`, `link.py` | The commands on the machine, and the socket |
| `when.py`, `text.py` | Times and sizes, and the lines that a person reads |
| `fake_agentd.py` | A small `agentd` for the tests |

## Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | The command did its work. For `wait` and `run --wait`: the job finished, and no run failed |
| 2 | The command was not right, or was refused. Nothing happened |
| 124 | `wait --for`: the time is over, and the job still runs |
| 255 | No contact with the machine or with `agentd`. A job there goes on |
| other | `wait` and `run --wait`: the exit code of the job. It is 1 if the job was stopped or lost, or if it exits with 0 and some of its runs failed |

A job can exit with 2, 124 or 255 too. `--json` shows which of the two it is:
a job has `state`, and an error of `lhre` has `error`.

## JSON

With `--json`, each command prints one line with one object. The fields of a
job, a mark and a machine are those of [CONTRACT.md](../../CONTRACT.md).

| Command | Object |
| ------- | ------ |
| `run`, `adopt`, `wait`, `stop`, `pause`, `resume`, `end` | The job, without `log_tail`. `run --wait` prints it once, at the end |
| `show` | The job, with `log_tail` |
| `jobs` | `{"jobs": [...]}`, without `log_tail` |
| `free` | `{"machines": [...]}`, without `spark` |
| `close`, `reserve`, `open`, and `pause` or `resume` of a machine | The mark |
| `log` | `{"id", "text", "ended"}` |
| `leave` | `{"left": true, "text"}`. `text` is what `install.sh` printed |
| `me` | `{"person"}`. It is null if no name is saved |
| An error | `{"error", "fix", "hint"}`. `fix` is the correct command, or null |

## Limits

- `lhre` takes the name that you type. It does not prove who you are. `agentd`
  records the ssh login beside it.
- `--send` copies files of at most 50 MB in all, and no folders. In scripts, it
  changes Windows line endings to those of Linux. With `-C`, it refuses to
  replace a file that has other content, unless you add `--overwrite`.
- All that a job starts ends with the job, so `lhre` cannot deploy a service.
- `lhre log` reads at most the last 1 MB, and says so if you asked for more lines
  than that has. `-n 0` shows the whole log.
- An end can be at most 2 years away.
- `--on any` says on stderr which machine it took. Without `-c` and `--mem`, it counts the
  job as a quarter of each machine. The machine itself can take the numbers of the last
  job with this command, so there the job can still wait.
- Text of other people loses its control characters before it reaches your
  terminal. That includes colors in a log. With `--json` it stays as it is.
- Windows PowerShell 5.1 removes double quotes inside a word before `lhre` sees
  them. `lhre` finds this only for `bash -c`. Put such a command in a script.
- Git Bash changes `/data/x` to a path of Windows. `lhre` changes it back, but
  not `/tmp/x` and `/c/x`. It refuses those and says what to type.
- `wait` goes on for 30 minutes without a connection, and for 10 minutes
  without `agentd`. Then it exits with 255.

## Test it

```bash
cd apps/machines
python3 -m unittest discover -s lhre_machines/cli -t . -p '*_test.py'
```

On Windows, only the tests of the times run, because Python has no Unix sockets
there. The other tests start the real command against `fake_agentd.py`, also
through a small `ssh` that joins the words as the real one does.
