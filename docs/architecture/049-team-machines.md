# ADR-049: Each team machine has its own queue, and the site only shows

- **Status:** Accepted; supersedes [ADR-019](019-hil-job-service.md)
- **Date:** 2026-12

## Context

[ADR-019](019-hil-job-service.md) made a dashboard with a form that starts one
of three reviewed workloads on hil. It ran 16 jobs on Nov 14 and 15, and none in
the six weeks after that. In the same time, agents started hundreds of simulations on hil and on the Jetson over ssh.
Nobody saw whose they were. Timing runs disturbed each other, and agents asked
`who` and `pgrep` before each start, and were sometimes wrong.

A list of allowed workloads protects a machine from people who have no access to
it. Each person and agent who starts work here has ssh and sudo already.

## Decision

- Each command can be a job. `lhre` starts it, on the machine or over the ssh
  access that the person has. There is no list of workloads.
- Each machine has its own queue. It works without the server and without the other
  machines. `--on any` picks the machine when a person files the job, and the job
  stays there.
- systemd owns each job, in a control group of its own. Our programs can stop or
  change at any time, and the jobs go on.
- After a restart of a machine, the jobs that waited go on. What ran is lost, and
  does not start again by itself.
- On the computer of the car, the car comes first. Its service starts when all jobs
  are gone.
- The queue is first come, first served. It counts only filed jobs. Measured
  load never blocks a job and never changes who may use a machine.
- A collector on each machine measures all load, also of work that nobody filed,
  and sends it to one server. All members see all of it, also personal projects.
- The site shows, and does not start work. Its one button claims a computer that
  people sit at, and our jobs give way there.
- The part with root rights has no network. The server holds no key to a
  machine.
- Python's standard library, one SQLite file and plain JavaScript. There is no
  build step and no package on a machine.
- Cloudflare Access is the only sign-in for now. The server checks its signature on
  each request. Its free plan has 50 users. When all our sites have one sign-in, this
  one takes it too, in `server/access.py`.
- A lent machine, such as the laptop of a member, follows the same rules. Everybody
  can close or open each machine with a name and a reason. We trust each other with
  that. The owner takes the machine out at any time with `lhre leave`. Only the install
  and that command need `sudo`, so other members do not need it there. The site shows
  the load of a lent machine too, and `short_commands` keeps its commands short. A
  laptop that goes to sleep is offline on the site, and its jobs go on when it wakes.

[apps/machines](../../apps/machines/README.md) has the parts, and
[CONTRACT.md](../../apps/machines/CONTRACT.md) has the formats and the rules.

## Alternatives considered

- **Keep the form and add workloads.** Each new study would need a reviewed
  change first. Agents would go on to use ssh.
- **Slurm or Nomad.** Both take a machine over and need a controller. They do not
  show work that runs beside them, and here that is most of the work. A car
  computer and an office workstation do not fit in a cluster.
- **HTCondor.** It is made for desktops that people lend: it suspends or stops a job
  when somebody touches the keyboard, it can empty a machine before it leaves, and
  it picks the machine for a job. We did not try it. It needs a central manager that
  decides what starts, and its daemons on each machine and on the computer of each
  person who files a job. It knows how much load is not its own, but not whose it is
  or when it ends, and that question started this project. The page, the collector and
  the notice on the screens would still be ours. If the queue costs us more time than
  the collector, look at HTCondor again and keep the page.
- **Prometheus with Grafana.** It shows load, but not whose it is, when it ends
  or what waits. It is also two more services on the telemetry server.
- **Let measured load block the queue.** One program that nobody filed could then
  stop all jobs for days. The site and the command show it, and people decide.

## Consequences

- A person who ignores `lhre` can still start work over ssh. The site shows it as
  unfiled, with the login that started it.
- Every member can read each command and log. A secret in a command can leak to
  the team, and `lhre` hides only those that it knows by name.
- We maintain our own queue, collector, server and site. In return, no machine
  needs a package, and each part has tests.
- An update is a command that a person types, for each machine.
