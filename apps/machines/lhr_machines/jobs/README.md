# Queue and runner

This page is for a person or an agent who changes how jobs wait, start or end
on a machine. [CONTRACT.md](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/CONTRACT.md)
has the rules and the record of a job. This page says how the code keeps them.

`agentd` is one process with one loop. It answers the sockets, calls
`Queue.tick()` each second, and writes records to the outbox. It runs on Linux
only.

| File | What is in it |
| --- | --- |
| `door.py` | The form of each request: each field with its type, range and length |
| `queue.py` | The rules, and what happens to a job from its start to its end |
| `calls.py`, `filing.py` | The requests of people, one method for each `op`, and what a new job must say |
| `host.py` | The Beam machine: who sits there, and jobs that go back in the line |
| `systemd.py` | All contact with systemd, control groups, Docker and `/proc` |
| `store.py` | The records: SQLite on the disk, and the active jobs in `/run` |
| `untrusted.py` | Reads files that another user can change |
| `progress.py`, `estimate.py` | The printed lines of a job, and when it ends |
| `job_start.py`, `docker_wrapper.py` | Small programs that run inside a job |

## How a job runs

1. `submit` writes the command, the folder and the variables to a private file
   in `/run/lhr/start`. Then it writes the record.
2. systemd starts `/var/lib/lhr/lib/job-start` as the person's Linux user, in the
   job's slice. `job-start` takes the private file with a rename, deletes it, and
   becomes the command. A second start finds no file, so a job never runs two
   times. The programs are not in `/run`, because Ubuntu 24.04 starts nothing
   from there.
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
| The machine shuts down | `agentd` does nothing from that moment on. Else it would see each end as a failure |
| Somebody sets the clock | Nothing. `Queue._ticks` measures each duration, and not the time of day |
| `stop_when_unit` runs (the car on the Orin) | `agentd` closes all its files and sockets, and looks at one file each 10 s. Then it starts again. Jobs run on |

## What one person can take

`agentd` is root, and all people of a machine share its one loop. So no person, job
or log may take more than a share. One Linux user can have 1000 jobs that wait or
run, 32 MB for the start of those that wait, 200 open connections and 48 MB of
requests and answers.

- `agentd` reads at most 1 MB and 500 progress lines of each log in a tick. If a
  job prints more than 20 MB ahead, `agentd` skips to the end of the log. The
  progress lines between are lost.
- Anybody may stop a job. So a person can `adopt` only processes of their own, from
  their own logins. A container needs a member of the group `docker`. Only root can
  file a service.
- 1000 jobs in the line cost less than 1% of a thread. Only the first 20 show a
  full reason and an estimate. Each other one names only the job before it, so that
  a start does not change all records.

## Rules for a change

- **Never let systemd start a process in the group of a job.** Do not use
  `ExecStopPost`. systemd waits until the new process runs. In a frozen group
  that is never, and then systemd of the whole machine hangs. This happened on
  hil.
- **Never freeze a job that ends** (`Job.ending`). It could not end.
- **Put each new field into `OPS` in `door.py`.** No other code checks a type. A
  method in `calls.py` gets each field of its call, and None if it was not given.
- Measure a duration with `_ticks`, and use `_clock` only for a time that people read.
- Files in `/run/lhr/start/<n>`, in `~/lhr-jobs` and in `inbox/` belong to other
  users. Read them only with `untrusted.read`. Give a folder to its user as the
  last step.
- Python ignores SIGPIPE, and a program that it starts does too. `job-start` and
  the wrapper switch that back.
- At the first job of a Linux user, `agentd` runs `loginctl enable-linger`. Without
  it, Ubuntu deletes the files of the user in `/dev/shm` at the last logout, also
  while a job uses them.

## Limits

- The image of a `docker build` runs in the Docker service, outside the job. The
  log says so.
- The wrapper sees only `docker` from `PATH`. `sudo docker`, `/usr/bin/docker`
  and the Docker library of Python start containers outside the job.
- Compose makes a running container again when it starts in another control group. So
  the wrapper refuses `docker compose up` when the project runs outside the job.
  Never deploy a service with `lhr`: it would end with the job.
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
