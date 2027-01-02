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

```bash
python apps/machines/deploy/deploy.py blue-hill --join --role "Simulation"
```

The name must be the one that `ssh` knows, because `lhre --on blue-hill` uses it too.
You need `sudo` without a password on the machine and on the server. The machine needs
Python 3.12 and systemd.

1. `deploy.py` makes a token on the machine. Only its SHA-256 goes to the server.
2. It writes `/etc/lhre/machine.toml`, installs the tool and waits until the server
   answers. If a step fails, repair the cause and type the same command again.
3. Look at the page of the machine on the site for some minutes. The sum of the load
   must be near `top`. Work of the system that shows as "unfiled" belongs in `services`.

`--threads`, `--memory`, `--services` and `--people` fill in the keys of the table below.
They count only the first time. After that, change the file on the machine, and restart
`lhre-agentd`. Never put this file or a token in the repo. It has names and addresses.

If the machine runs CI, add `ci_user`. Without it, a CI job of any pull request can file
and stop jobs there. `deploy.py` prints `DANGER` in that case.

The bot and the Beam machine still have a token in `[tokens]` of `server.toml`. Make one
with `sudo PYTHONPATH=/opt/lhre/current python3 -P -m lhre_machines.server token NAME`,
and restart `lhre-machines-server`.

| Key in `machine.toml` | Meaning |
| --- | --- |
| `name`, `role` | The name that people use, and one line on what it is for |
| `server` | The address of `ingest` on the tailnet. An IP address, not a name |
| `takes_jobs` | If the queue runs here |
| `only_by_name` | `true`: `lhre run --on any` never takes this machine. Set it on the Orin |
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
It writes in `#beam-machine` only with `beam_posts = true`, and only then does it end a
claim that nobody uses. Set `beam_account` to the Slack account that the computer
has. An answer such as `on again` from it counts for the person of the claim.

## Remove it

```bash
python apps/machines/deploy/deploy.py hil --remove
```

To switch it off for a while: `sudo systemctl stop lhre-machines.target`. Jobs go
on in both cases.

`--remove` leaves `/etc/lhre`, with the token, and the records in `/var/lib/lhre`. So
the next install goes on as before.

To take a machine out for good, type `lhre leave blue-hill --why "back to its owner"`. It
waits for the jobs that run, or stops them with `--now`. Then it ends the token, and
removes the tool, its config, its records and its Linux user. The output of jobs stays in
`~/lhre-jobs`. Two things stay until somebody changes them:

- The mount `/run/lhre/start`, until the next start of the machine.
- `loginctl enable-linger`, which `agentd` does for each Linux user with a job. We do not
  know if the user needs it for something else. `loginctl disable-linger USER` ends it.

If the machine is gone or cannot reach the server, type this on the server:

```bash
sudo PYTHONPATH=/opt/lhre/current python3 -P -m lhre_machines.server end blue-hill
```

## When something is wrong

| You see | Do this |
| --- | --- |
| The site shows a machine as silent | `systemctl status lhre-agentd lhre-push`, then `journalctl -u lhre-push -n 50` |
| `lhre` says that it cannot reach `agentd` | `journalctl -u lhre-agentd -n 50` |
| `--join` says that the machine has another token | The name belongs to another computer, or the machine lost its token. If the old one is gone, type `end NAME` on the server, as above |
| `--join` says that the machine left | Its token ended, but the tool is still there. Type `lhre leave` on the machine, then join again |
| The server refused a record | The log of `lhre-push` has the reason. The record stays in `/var/lib/lhre/outbox` as `.refused`, or as `.broken` after a power cut. It is a fault in our code: open an issue |
| The site says 403 | The sign-in of Cloudflare has ended, or `[access]` in `server.toml` is wrong |
| A disk is full | `/var/lib/lhre` keeps at most 50 MB of load and one record for each job while the server is away |

`lhre-push` may open connections only to the address of `server`. After you
change that address, deploy again.
