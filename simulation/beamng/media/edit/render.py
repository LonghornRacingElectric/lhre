import ctypes
import hashlib
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from beamng.media.edit.graph import build_audio, publish_graph, write_graph

RAM_FLOOR_GB = 3.0
JOB_RAM_GB = 1.5
RAM_WAIT_S = 120.0
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000

_launch_lock = threading.Lock()
_running_lock = threading.Lock()
_running = 0


class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def mem_available_gb(meminfo="/proc/meminfo"):
    try:
        with open(meminfo, encoding="ascii") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 2**20
    except (OSError, ValueError, IndexError):
        return None
    return None


def free_ram_gb():
    if os.name == "nt":
        st = _MemStatus()
        st.dwLength = ctypes.sizeof(st)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return st.ullAvailPhys / 2**30
    # SC_AVPHYS_PAGES is MemFree on Linux. It leaves out the page cache that the frame reads fill.
    available = mem_available_gb()
    if available is not None:
        return available
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30
    except (ValueError, OSError, AttributeError):
        # macOS has no SC_AVPHYS_PAGES. Without a number, the RAM floor does not hold a job back.
        return float("inf")


def _count_running(step):
    global _running
    with _running_lock:
        _running += step


def run_ffmpeg(args, cwd, label, ram_floor=RAM_FLOOR_GB, nice=False, wait_s=RAM_WAIT_S):
    with _launch_lock:
        waited = idle = 0.0
        while free_ram_gb() < ram_floor + JOB_RAM_GB:
            # Only the end of a job of this render surely frees RAM. With none running, the wait can last forever.
            idle = idle + 1 if _running == 0 else 0.0
            if idle > wait_s:
                raise RuntimeError(f"{label}: {free_ram_gb():.1f} GB RAM free after {waited:.0f} s with no job "
                                   f"running, and a job needs {ram_floor + JOB_RAM_GB:.1f} GB. Close other "
                                   f"programs or lower --ram-floor")
            if waited == 0:
                print(f"  [{label}] waiting for RAM ({free_ram_gb():.1f} GB free)", flush=True)
            time.sleep(1.0)
            waited += 1
        t0 = time.time()
        flags = BELOW_NORMAL_PRIORITY_CLASS if (nice and os.name == "nt") else 0
        proc = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=flags)
        _count_running(1)
        # Let the job allocate its memory before the next launch measures the free RAM.
        time.sleep(0.3)
    try:
        _, err = proc.communicate()
    finally:
        _count_running(-1)
    if proc.returncode != 0:
        sys.stderr.write(err.decode(errors="replace")[-4000:])
        raise RuntimeError(f"ffmpeg failed for {label} (exit {proc.returncode})")
    return time.time() - t0


def render_segments(segs, ctx, jobs, no_cache=False, ram_floor=RAM_FLOOR_GB, nice=False):
    def render(sg):
        if sg["out"].exists() and not no_cache:
            return sg["id"], 0.0, True
        publish_graph(sg["gfile"], sg["graph"])
        tmp = sg["out"].with_suffix(f".{os.getpid()}.part.mp4")
        a = sg["args"][:-1] + [str(tmp)]
        try:
            dt = run_ffmpeg(a, ctx.work, sg["id"], ram_floor, nice)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        os.replace(tmp, sg["out"])
        return sg["id"], dt, False

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
        yield from ex.map(render, segs)


def remux_nomusic(edl, plan, ctx, video, out_path, ram_floor=RAM_FLOOR_GB, nice=False):
    out = edl.get("output") or {}
    a_in, a_lines = build_audio(edl, plan, ctx, 1, with_music=False)
    gfile = write_graph(ctx.work, "nomusic", ";\n".join(a_lines) + "\n")
    args = (["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", str(video)] + a_in +
            ["-/filter_complex", str(gfile), "-map", "0:v", "-map", "[aout]", "-c:v", "copy",
             "-c:a", "aac", "-b:a", str(out.get("audio_bitrate", "256k")), "-ar", "48000",
             "-movflags", "+faststart", str(out_path)])
    return run_ffmpeg(args, ctx.work, "nomusic", ram_floor, nice)


def review_copy(video, out_path, ctx, max_mb=28.0, height=720, ram_floor=RAM_FLOOR_GB, nice=False):
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "csv=p=0", str(video)], capture_output=True, text=True,
                               check=True).stdout)
    a_kbps = 128
    v_kbps = int(max_mb * 8 * 1024 / dur - a_kbps - 40)
    w = int(round(height * 16 / 9 / 2) * 2)
    vf = f"hqdn3d=3:2:4:4,scale={w}:{height}:flags=lanczos,format=yuv420p"
    log_key = hashlib.sha1(str(out_path).encode(), usedforsecurity=False).hexdigest()[:12]
    # The process id keeps two renders of one review copy off each other's pass log.
    log_name = f"review2pass_{log_key}_{os.getpid()}"
    log_base = str(ctx.work / log_name)
    common = ["-vf", vf, "-c:v", "libx264", "-preset", "slow", "-b:v", f"{v_kbps}k",
              "-maxrate", f"{int(v_kbps * 1.5)}k", "-bufsize", f"{v_kbps * 2}k",
              "-passlogfile", log_base]
    try:
        t = run_ffmpeg(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", str(video)] + common +
                       ["-pass", "1", "-an", "-f", "null", os.devnull], ctx.work, "review pass 1", ram_floor, nice)
        t += run_ffmpeg(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", str(video)] + common +
                        ["-pass", "2", "-c:a", "aac", "-b:a", f"{a_kbps}k", "-movflags", "+faststart",
                         str(out_path)], ctx.work, "review pass 2", ram_floor, nice)
    finally:
        for f in ctx.work.glob(f"{log_name}-*"):
            f.unlink(missing_ok=True)
    return t
