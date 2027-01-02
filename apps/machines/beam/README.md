# The program on the screens of the Beam machine

This page is for a person who must repair or change the program.
[CONTRACT.md](../CONTRACT.md), "A computer that people sit at", has the rules
that it follows.

## Why it exists

The Beam machine is a Windows workstation in the office. Everybody uses it with
one shared account. For many hours nobody uses it, and then it can run team jobs.
Nobody in the office may lose time because of that. So this program does four
things:

- It decides who has the computer, from the mouse, the keyboard, the load of
  other programs and the claims.
- It shows that on all monitors, in words for a person who never heard of us.
- It tells the Linux environment when jobs may run.
- It sends the load of the computer and the claims to the server.

It is a program of its own, because the Linux environment is off while somebody
works, and because Linux cannot see the mouse.

## Files

| File | What it has |
| --- | --- |
| `src/State.cs` | The states `used`, `asking`, `free` and `hold`. No clock, no window, no Windows call |
| `src/Use.cs` | Which program counts as use |
| `src/Beam.cs` | Connects the parts, one step at a time |
| `src/Load.cs`, `src/Win32.cs` | Reads the load, the memory, the graphics card and the input |
| `src/Nvidia.cs` | The values of an NVIDIA card, from the same library as `nvidia-smi` |
| `src/Records.cs`, `src/Outbox.cs`, `src/Sender.cs` | The records, the files that wait, and the call to the server |
| `src/Linux.cs` | Talks with `beam_link` |
| `src/*.xaml` | The look of each screen |
| `src/Notice.cs`, `src/Cards.cs`, `src/Icon.cs` | What the screens say |
| `src/Windows.cs`, `src/Screens.cs` | Where and when the windows show |
| `src/Qr.cs` | The QR code. We wrote it ourselves |
| `fonts/` | Urbanist, Montserrat and JetBrains Mono, each with one weight |
| `test/` | The tests |

The fonts come from [`../lhre_machines/web/fonts/`](https://github.com/LonghornRacingElectric/lhre/tree/main/apps/machines/lhre_machines/web/fonts).
The license of each font (SIL Open Font License) is there. WPF cannot read those
files, because they hold many weights in one file. So `fonts/` has one file for
each weight, with names such as `LHR Body`.

## Build and test

Windows has the compiler already. It knows C# 5, so newer words such as `?.` and
`$"..."` do not compile.

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1          # out\lhre-beam.exe
powershell -ExecutionPolicy Bypass -File build.ps1 -Test    # out\beam-test.exe
out\beam-test.exe                                           # the rules, the records and the parts
out\beam-test.exe screens out\pictures                      # the real windows, and pictures of them
python test\handoff_test.py                                 # with the real server. Python 3.12 or later
```

`out\beam-test.exe cards` prints what the program reads from the graphics cards.
Compare it with `nvidia-smi`. Without an NVIDIA driver, the values come from the
counters of Windows, and the temperature is missing.

`screens` opens the windows on a desktop that no monitor shows. It never takes
your mouse or your keyboard. Look at the pictures after each change of a text or a
layout. They include long titles, 12 jobs and a name with 40 letters.

Some things cannot be tested there, because such a desktop gets no real input:

- that the first key goes to our window, and the keyboard goes back after it
- the icon near the clock
- two real monitors with two scales

Try these at the computer after a change of `Windows.cs`, `Screens.cs` or
`Icon.cs`.

## Install

1. Copy this folder to the computer.
2. Copy `beam.conf.example` to `beam.conf`, and fill in `server` and `token`.
3. Run `powershell -ExecutionPolicy Bypass -File install.ps1 -Config beam.conf`.

It needs no administrator. It copies the program to `%LOCALAPPDATA%\LHRE\beam`. The
scheduled task `LHRe Beam` starts it within a minute after the sign-in, and again
within a minute if it ends.

To remove all of it, run `remove.ps1`. It also deletes the log, so copy
`beam.log` first if you need it.

Windows 11 puts a new icon behind the arrow near the clock. Drag it out one time.
The notice tells people to look for "I'm done" at the bottom right.

## Watch first

`watch_only = true` is the default. The program then shows nothing, starts nothing
in Linux and sends only samples. It writes to `beam.log` what it would do, and why.
Each 5 minutes it writes what it sees.

It assumes that a job always runs. So the log also has the `hold` that a real
notice would give.

Look for these lines after a day:

- `counts as use:` names a program. If a browser or a sync program holds the
  computer for no reason, add it to `never_counts`.
- `-> hold` and `-> used` without a person there mean that something moves the
  mouse.
- `This program used` has its own cost.

## Let jobs run

The jobs run in a Linux environment of our own (WSL 2, Ubuntu 24.04). Prepare it once:

1. In its `/etc/wsl.conf`, set `systemd=true` under `[boot]`, and turn `automount` and
   `interop` off. Then a job cannot reach the files and the programs of Windows. It needs
   the user `ubuntu`. Stop it with `wsl --terminate NAME`, so that this counts.
2. Write `/etc/lhre/machine.toml` with the same `name`, `takes_jobs = true` and
   `yields = true`, and the token of `beam.conf` into `/etc/lhre/token`.
3. Unpack `lhre_machines` and `deploy` there, and run `deploy/install.sh machine COMMIT`.

Then, in Windows:

1. Set `watch_only = false` and `link` in `beam.conf`.
2. Run `install.ps1` again. It also makes the command `lhre` for ssh, so that
   `lhre run --on beam-machine` works from a laptop. While people use the computer, such
   a call starts Linux for some seconds, files the job, and Linux stops again.

If no `%USERPROFILE%\.wslconfig` exists, the script writes one with 220 GB and 120
processors. All Linux environments of the account share that limit, also those of
other people. It counts after the next start of WSL.

## When something is wrong

| What you see | What to do |
| --- | --- |
| Nothing shows, no icon | Read the end of `beam.log`. A wrong line in `beam.conf` is named there |
| It must go away now | `Disable-ScheduledTask "LHRe Beam"`, then end `lhre-beam.exe` in the Task Manager. Our jobs stop within a minute |
| The question never comes | The log names the program that counts as use |
| A claim does not arrive | `cannot send` or `The clock of this computer` in the log. The records wait in `outbox\` |
| No jobs run | Lines with `Linux:` in the log |
| The notice goes away, and nobody is there | `the notice got` in the log says what touched it. Without that line, an input went to another program |

## Limits

- It reads the input of one Windows session. Somebody who signs in with another
  account does not count.
- The load of all Linux environments is one number for Windows. What is left after
  the threads of our jobs, and 10% for the virtual machine, is work of another
  person. Above 1 thread for 10 minutes, it counts as use. Nobody measured the 10%.
- A `docker build` runs outside the job that asked for it. So all builds count as
  ours while one of our jobs runs, also the build of another person.
- While it only watches, the program cannot tell whose work in Linux it is. So
  Linux never counts then.
- Windows does not give the temperature of the CPU.
- Windows keeps some keys for itself. The Windows key opens the Start menu also
  from the notice.
- For 200 s after an input, Windows may refuse the keyboard to the notice. A key in
  that time takes the notice away within 0.2 s, but it also goes to the open program.
- Programs that start and end between two readings (10 s) do not show up.
- After each start of the program, the computer counts as used for 30 minutes.
- The token is in a file that everybody at the computer can read. With it, one can
  send records only for this computer.
