# The collector

It measures the load of a machine and says who causes it: a filed job, CI, work
that nobody filed, or the system. [CONTRACT.md](../../CONTRACT.md#sample-sample)
has the records.

## How it splits the load

Linux counts the CPU time of each control group (cgroup v2). Each login, each
container, each service and each of our jobs is a group of its own. So the
collector reads a few hundred small files each 10 s, and it does not miss a
process that lives for one second. It looks at single processes only each 30 s,
for the titles and the commands.

| File | What it has |
| --- | --- |
| `sampler.py` | One sample and one list of work. `agentd` calls it |
| `cgroups.py` | Time and memory for each group, and who owns it |
| `processes.py` | The title and the commands of a group |
| `logins.py` | From which computer and by whom a login came |
| `containers.py` | The names of containers, from the socket of Docker |
| `hardware.py` | Temperature, GPU, power and the clocks of the Orin |
| `large_folders.py` | The 30 largest folders in the config list `folders`, one look each night |
| `about.py` | What the machine is |
| `files.py` | All reads: kernel files, files of a user, and local services |

## Know this before you change it

- The sum of the owners is the measured load of the machine. A test holds it.
- A group can end between two reads. `files.read` gives None then.
- A short process can end between two looks at the processes. Its CPU time still
  counts, but its name can be missing.
- On hil it uses 0.3% of one thread, and on the Orin 0.04% (Dec 31, 2026). Measure
  again after a change. On the Orin it runs beside the car stack.

## Root reads what users write

The collector runs as root, and each user decides what it finds: names of
processes and folders, control groups, and their own `authorized_keys`. Keep
these rules when you add a reading:

- Read a file in the folder of a user only with `files.read_of_user`. It follows
  no link and never waits for a pipe.
- Give each list and each walk a limit. The load comes from the counter of the
  group, so a limit costs only names.
- Send each text through `files.plain`.
- Put a new value into `Sampler._part`. A fault then costs only that value, and the
  site shows one event.

The kernel can hold the reader of a command line, because the process holds its
memory. So a thread reads the command lines, and nobody waits for it longer than
1 s. On the Orin, `short_commands = true` leaves the command lines alone.

## How far you can trust a name

The person of a login comes from the fingerprint of the ssh key that `sshd`
accepted, or from the Tailscale account of the computer. Both are in the config
list `people`. This command shows the fingerprint and the comment of each key:

```bash
ssh-keygen -lf ~/.ssh/authorized_keys
```

The comment of a key is only a label on the site. On an account that many people
share, each of them can change it. A user can still fake these things:

- **Everything**, with sudo or as a member of the group `docker`.
- **The login of somebody else on the same Linux account.** They can start a program
  in the `tmux` of the other person, or use a key while its agent is forwarded.
- **The title of the work**, with the name of a folder or a program.
- **A service.** If `services` has `login:PM2*`, a program with that name counts as
  system. So use this only on a machine where nobody starts other work.

A name on the site says who probably did it. It is not a proof.
