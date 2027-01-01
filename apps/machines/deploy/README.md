# Install, update and remove

`deploy.py` installs the commit that you have checked out, over your ssh. You
need sudo on the machine.

```bash
python apps/machines/deploy/deploy.py hil                     # a machine
python apps/machines/deploy/deploy.py telem-server --server   # the site and the bot
```

Run it again for an update. Jobs that run go on, because systemd owns them and
not our programs. The last three versions stay in `/opt/lhre`. To go back, check
out the old commit and deploy it.

There is no automatic update. A merge must not change a machine on which
somebody measures something. The site shows the version of each machine.

The version is a commit. A squash merge makes a new one, so the commit of a branch is
not on `main` afterwards. Deploy each machine again from `main` after the merge.

## A new machine

1. On the server, make a token: `sudo PYTHONPATH=/opt/lhre/current python3 -m
   lhre_machines.server token NAME`. Put the line in `/etc/lhre/server.toml` under
   `[tokens]`, and restart `lhre-machines-server`.
2. On the machine, write the token alone into `/etc/lhre/token`.
3. On the machine, write `/etc/lhre/machine.toml`. Start from the
   [example](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/testdata/machine.toml).
4. Deploy. Then type `lhre free` on the machine.
5. Look at its page on the site for some minutes. The sum of the load must be
   near `top`. Work of the system that shows as "unfiled" belongs in `services`.

Never put these files or a token in the repo. They have names and addresses.

| Key in `machine.toml` | Meaning |
| --- | --- |
| `name`, `role` | The name that people use, and one line on what it is for |
| `server` | The address of `ingest` on the tailnet. An IP address, not a name |
| `takes_jobs` | If the queue runs here |
| `interval` | Seconds between two samples. 10, and 60 on the Orin |
| `short_commands` | `true`: show only the names of programs. Set it on the Orin, because a look at full command lines can delay a real-time node |
| `services` | Names of services and containers that count as system. `*` is allowed. `login:PM2*` names programs that run in a login, as PM2 does |
| `people` | Tailscale login or fingerprint of an ssh key, and the person. `ssh-keygen -lf ~/.ssh/authorized_keys` lists the fingerprints |
| `computers` | Address of a computer, and its name, when Tailscale does not give it |
| `folders` | Folders whose large subfolders the site lists |
| `caps` | Limits for jobs ([CONTRACT.md](../CONTRACT.md#queue-rules), rule 9) |
| `ci_user` | The user of the CI runner, if this machine has one |
| `stop_when_unit` | Another service that needs the whole computer. On the Orin: `lhr-car.service`. Its start waits until all jobs are gone, for 10 s at most, and `agentd` sleeps while it runs |

`server.toml` has an
[example](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/testdata/server.toml)
too. The bot has its own file `/etc/lhre/bot.toml`
([example](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/machines/testdata/bot.toml))
and its own Linux user. It runs only if that file and `/etc/lhre/slack-token` exist.
It writes in `#beam-machine` only with `beam_posts = true`.

## Remove it

```bash
python apps/machines/deploy/deploy.py hil --remove
```

To switch it off for a while: `sudo systemctl stop lhre-machines.target`. Jobs go
on in both cases.

`--remove` leaves `/etc/lhre`, with the token, and the records in `/var/lib/lhre`. So
the next install goes on as before. To take a machine out for good, use `lhre leave`.

## When something is wrong

| You see | Do this |
| --- | --- |
| The site shows a machine as silent | `systemctl status lhre-agentd lhre-push`, then `journalctl -u lhre-push -n 50` |
| `lhre` says that it cannot reach `agentd` | `journalctl -u lhre-agentd -n 50` |
| The server refused a record | The log of `lhre-push` has the reason. The record stays in `/var/lib/lhre/outbox` as `.refused`, or as `.broken` after a power cut. It is a fault in our code: open an issue |
| The site says 403 | The sign-in of Cloudflare has ended, or `[access]` in `server.toml` is wrong |
| A disk is full | `/var/lib/lhre` keeps at most 50 MB of load and one record for each job while the server is away |

`lhre-push` may open connections only to the address of `server`. After you
change that address, deploy again.
