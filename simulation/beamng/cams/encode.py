import json
import subprocess
from pathlib import Path

LOOK = {
    "gopro": "lenscorrection=k1=0.10:k2=0.02,crop=iw*0.9:ih*0.9,scale={w}:{h}:flags=lanczos",
    "driver": "vignette=angle=PI/4.2",
}
ORDER = ("chase", "gopro", "driver", "trackside", "overhead", "orbit", "wheel")
THUMB = (384, 216)
LABEL_W = 110


def frame_ext(folder):
    return "jpg" if any(Path(folder).glob("f_*.jpg")) else "png"


def camera_folders(src):
    found = sorted(d.name for d in Path(src).iterdir()
                   if d.is_dir() and (any(d.glob("f_*.jpg")) or any(d.glob("f_*.png"))))
    return [m for m in ORDER if m in found] + [m for m in found if m not in ORDER]


def look_filter(mode, w, h, no_look=False):
    return [] if no_look or mode not in LOOK else [LOOK[mode].format(w=w, h=h)]


def ffmpeg_cmd(pattern, fps, vf, mp4):
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(pattern)]
    if vf:
        cmd += ["-vf", ",".join(vf)]
    return cmd + ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
                  "-movflags", "+faststart", str(mp4)]


def sheet_picks(n, cols):
    return [int(round(i * (n - 1) / (cols - 1))) for i in range(cols)]


def encode(frames, out, fps=25, prefix="", no_look=False, cols=5, run=subprocess.run, say=print):
    from PIL import Image, ImageDraw
    src, out = Path(frames), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    folders = camera_folders(src)
    # In a shot-list folder the subfolders are shot ids, and manifest.json gives each one's mode and fps.
    man = json.loads((src / "manifest.json").read_text(encoding="utf-8"))["shots"] \
        if (src / "manifest.json").exists() else {}
    for m in folders:
        ext = frame_ext(src / m)
        w, h = Image.open(next((src / m).glob(f"f_*.{ext}"))).size
        info = man.get(m.split("_")[0], {})
        vf = look_filter(info.get("mode", m), w, h, no_look)
        cmd = ffmpeg_cmd(src / m / f"f_%05d.{ext}", info.get("fps", fps), vf, out / f"{prefix}{m}.mp4")
        run(cmd, check=True)
        say("wrote", out / f"{prefix}{m}.mp4")
    # The sheet takes its frames from the encoded MP4s, so the post look shows.
    tw, th = THUMB
    n = len(sorted((src / folders[0]).glob(f"f_*.{frame_ext(src / folders[0])}")))
    picks = sheet_picks(n, cols)
    sheet = Image.new("RGB", (cols * tw + LABEL_W, len(folders) * th), (20, 20, 20))
    dr = ImageDraw.Draw(sheet)
    tmp = out / "_sheet_tmp.jpg"
    for r, m in enumerate(folders):
        dr.text((8, r * th + th // 2), m, fill=(255, 255, 255))
        for c, k in enumerate(picks):
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out / f"{prefix}{m}.mp4"), "-vf",
                 f"select=eq(n\\,{k})", "-frames:v", "1", str(tmp)], check=True)
            im = Image.open(tmp).convert("RGB").resize((tw, th), Image.Resampling.LANCZOS)
            sheet.paste(im, (LABEL_W + c * tw, r * th))
            if r == 0:
                dr.text((LABEL_W + c * tw + 6, 4), f"frame {k} ({k / fps:.2f} s)", fill=(255, 255, 0))
    tmp.unlink(missing_ok=True)
    sheet.save(out / f"{prefix}contact_sheet.jpg", quality=88)
    say("wrote", out / f"{prefix}contact_sheet.jpg")
    return folders
