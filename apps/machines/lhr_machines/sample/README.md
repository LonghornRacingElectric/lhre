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
| `large_folders.py` | Folders over 10 GB, one look each night |
| `about.py` | What the machine is |

## Know this before you change it

- The sum of the owners is the measured load of the machine. A test holds it.
- A group can end between two reads. `files.read` gives None then.
- A short process can end between two looks at the processes. Its CPU time still
  counts, but its name can be missing.
- It reads the public keys in `authorized_keys` for the comment of a key. That
  comment says which person or agent logged in. It never reads a private key.
- On hil it uses 0.3% of one thread, and on the Orin 0.04% (Dec 31, 2026). Measure
  again after a change. On the Orin it runs beside the car stack.
