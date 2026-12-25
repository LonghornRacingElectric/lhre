"""
jetperf against a fake Jetson: sysfs clock files and jetson_clocks in tmp.

The fake jetson_clocks does what the real one does to the two floors jetperf
reads (GPU devfreq min_freq, CPU0 scaling_min_freq): pins them to their max,
stores them to a file, restores them from one. Stock values are jet-sone's
MAXN ones, where the stock CPU floor is already above the hardware minimum,
so "stock" cannot mean "lowest".
"""

import os
from pathlib import Path
import pty
import signal
import subprocess
import sys
import textwrap

from lhr_jetson import jetperf
import pytest

GPU_STOCK, GPU_MAX = '306000000', '1300500000'
CPU_STOCK, CPU_MAX = '729600', '2201600'

FAKE_JETSON_CLOCKS = textwrap.dedent("""
    import json
    import os
    from pathlib import Path
    import sys

    gpu = Path(os.environ['JETPERF_GPU'])
    cpu = Path(os.environ['JETPERF_CPU'])
    floors = [gpu / 'min_freq', cpu / 'scaling_min_freq']
    with open(os.environ['FAKE_LOG'], 'a') as log:
        log.write(' '.join(sys.argv[1:] or ['pin']) + '\\n')
    if Path(os.environ['FAKE_FAIL']).exists():
        sys.exit(1)
    args = sys.argv[1:]
    if not args:
        (gpu / 'min_freq').write_text((gpu / 'max_freq').read_text())
        if Path(os.environ['FAKE_PARTIAL']).exists():
            sys.exit(1)  # died partway, GPU already pinned
        (cpu / 'scaling_min_freq').write_text((cpu / 'scaling_max_freq').read_text())
    elif args[0] == '--store':
        # Like the real one: an existing file gets a y/n prompt.
        if Path(args[1]).exists():
            print('File exists, are you sure you want to overwrite (Y/N)?')
            if sys.stdin.readline().strip().lower() != 'y':
                print('Error: file already exists!')
                sys.exit(1)
        Path(args[1]).write_text(json.dumps({str(f): f.read_text() for f in floors}))
    elif args[0] == '--restore':
        print('Restoring system configuration from ' + args[1])
        # What the real one prints on Orin, every time, while working.
        print("head: cannot open '/root/.jetsonclocks_gpu_rm.txt' for reading",
              file=sys.stderr)
        print('/usr/bin/jetson_clocks: line 253: /power/control: No such file or directory',
              file=sys.stderr)
        if Path(os.environ['FAKE_RESTORE_ERROR']).exists():
            print('Error: Failed to restore /sys/kernel/debug/clk/emc/rate')
        for f, v in json.loads(Path(args[1]).read_text()).items():
            Path(f).write_text(v)
""")


class Jetson:
    """The fake board: its files, and helpers to read and poke them."""

    def __init__(self, root, monkeypatch):
        self.root = root
        self.gpu = root / 'gpu'
        self.cpu = root / 'cpu'
        self.gpu.mkdir()
        self.cpu.mkdir()
        self.nvpmodel = root / 'nvpmodel_status'
        self.log = root / 'jetson_clocks.log'
        self.fail = root / 'fail'
        self.partial = root / 'partial'
        self.restore_error = root / 'restore_error'
        self.set_mode('0000', gpu_max=GPU_MAX, cpu_max=CPU_MAX)
        fake = root / 'jetson_clocks.py'
        fake.write_text(FAKE_JETSON_CLOCKS)
        self.env = {
            'JETPERF_RUN': str(root / 'run'),
            'JETPERF_LIB': str(root / 'lib'),
            'JETPERF_GPU': str(self.gpu),
            'JETPERF_CPU': str(self.cpu),
            'JETPERF_NVPMODEL': str(self.nvpmodel),
            'JETPERF_JETSON_CLOCKS': f'{sys.executable} {fake}',
            'JETPERF_ELEVATE': '',
            'FAKE_LOG': str(self.log),
            'FAKE_FAIL': str(self.fail),
            'FAKE_PARTIAL': str(self.partial),
            'FAKE_RESTORE_ERROR': str(self.restore_error),
        }
        for key, value in self.env.items():
            monkeypatch.setenv(key, value)

    def set_mode(self, pmode, gpu_max, cpu_max, gpu_stock=GPU_STOCK, cpu_stock=CPU_STOCK):
        self.nvpmodel.write_text(f'pmode:{pmode} fmode:fanNull\n')
        (self.gpu / 'max_freq').write_text(gpu_max + '\n')
        (self.gpu / 'min_freq').write_text(gpu_stock + '\n')
        (self.cpu / 'scaling_max_freq').write_text(cpu_max + '\n')
        (self.cpu / 'scaling_min_freq').write_text(cpu_stock + '\n')

    def floors(self):
        return ((self.gpu / 'min_freq').read_text().strip(),
                (self.cpu / 'scaling_min_freq').read_text().strip())

    def perf(self):
        return jetperf.Jetperf(jetperf.Paths(), out=open(self.root / 'status.txt', 'w'))

    def calls(self):
        return self.log.read_text().split('\n')[:-1] if self.log.exists() else []


@pytest.fixture
def jet(tmp_path, monkeypatch):
    return Jetson(tmp_path, monkeypatch)


def test_full_hold_pins_both_floors_and_release_restores_stock(jet):
    perf = jet.perf()
    assert perf.hold('bench', jetperf.FULL) == jetperf.FULL
    assert jet.floors() == (GPU_MAX, CPU_MAX)
    assert perf.release('bench') == jetperf.STOCK
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_gpu_only_hold_leaves_the_cpu_alone(jet):
    perf = jet.perf()
    perf.hold('cam', jetperf.GPU)
    assert jet.floors() == (GPU_MAX, CPU_STOCK)
    assert 'pin' not in jet.calls()
    perf.release('cam')
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_overlapping_holds_take_the_strongest_and_end_with_the_last(jet):
    perf = jet.perf()
    perf.hold('cam', jetperf.GPU)
    perf.hold('bench', jetperf.FULL)
    assert jet.floors() == (GPU_MAX, CPU_MAX)
    # The full hold ends first: the CPU goes back, the GPU floor stays up.
    assert perf.release('bench') == jetperf.GPU
    assert jet.floors() == (GPU_MAX, CPU_STOCK)
    assert perf.release('cam') == jetperf.STOCK
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_holding_twice_does_not_rerun_jetson_clocks(jet):
    perf = jet.perf()
    perf.hold('a', jetperf.FULL)
    perf.hold('b', jetperf.FULL)
    perf.release('a')
    assert jet.calls().count('pin') == 1
    assert jet.floors() == (GPU_MAX, CPU_MAX)


def test_a_second_mode_under_the_same_name_is_refused(jet):
    # jetperf@mission then jetperf-gpu@mission.
    perf = jet.perf()
    perf.hold('mission', jetperf.FULL)
    with pytest.raises(SystemExit, match='already full'):
        perf.hold('mission', jetperf.GPU)
    assert jet.floors() == (GPU_MAX, CPU_MAX)
    assert perf.holds()['mission']['mode'] == jetperf.FULL
    assert perf.release('mission') == jetperf.STOCK


def test_stock_is_saved_once_per_power_mode(jet):
    perf = jet.perf()
    perf.hold('a', jetperf.FULL)
    perf.release('a')
    perf.hold('a', jetperf.FULL)
    perf.release('a')
    assert sum(c.startswith('--store') for c in jet.calls()) == 1

    # A 30 W-style mode with its own limits and floors. Restoring the MAXN
    # snapshot here would put back MAXN's floors; each mode needs its own.
    jet.set_mode('0002', gpu_max='612000000', cpu_max='1728000',
                 gpu_stock='306000000', cpu_stock='422400')
    perf.hold('a', jetperf.FULL)
    assert jet.floors() == ('612000000', '1728000')
    perf.release('a')
    assert jet.floors() == ('306000000', '422400')
    stored = sorted(p.name for p in Path(jet.env['JETPERF_LIB']).iterdir())
    assert stored == ['stock-pmode0000.conf', 'stock-pmode0000.gpu_min',
                      'stock-pmode0002.conf', 'stock-pmode0002.gpu_min']


def test_refuses_to_save_stock_while_pinned_by_hand(jet):
    (jet.cpu / 'scaling_min_freq').write_text(CPU_MAX + '\n')
    perf = jet.perf()
    with pytest.raises(SystemExit, match='already pinned'):
        perf.hold('a', jetperf.FULL)
    # The failed hold must not linger and pin the clocks on the next call.
    assert perf.holds() == {}
    assert not Path(jet.env['JETPERF_LIB']).exists()


def test_a_half_saved_snapshot_is_redone_without_a_prompt(jet):
    # Power cut between the two snapshot files: the .conf exists, the GPU
    # floor does not. A second --store would stop at a y/n prompt.
    lib = Path(jet.env['JETPERF_LIB'])
    lib.mkdir()
    (lib / 'stock-pmode0000.conf').write_text('partial')
    perf = jet.perf()
    perf.hold('a', jetperf.FULL)
    perf.release('a')
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_orin_restore_noise_is_hidden_and_real_errors_are_not(jet, capfd):
    perf = jet.perf()
    perf.hold('a', jetperf.FULL)
    perf.release('a')
    assert capfd.readouterr().err == ''
    jet.restore_error.touch()
    perf.hold('a', jetperf.FULL)
    perf.release('a')
    err = capfd.readouterr().err
    assert 'Error: Failed to restore /sys/kernel/debug/clk/emc/rate' in err
    assert 'gpu_rm' not in err and 'power/control' not in err


def test_a_failed_pin_leaves_no_hold_behind(jet):
    perf = jet.perf()
    perf.hold('a', jetperf.GPU)
    perf.release('a')
    jet.fail.touch()
    with pytest.raises(subprocess.CalledProcessError):
        perf.hold('b', jetperf.FULL)
    jet.fail.unlink()
    assert perf.holds() == {}
    # The restore failed too, so it counts as pinned until the next call.
    assert perf.status() == jetperf.STOCK
    assert perf.applied() == jetperf.STOCK
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_a_pin_that_fails_partway_is_undone(jet):
    jet.partial.touch()
    perf = jet.perf()
    with pytest.raises(subprocess.CalledProcessError):
        perf.hold('a', jetperf.FULL)
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)
    assert perf.holds() == {}
    assert perf.applied() == jetperf.STOCK


def test_a_failed_undo_is_retried_by_the_next_call(jet):
    jet.partial.touch()
    perf = jet.perf()

    def broken():
        raise subprocess.CalledProcessError(1, 'jetson_clocks --restore')

    perf._restore = broken
    with pytest.raises(subprocess.CalledProcessError):
        perf.hold('a', jetperf.FULL)
    del perf._restore
    assert jet.floors()[0] == GPU_MAX  # left half pinned, with no hold
    assert perf.status() == jetperf.STOCK
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_no_snapshot_without_a_power_mode(jet):
    jet.nvpmodel.write_text('NV Power Mode: unreadable\n')
    perf = jet.perf()
    with pytest.raises(SystemExit, match='power mode'):
        perf.hold('a', jetperf.FULL)
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)
    assert perf.holds() == {}
    assert not (jet.root / 'lib').exists()


def test_a_hold_for_a_dead_process_is_dropped(jet):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    perf = jet.perf()
    try:
        perf.hold('run-x', jetperf.FULL, pid=child.pid)
        assert perf.status() == jetperf.FULL
    finally:
        child.kill()
        child.wait()
    assert perf.status() == jetperf.STOCK
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_a_reused_pid_does_not_keep_a_hold_alive(jet):
    perf = jet.perf()
    perf.hold('run-x', jetperf.FULL, pid=subprocess.os.getpid())
    hold = Path(jet.env['JETPERF_RUN']) / 'holds' / 'run-x.json'
    # Same pid, different start time: a new process that happens to reuse it.
    hold.write_text(hold.read_text().replace('"start": "', '"start": "9'))
    assert perf.status() == jetperf.STOCK


def test_hold_for_a_missing_process_is_refused(jet):
    child = subprocess.Popen([sys.executable, '-c', 'pass'])
    child.wait()
    with pytest.raises(SystemExit, match='no process'):
        jet.perf().hold('run-x', jetperf.FULL, pid=child.pid)
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_off_drops_every_hold_and_fixes_a_hand_pin(jet):
    perf = jet.perf()
    perf.hold('a', jetperf.FULL)
    perf.hold('b', jetperf.GPU)
    perf.off()
    assert perf.holds() == {}
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)
    # Someone runs jetson_clocks by hand later; off still gets back to stock.
    (jet.gpu / 'min_freq').write_text(GPU_MAX + '\n')
    (jet.cpu / 'scaling_min_freq').write_text(CPU_MAX + '\n')
    perf.off()
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_status_warns_about_a_pin_it_did_not_make(jet):
    (jet.gpu / 'min_freq').write_text(GPU_MAX + '\n')
    perf = jet.perf()
    assert perf.status() == jetperf.STOCK
    perf.out.close()
    assert 'pinned outside jetperf' in (jet.root / 'status.txt').read_text()


def test_run_pins_while_the_command_runs_and_returns_its_code(jet):
    check = (f'from pathlib import Path; import sys; '
             f'sys.exit(7 if Path({str(jet.gpu / "min_freq")!r}).read_text().strip() '
             f'== {GPU_MAX!r} else 1)')
    assert jet.perf().run([sys.executable, '-c', check], jetperf.FULL) == 7
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)
    assert jet.perf().holds() == {}


def test_run_reports_a_signal_death_like_a_shell(jet):
    die = 'import os, signal; os.kill(os.getpid(), signal.SIGTERM)'
    code = jet.perf().run([sys.executable, '-c', die], jetperf.GPU)
    assert code == 128 + signal.SIGTERM
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


@pytest.fixture
def live_signals():
    """Un-ignore the signals run handles, in case pytest started with them ignored."""
    caught = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = {s: signal.getsignal(s) for s in caught}
    for s in caught:
        if before[s] == signal.SIG_IGN:
            signal.signal(s, signal.default_int_handler if s == signal.SIGINT
                          else signal.SIG_DFL)
    yield
    for s, handler in before.items():
        signal.signal(s, handler)


def signal_during_hold(monkeypatch, signum):
    """Make the hold send this process signum once it is taken."""
    real = jetperf.Jetperf.hold

    def hold(self, *args, **kwargs):
        result = real(self, *args, **kwargs)
        os.kill(os.getpid(), signum)
        return result

    monkeypatch.setattr(jetperf.Jetperf, 'hold', hold)


@pytest.mark.parametrize('signum,terminal', [
    (signal.SIGTERM, False), (signal.SIGHUP, False), (signal.SIGINT, True)])
def test_a_signal_while_the_hold_is_taken_cancels_the_command(jet, monkeypatch, live_signals,
                                                              signum, terminal):
    monkeypatch.setattr(jetperf, '_in_terminal_foreground', lambda: terminal)
    signal_during_hold(monkeypatch, signum)
    marker = jet.root / 'ran'
    before = signal.getsignal(signum)
    code = jet.perf().run([sys.executable, '-c', f'open({str(marker)!r}, "w")'],
                          jetperf.FULL)
    assert code == 128 + signum
    assert not marker.exists()
    assert jet.perf().holds() == {}
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)
    assert signal.getsignal(signum) == before


# The command signals jetperf (its parent) and records which signal reached
# it first: exit 5 for SIGINT, 6 for SIGTERM. The first handler ignores both
# from then on: a second signal would otherwise land after Python dropped its
# handlers on the way out and kill the command (exit 143), which failed CI once.
# The pause keeps the signals apart. test_car_launch.py leaves threads in this
# process, and Linux gives a signal to one of them while another signal waits
# for the main thread. The main thread then does not wake up, and the handler
# ran only when the command ended by itself after 30 s (exit 0).
SIGNAL_PARENT = textwrap.dedent("""
    import os, signal, sys, time
    def first(code):
        def handler(*args):
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            sys.exit(code)
        return handler
    signal.signal(signal.SIGINT, first(5))
    signal.signal(signal.SIGTERM, first(6))
    for name in sys.argv[1:]:
        os.kill(os.getppid(), getattr(signal, name))
        time.sleep(0.5)
    time.sleep(30)
""")


def test_run_passes_sigterm_to_the_command(jet, live_signals):
    code = jet.perf().run([sys.executable, '-c', SIGNAL_PARENT, 'SIGTERM'], jetperf.FULL)
    assert code == 6
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


@pytest.mark.parametrize('terminal,expected', [(False, 5), (True, 6)])
def test_run_passes_sigint_only_off_the_terminal(jet, monkeypatch, live_signals, terminal,
                                                 expected):
    # At the terminal the command already got Ctrl-C from the process group,
    # so jetperf passing it on would deliver it twice. SIGTERM then ends it.
    monkeypatch.setattr(jetperf, '_in_terminal_foreground', lambda: terminal)
    code = jet.perf().run([sys.executable, '-c', SIGNAL_PARENT, 'SIGINT', 'SIGTERM'],
                          jetperf.GPU)
    assert code == expected
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_run_keeps_an_ignored_signal_ignored_for_the_command(jet, live_signals):
    # What nohup sets up. Replacing it with a handler would hand the command
    # the default action instead, and a closed terminal would kill it.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    check = ('import signal, sys; '
             'sys.exit(0 if signal.getsignal(signal.SIGHUP) == signal.SIG_IGN else 4)')
    assert jet.perf().run([sys.executable, '-c', check], jetperf.FULL) == 0
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)


def test_snapshots_default_to_run_so_a_reboot_clears_them():
    paths = jetperf.Paths(env={'JETPERF_ELEVATE': ''})
    assert paths.lib.is_relative_to(Path('/run'))
    assert paths.run.is_relative_to(Path('/run'))


def test_terminal_foreground_check():
    code = (f'import sys; sys.path.insert(0, {str(jetperf.SCRIPT.parents[1])!r}); '
            'from lhr_jetson import jetperf; print(jetperf._in_terminal_foreground())')
    detached = subprocess.run([sys.executable, '-c', code], start_new_session=True,
                              capture_output=True, text=True, check=True)
    assert detached.stdout.strip() == 'False'
    # A fresh pty makes the child the foreground job of its own terminal.
    pid, fd = pty.fork()
    if pid == 0:
        os.execv(sys.executable, [sys.executable, '-c', code])
    out = b''
    while True:
        try:
            chunk = os.read(fd, 1024)
        except OSError:  # EIO once the child has exited
            break
        if not chunk:
            break
        out += chunk
    os.close(fd)
    os.waitpid(pid, 0)
    assert out.strip() == b'True'


def test_a_failed_release_keeps_the_command_exit_code(jet, monkeypatch, capsys):
    def refused(self, name):
        raise subprocess.CalledProcessError(1, 'sudo -n jetperf release')

    monkeypatch.setattr(jetperf.Jetperf, 'release', refused)
    assert jet.perf().run([sys.executable, '-c', 'raise SystemExit(3)'], jetperf.FULL) == 3
    assert 'could not release' in capsys.readouterr().err


def test_run_releases_when_the_command_cannot_start(jet):
    with pytest.raises(FileNotFoundError):
        jet.perf().run([str(jet.root / 'no-such-command')], jetperf.FULL)
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)
    assert jet.perf().holds() == {}


def test_run_through_a_separate_root_process(jet, monkeypatch, capfd):
    # The real path on the car: the command stays in this process's user and
    # the hold and release happen in another process (sudo there, plain
    # Python here), which has to find this process alive through /proc.
    # capfd, not capsys: that other process writes to the fd directly.
    monkeypatch.setenv('JETPERF_ELEVATE',
                       f'env JETPERF_ELEVATE= {sys.executable} {jetperf.SCRIPT}')
    check = (f'from pathlib import Path; import sys; '
             f'sys.exit(0 if Path({str(jet.cpu / "scaling_min_freq")!r}).read_text().strip() '
             f'== {CPU_MAX!r} else 3)')
    assert jetperf.main(['run', '--', sys.executable, '-c', check]) == 0
    assert jet.floors() == (GPU_STOCK, CPU_STOCK)
    assert jetperf.main(['status']) == 0
    assert 'clocks: stock' in capfd.readouterr().out


def test_cli_holds_and_releases_by_name(jet, capsys):
    assert jetperf.main(['hold', 'mission', '--gpu-only']) == 0
    out = capsys.readouterr().out
    assert 'clocks: gpu' in out and 'hold mission: gpu' in out
    assert jet.floors() == (GPU_MAX, CPU_STOCK)
    assert jetperf.main(['release', 'mission']) == 0
    assert 'clocks: stock' in capsys.readouterr().out


@pytest.mark.parametrize('argv', [['hold', '../escape'], ['release', 'a b'], ['run']])
def test_cli_rejects_bad_input(jet, argv):
    with pytest.raises(SystemExit) as err:
        jetperf.main(argv)
    assert err.value.code == 2


def test_systemd_units_call_the_installed_jetperf():
    units = Path(__file__).resolve().parents[1] / 'systemd'
    full = (units / 'jetperf@.service').read_text()
    gpu = (units / 'jetperf-gpu@.service').read_text()
    for unit in (full, gpu):
        assert 'RemainAfterExit=yes' in unit
        assert 'ExecStop=/usr/local/bin/jetperf release %i' in unit
        assert '[Install]' not in unit  # never pinned from boot
    assert 'ExecStart=/usr/local/bin/jetperf hold %i\n' in full
    assert 'ExecStart=/usr/local/bin/jetperf hold %i --gpu-only\n' in gpu
