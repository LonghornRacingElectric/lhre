"""Encoding presets: a full-quality master, and a small copy under a size limit.

The renderer pipes raw RGB frames into `master_cmd`. `small_cmds` makes a
two-pass H.264 copy of the master that fits `max_mb`.
"""

import os
import subprocess

PRESETS = {
    # Visually lossless. A 90 s 1080p GoPro clip was about 500 MB.
    "full": {"crf": 17, "x264_preset": "slow", "audio_kbps": 160},
    # Fits a 30 MB message limit. `margin` leaves room for container overhead
    # and two-pass rate error. 90 s gave 2.1 Mbit/s video and 25 MB.
    "small": {"max_mb": 30.0, "margin": 0.85, "x264_preset": "slow", "audio_kbps": 96},
}


def small_video_kbps(duration_s, max_mb=30.0, audio_kbps=96, margin=0.85):
    """Video bitrate (kbit/s) so that video plus audio fit in margin * max_mb."""
    if duration_s <= 0:
        raise ValueError("duration must be positive")
    total_kbps = max_mb * 8000.0 * margin / duration_s     # 1 MB = 8000 kbit
    video = int(total_kbps - audio_kbps)
    if video < 200:
        raise ValueError(f"{max_mb} MB is too small for {duration_s:.0f} s of video")
    return video


def master_cmd(out, size, fps, clip, start_s, duration_s, crf=17, x264_preset="slow", audio_kbps=160):
    """ffmpeg command that reads rgb24 frames on stdin and muxes the clip's audio."""
    w, h = size
    return ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
            "-framerate", str(fps), "-i", "-", "-ss", f"{start_s:.3f}", "-t", f"{duration_s:.3f}", "-i", clip,
            "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", "-preset", x264_preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", f"{audio_kbps}k", "-shortest",
            "-movflags", "+faststart", out]


def small_cmds(master, out, duration_s, max_mb=30.0, margin=0.85, x264_preset="slow", audio_kbps=96,
               passlog=None):
    """The two ffmpeg passes that make a copy of `master` under `max_mb`."""
    kbps = small_video_kbps(duration_s, max_mb, audio_kbps, margin)
    passlog = passlog or os.path.splitext(out)[0] + "_x264pass"
    common = ["-c:v", "libx264", "-preset", x264_preset, "-b:v", f"{kbps}k", "-passlogfile", passlog]
    null = "NUL" if os.name == "nt" else "/dev/null"
    p1 = ["ffmpeg", "-v", "error", "-y", "-i", master, *common, "-pass", "1", "-an", "-f", "null", null]
    p2 = ["ffmpeg", "-v", "error", "-y", "-i", master, *common, "-pass", "2", "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-b:a", f"{audio_kbps}k", "-movflags", "+faststart", out]
    return p1, p2


def make_small(master, out, duration_s, **kw):
    """Run both passes. Return the size of `out` (MB). Raise if a pass fails or `out` is over `max_mb`."""
    p1, p2 = small_cmds(master, out, duration_s, **kw)
    # Pass 1 writes its log next to `out`, so the folder must exist before it starts.
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    passlog = p1[p1.index("-passlogfile") + 1]
    try:
        subprocess.run(p1, check=True)
        subprocess.run(p2, check=True)
    finally:
        for suffix in ("-0.log", "-0.log.mbtree"):
            if os.path.exists(passlog + suffix):
                os.remove(passlog + suffix)
    size_mb = os.path.getsize(out) / 1e6
    limit = kw.get("max_mb", PRESETS["small"]["max_mb"])
    if size_mb > limit:
        raise RuntimeError(f"{out} is {size_mb:.1f} MB, over {limit} MB. Lower margin.")
    return size_mb
