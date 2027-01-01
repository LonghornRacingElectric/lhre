# Queue and runner

This page is for a person or an agent who changes how jobs wait, start or end
on a machine. [CONTRACT.md](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/CONTRACT.md)
has the rules and the record of a job. This page says how the code keeps them.

`agentd` is one process with one loop. It answers the sockets, calls
`Queue.tick()` each second, and writes records to the outbox. It runs on Linux
only.

| File | What is in it |
| --- | --- |
| `queue.py` | The rules, and what happens to a job from its start to its end |
| `calls.py` | The requests of people, one method for each `op` |
| `host.py` | The Beam machine: who sits there, and jobs that go back in the line |
| `systemd.py` | All contact with systemd, control groups, Docker and `/proc` |
| `store.py` | The records: SQLite on the disk, and the active jobs in `/run` |
| `untrusted.py` | Reads files that another user can change |
| `progress.py`, `estimate.py` | The printed lines of a job, and when it ends |
| `job_start.py`, `docker_wrapper.py` | Small programs that run inside a job |

## How a job runs

1. `submit` writes the command, the folder and the variables to a private file
   in `/run`. Then it writes the record.
2. systemd starts `job-start` as the person's Linux user, in the job's slice.
   `job-start` takes the private file with a rename, deletes it, and becomes the
   command. A second start finds no file, so a job never runs two times.
3. When the main process is gone, `agentd` reads the exit code from systemd and
   stops the slice. This ends the containers and all other processes of the job.
4. What still runs after 30 s gets KILL.

Each change is first a record and then an act. After a crash, `agentd` compares
the records with what systemd says, and goes on. systemd keeps the exit code
until `agentd` has read it.

| This breaks | Then |
| --- | --- |
| `agentd` stops or crashes | Jobs run on. Nobody can file, and containers of a job that ends wait for `agentd` |
| The disk is full, or the database is broken | Jobs start and end. The answer has a `warning`, and the team sees an event |
| The machine restarts | All active jobs are `lost`. On the Beam machine, they go back in the line |

## Rules for a change

- **Never let systemd start a process in the group of a job.** Do not use
  `ExecStopPost`. systemd waits until the new process runs. In a frozen group
  that is never, and then systemd of the whole machine hangs. This happened on
  hil.
- **Never freeze a job that ends** (`Job.ending`). It could not end.
- Files in `/run/lhr/start/<n>`, in `~/lhr-jobs` and in `inbox/` belong to other
  users. Read them only with `untrusted.read`. Give a folder to its user as the
  last step.
- Python ignores SIGPIPE, and a program that it starts does too. `job-start` and
  the wrapper switch that back.
- The linger setting must be on for each Linux user that files jobs:
  `loginctl enable-linger <user>`. Without it, Ubuntu deletes the files of the
  user in `/dev/shm` at the last logout, also while a job uses them.

## Limits

- The image of a `docker build` runs in the Docker service, outside the job. The
  log says so.
- The wrapper sees only `docker` from `PATH`. `sudo docker`, `/usr/bin/docker`
  and the Docker library of Python start containers outside the job.
- `adopt` moves the processes of a login into a job. A container or a service
  stays where it is, and the job follows it. So `--spare` does not lower its
  priority.
- `agentd` forgets at a restart that a CI job runs. An exclusive job can then
  start beside it.

## Test

```bash
cd apps/machines
python3 -m unittest discover -s lhr_machines/jobs -t . -p '*_test.py'
```

The tests use a fake systemd (`for_tests.py`). Before you change `systemd.py`,
`job_start.py` or the wrapper, also try the real ones on Linux. A second
`agentd` can run beside the installed one, with its own folder and names:

```bash
sudo systemd-run --unit=lhrtest-agentd -p WorkingDirectory=$PWD \
  python3 -m lhr_machines.agentd --root ~/lhrtest --config ~/lhrtest.toml --prefix lhrtest
```
