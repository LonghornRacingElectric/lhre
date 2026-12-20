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
    if cols == 1:
        return [(n - 1) // 2]
    return [int(round(i * (n - 1) / (cols - 1))) for i in range(cols)]


def frame_count(folder, ext):
    n = 0
    while (Path(folder) / f"f_{n:05d}.{ext}").exists():
        n += 1
    return n


def shot_info(src, folder, man):
    film = Path(src) / folder / "film.json"
    if film.exists():
        return json.loads(film.read_text(encoding="utf-8"))
    return man.get(folder) or man.get(folder.removesuffix("_sensor"), {})


def encode(frames, out, fps=25, prefix="", no_look=False, cols=5, run=subprocess.run, say=print):
    from PIL import Image, ImageDraw
    if cols < 1:
        raise SystemExit(f"--cols is {cols}. Give 1 or more")
    src, out = Path(frames), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    folders = camera_folders(src)
    # A shot folder's film.json gives its mode and fps. manifest.json is the fallback for older folders.
    man = json.loads((src / "manifest.json").read_text(encoding="utf-8"))["shots"] \
        if (src / "manifest.json").exists() else {}
    rows = []
    for m in folders:
        ext = frame_ext(src / m)
        n = frame_count(src / m, ext)
        if n == 0:
            raise SystemExit(f"{m}: no f_00000.{ext}, so ffmpeg cannot read the frames")
        w, h = Image.open(src / m / f"f_00000.{ext}").size
        info = shot_info(src, m, man)
        rate = info.get("fps", fps)
        vf = look_filter(info.get("mode", m), w, h, no_look)
        cmd = ffmpeg_cmd(src / m / f"f_%05d.{ext}", rate, vf, out / f"{prefix}{m}.mp4")
        run(cmd, check=True)
        say("wrote", out / f"{prefix}{m}.mp4")
        rows.append((m, n, rate))
    # The sheet takes its frames from the encoded MP4s, so the post look shows.
    tw, th = THUMB
    sheet = Image.new("RGB", (cols * tw + LABEL_W, len(folders) * th), (20, 20, 20))
    dr = ImageDraw.Draw(sheet)
    tmp = out / "_sheet_tmp.jpg"
    for r, (m, n, rate) in enumerate(rows):
        dr.text((8, r * th + th // 2), m, fill=(255, 255, 255))
        for c, k in enumerate(sheet_picks(n, cols)):
            tmp.unlink(missing_ok=True)
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out / f"{prefix}{m}.mp4"), "-vf",
                 f"select=eq(n\\,{k})", "-frames:v", "1", str(tmp)], check=True)
            if not tmp.exists():
                raise SystemExit(f"{m}: ffmpeg gave no frame {k} of {n} for the contact sheet")
            with Image.open(tmp) as im:
                sheet.paste(im.convert("RGB").resize((tw, th), Image.Resampling.LANCZOS), (LABEL_W + c * tw, r * th))
            dr.text((LABEL_W + c * tw + 6, r * th + 4), f"frame {k} ({k / rate:.2f} s)", fill=(255, 255, 0))
    tmp.unlink(missing_ok=True)
    sheet.save(out / f"{prefix}contact_sheet.jpg", quality=88)
    say("wrote", out / f"{prefix}contact_sheet.jpg")
    return folders
