#!/usr/bin/env python3
"""
Pin the Jetson's clocks only while something needs them.

    jetperf run [--gpu-only] -- CMD...   pin for CMD's lifetime; CMD runs as you
    jetperf hold NAME [--gpu-only]       pin until `jetperf release NAME`
    jetperf release NAME
    jetperf status
    jetperf off                          drop every hold and restore stock

A full hold runs jetson_clocks: CPU, GPU and memory clocks at the power
mode's max, about 4 W more on an AGX Orin even at idle. A --gpu-only hold
raises only the GPU clock floor to its max; the GPU still powers off between
frames, so it costs nothing until work arrives. Holds may overlap: the
strongest wins, and the clocks return to stock when the last one ends. Holds
live in /run, so a reboot clears them along with the clocks.

Stock is saved once per power mode, because jetson_clocks --restore writes
absolute limits and a MAXN snapshot restored under 30 W would lift its caps.
The snapshots live in /run too, so each boot saves them afresh and a stale
one (a state left over from before a reboot or a JetPack upgrade) is never
restored.
Every command except `run` re-runs itself under `sudo -n` when not root, so
all state is root's; `run` keeps CMD as the calling user and takes its hold
through sudo. Stdlib only, so the file also runs alone from /usr/local/bin.
"""

import argparse
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys

FULL, GPU, STOCK = 'full', 'gpu', 'stock'
SCRIPT = Path(__file__).resolve()
NAME = re.compile(r'[A-Za-z0-9_-]+')
# jetson_clocks --restore (L4T R39) reads a GPU status file that only its Thor
# path writes, then writes to the empty path it got from it. The restore
# itself still completes on Orin; these lines are that complaint and nothing
# else.
ORIN_RESTORE_NOISE = ('.jetsonclocks_gpu_rm.txt', '/power/control: No such file')


def _self_command():
    if os.access(SCRIPT, os.X_OK):
        return [str(SCRIPT)]
    return [sys.executable, str(SCRIPT)]


class Paths:
    """Every path and command jetperf uses; environment overrides let tests fake them."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.run = Path(env.get('JETPERF_RUN', '/run/jetperf'))
        self.lib = Path(env.get('JETPERF_LIB', '/run/jetperf/stock'))
        self.gpu = Path(env.get('JETPERF_GPU', '/sys/devices/platform/17000000.gpu/devfreq_dev'))
        self.cpu = Path(env.get('JETPERF_CPU', '/sys/devices/system/cpu/cpu0/cpufreq'))
        self.nvpmodel = Path(env.get('JETPERF_NVPMODEL', '/var/lib/nvpmodel/status'))
        self.proc = Path(env.get('JETPERF_PROC', '/proc'))
        self.jetson_clocks = shlex.split(env.get('JETPERF_JETSON_CLOCKS',
                                                 '/usr/bin/jetson_clocks'))
        # The prefix that runs a jetperf command as root. Empty means "do it
        # in this process", which is right for root and for tests.
        if 'JETPERF_ELEVATE' in env:
            self.elevate = shlex.split(env['JETPERF_ELEVATE'])
        elif os.geteuid() == 0:
            self.elevate = []
        else:
            self.elevate = ['sudo', '-n'] + _self_command()

    @property
    def holds(self):
        return self.run / 'holds'

    def mode_key(self):
        """Power mode id from nvpmodel, so each mode keeps its own stock snapshot."""
        try:
            status = self.nvpmodel.read_text()
        except OSError:
            return 'unknown'
        m = re.search(r'pmode:(\w+)', status)
        return m.group(1) if m else 'unknown'

    def stock_conf(self):
        return self.lib / f'stock-pmode{self.mode_key()}.conf'

    def stock_gpu_min(self):
        return self.lib / f'stock-pmode{self.mode_key()}.gpu_min'


class Jetperf:
    """Track holds and move the clocks to what they ask for."""

    def __init__(self, paths, out=None):
        self.p = paths
        self.out = sys.stdout if out is None else out

    # State. Everything below runs as root (or as the test user).
    def _lock(self):
        self.p.holds.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.p.run / 'lock', os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    def applied(self):
        try:
            return (self.p.run / 'applied').read_text().strip() or STOCK
        except OSError:
            return STOCK

    def _set_applied(self, state):
        _write_atomic(self.p.run / 'applied', state + '\n')

    def _start_time(self, pid):
        """Process start time in ticks, so a reused pid is not mistaken for the holder."""
        try:
            stat = (self.p.proc / str(pid) / 'stat').read_text()
        except OSError:
            return None
        return stat.rsplit(')', 1)[1].split()[19]

    def holds(self):
        """Live holds by name. A hold whose process is gone is dropped."""
        live = {}
        for path in sorted(self.p.holds.glob('*.json')):
            try:
                hold = json.loads(path.read_text())
            except (OSError, ValueError):
                path.unlink(missing_ok=True)
                continue
            pid = hold.get('pid')
            if pid is not None and self._start_time(pid) != hold.get('start'):
                path.unlink(missing_ok=True)
                continue
            live[path.stem] = hold
        return live

    # Clocks.
    def _read_int(self, path):
        return int(Path(path).read_text().split()[0])

    def looks_pinned(self):
        """Whether any clock floor sits at its ceiling, by jetperf or by hand."""
        gpu = self._read_int(self.p.gpu / 'min_freq') >= self._read_int(self.p.gpu / 'max_freq')
        cpu = (self._read_int(self.p.cpu / 'scaling_min_freq')
               >= self._read_int(self.p.cpu / 'scaling_max_freq'))
        return gpu or cpu

    def _ensure_snapshot(self):
        conf, gpu_min = self.p.stock_conf(), self.p.stock_gpu_min()
        if conf.exists() and gpu_min.exists():
            return
        if self.p.mode_key() == 'unknown':
            # Every mode would share one snapshot, the cross-mode restore that
            # keying by mode exists to prevent.
            raise SystemExit(f'jetperf: cannot read the power mode from {self.p.nvpmodel}, '
                             'so there is no snapshot to save it under.')
        if self.looks_pinned():
            raise SystemExit('jetperf: the clocks are already pinned outside jetperf '
                             '(jetson_clocks run by hand?), so there is no clean stock to '
                             'save. Reboot, then try again.')
        self.p.lib.mkdir(parents=True, exist_ok=True)
        # A half-saved snapshot: --store asks before overwriting, so clear it.
        conf.unlink(missing_ok=True)
        self._jetson_clocks('--store', str(conf))
        _write_atomic(gpu_min, (self.p.gpu / 'min_freq').read_text())

    def _restore(self):
        self._jetson_clocks('--restore', str(self.p.stock_conf()))
        (self.p.gpu / 'min_freq').write_text(self.p.stock_gpu_min().read_text())

    def _jetson_clocks(self, *args):
        # stdin closed, so a y/n prompt fails instead of hanging every caller
        # queued on the lock. Its own errors are echoed on stdout as "Error:".
        proc = subprocess.run(self.p.jetson_clocks + list(args), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, check=False)
        noise = [line for line in proc.stdout.splitlines() if 'Error' in line]
        noise += [line for line in proc.stderr.splitlines()
                  if not any(known in line for known in ORIN_RESTORE_NOISE)]
        for line in noise:
            print(f'jetson_clocks: {line}', file=sys.stderr)
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, proc.args)

    def _apply(self, want):
        have = self.applied()
        if want == have:
            return
        self._ensure_snapshot()
        if have != STOCK:
            self._restore()
            self._set_applied(STOCK)
        try:
            if want == FULL:
                self._jetson_clocks()
            elif want == GPU:
                (self.p.gpu / 'min_freq').write_text((self.p.gpu / 'max_freq').read_text())
        except BaseException:
            # jetson_clocks writes many files, so a failure can leave some of
            # them pinned with nothing holding them. Count it as pinned until
            # stock is back, so if the restore fails too the next call retries.
            self._set_applied(want)
            try:
                self._restore()
                self._set_applied(STOCK)
            except (Exception, SystemExit):  # noqa: BLE001, S110 - the raise below reports it
                pass
            raise
        self._set_applied(want)

    def reconcile(self):
        """Bring the clocks to what the live holds ask for. Call with the lock held."""
        modes = {h['mode'] for h in self.holds().values()}
        want = FULL if FULL in modes else GPU if GPU in modes else STOCK
        self._apply(want)
        return want

    # Commands.
    def hold(self, name, mode, pid=None):
        fd = self._lock()
        path = self.p.holds / f'{name}.json'
        try:
            hold = {'mode': mode, 'user': _user(),
                    'since': datetime.datetime.now().isoformat(timespec='seconds')}
            if pid is not None:
                hold.update(pid=pid, start=self._start_time(pid))
                if hold['start'] is None:
                    raise SystemExit(f'jetperf: no process {pid} to hold for')
            # jetperf@X and jetperf-gpu@X share the name X. Overwriting would
            # quietly change the clocks under the first, and one release
            # would end both.
            other = self.holds().get(name)
            if other is not None and other['mode'] != mode:
                raise SystemExit(f"jetperf: hold {name} is already {other['mode']}; "
                                 'release it first or use another name')
            _write_atomic(path, json.dumps(hold))
            try:
                return self.reconcile()
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        finally:
            os.close(fd)

    def release(self, name):
        fd = self._lock()
        try:
            (self.p.holds / f'{name}.json').unlink(missing_ok=True)
            return self.reconcile()
        finally:
            os.close(fd)

    def off(self):
        fd = self._lock()
        try:
            for path in self.p.holds.glob('*.json'):
                path.unlink(missing_ok=True)
            if self.p.stock_conf().exists() and self.p.stock_gpu_min().exists():
                self._restore()
            self._set_applied(STOCK)
        finally:
            os.close(fd)

    def status(self):
        fd = self._lock()
        try:
            want = self.reconcile()
            holds = self.holds()
        finally:
            os.close(fd)
        print(f'clocks: {want} (power mode {self.p.mode_key()})', file=self.out)
        for name, h in holds.items():
            pid = f", pid {h['pid']}" if 'pid' in h else ''
            print(f"  hold {name}: {h['mode']}, {h['user']} since {h['since']}{pid}",
                  file=self.out)
        gpu = self._read_int(self.p.gpu / 'min_freq') // 1000000
        cpu = self._read_int(self.p.cpu / 'scaling_min_freq') // 1000
        print(f'  floors: GPU {gpu} MHz, CPU0 {cpu} MHz', file=self.out)
        if want == STOCK and self.looks_pinned():
            print('  warning: clocks are pinned outside jetperf; `jetperf off` restores stock',
                  file=self.out)
        return want

    def run(self, cmd, mode):
        """Run cmd as the caller with the clocks pinned; return its exit code."""
        pid = os.getpid()
        name = f'run-{pid}'
        flag = ['--gpu-only'] if mode == GPU else []
        proc = None
        pending = []
        held = False
        # Ctrl-C at the terminal already reaches the child through the
        # foreground process group. Passing it on as well would give the child
        # a second SIGINT, which ros2 launch takes as "kill now". So a running
        # child gets SIGINT from jetperf only when jetperf is not that group:
        # detached, or in the background.
        forward_int = not _in_terminal_foreground()

        def passes_on(signum):
            return signum != signal.SIGINT or forward_int

        def forward(signum, frame):
            if proc is None:
                pending.append(signum)  # no command yet: it will not start
            elif passes_on(signum):
                proc.send_signal(signum)

        # Handlers go in before the hold, so a signal while it is taken cannot
        # kill jetperf and leave the hold behind. A signal the caller ignores
        # (nohup, a background job in a script) stays ignored, for jetperf and
        # for the command, which inherits only ignored dispositions.
        caught = [s for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
                  if signal.getsignal(s) != signal.SIG_IGN]
        before = {s: signal.signal(s, forward) for s in caught}
        try:
            self._as_root(['hold', name, '--pid', str(pid)] + flag,
                          lambda: self.hold(name, mode, pid=pid))
            held = True
            if pending:
                return 128 + pending[0]
            print(f'jetperf: {mode} clocks until this command exits', file=sys.stderr)
            proc = subprocess.Popen(cmd)
            for signum in pending:  # arrived while Popen was starting it
                if passes_on(signum):
                    proc.send_signal(signum)
            code = proc.wait()
        finally:
            if held:
                try:
                    self._as_root(['release', name], lambda: self.release(name))
                except (Exception, SystemExit) as err:  # noqa: BLE001 - printed below
                    # The command's exit code matters more, and the hold dies
                    # with this process: the next jetperf call drops it.
                    print(f'jetperf: could not release {name} ({err}); the next '
                          'jetperf command drops it', file=sys.stderr)
            for s, handler in before.items():
                signal.signal(s, handler)
        return 128 - code if code < 0 else code

    def _as_root(self, args, local):
        if self.p.elevate:
            subprocess.run(self.p.elevate + args, check=True, stdout=subprocess.DEVNULL)
        else:
            local()


def _in_terminal_foreground():
    """Whether this process is the foreground job of its controlling terminal."""
    try:
        fd = os.open('/dev/tty', os.O_RDONLY)
    except OSError:
        return False
    try:
        return os.tcgetpgrp(fd) == os.getpgrp()
    except OSError:
        return False
    finally:
        os.close(fd)


def _write_atomic(path, text):
    tmp = path.with_name(f'.{path.name}.{os.getpid()}')
    tmp.write_text(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _user():
    return os.environ.get('SUDO_USER') or os.environ.get('USER') or str(os.getuid())


def _parser():
    parser = argparse.ArgumentParser(prog='jetperf', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p_run = sub.add_parser('run', help='pin while a command runs')
    p_run.add_argument('--gpu-only', action='store_true')
    p_run.add_argument('cmd', nargs=argparse.REMAINDER)
    p_hold = sub.add_parser('hold', help='pin until released')
    p_hold.add_argument('name')
    p_hold.add_argument('--gpu-only', action='store_true')
    p_hold.add_argument('--pid', type=int, help=argparse.SUPPRESS)
    p_release = sub.add_parser('release', help='end a named hold')
    p_release.add_argument('name')
    sub.add_parser('status', help='show holds and clock floors')
    sub.add_parser('off', help='drop every hold and restore stock')
    return parser


def main(argv=None, env=None, out=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = _parser()
    args = parser.parse_args(argv)
    if getattr(args, 'name', None) is not None and not NAME.fullmatch(args.name):
        parser.error('hold names are letters, digits, - and _')
    paths = Paths(env)
    perf = Jetperf(paths, out=out)
    if args.command == 'run':
        cmd = args.cmd[1:] if args.cmd[:1] == ['--'] else args.cmd
        if not cmd:
            parser.error('run needs a command, e.g. jetperf run -- ./run_pending.sh')
        return perf.run(cmd, GPU if args.gpu_only else FULL)
    if paths.elevate:
        return subprocess.run(paths.elevate + argv, check=False).returncode
    if args.command == 'hold':
        perf.hold(args.name, GPU if args.gpu_only else FULL, pid=args.pid)
    elif args.command == 'release':
        perf.release(args.name)
    elif args.command == 'off':
        perf.off()
    perf.status()
    return 0


if __name__ == '__main__':
    sys.exit(main())
