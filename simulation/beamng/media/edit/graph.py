import hashlib
import json
import math
import os
import re
from pathlib import Path

import numpy as np

from beamng.media.edit import footage
from beamng.media.edit.edl import EdlError
from beamng.media.edit.plan import XFADE, remap_grid, speed_at
from beamng.media.finish import chains, luts

GRADES = {
    "none": "",
    "golden": (
        "colorbalance=rs=-0.03:bs=0.05:rm=0.025:bm=-0.02:rh=0.08:gh=0.03:bh=-0.04,"
        "curves=master='0/0.01 0.2/0.17 0.5/0.5 0.8/0.85 1/1',"
        "eq=saturation=1.08,vignette=angle=0.40"
    ),
    "golden_strong": (
        "colorbalance=rs=-0.04:bs=0.07:rm=0.04:bm=-0.03:rh=0.11:gh=0.04:bh=-0.06,"
        "curves=master='0/0.02 0.2/0.15 0.5/0.5 0.8/0.87 1/1',"
        "eq=saturation=1.12,vignette=angle=0.50"
    ),
}
MBLUR_RE = re.compile(r"flow(\d+(?:\.\d+)?)?(?:x(\d+))?(?:s(\d+))?")
SPILL_KEYS = ("t_off", "fade")


def _key(text):
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()


def publish_graph(path, text):
    """Writes a graph file that another render's ffmpeg may read at the same time. A graph file name carries a key
    of its text, so a file that is there already has the same text and stays as it is. A new file goes to a part
    file of this process first, so a reader never sees half a graph. The part name ends in .graph.txt, so --prune
    keeps it."""
    path = Path(path)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return path
    tmp = path.with_name(f"{path.name.removesuffix('.graph.txt')}.{os.getpid()}.part.graph.txt")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.replace(tmp, path)
    except PermissionError:
        # Windows does not replace a file that is open. Another render wrote it in the meantime.
        tmp.unlink(missing_ok=True)
        if not (path.is_file() and path.read_text(encoding="utf-8") == text):
            raise
    return path


def write_graph(work, name, text):
    return publish_graph(Path(work) / f"{name}_{_key(text)[:16]}.graph.txt", text)


def hex_color(c):
    c = str(c).strip()
    if c.startswith("#"):
        c = "0x" + c[1:]
    return c


def parse_mblur(mb):
    if mb in (None, False, "none"):
        return None
    m = MBLUR_RE.fullmatch(str(mb))
    if not m:
        raise EdlError(f"mblur {mb!r}: use flow<shutter>[x<mult>][s<search>] or none")
    return (float(m.group(1) or 180), int(m.group(2)) if m.group(2) else None,
            int(m.group(3)) if m.group(3) else None)


class Ctx:
    def __init__(self, edl, edl_dir, draft, fps, work, lut_dir=None, font=None):
        out = edl.get("output") or {}
        self.k = 0.5 if draft else 1.0
        self.W = int(round(int(out.get("width", 1920)) * self.k / 2) * 2)
        self.H = int(round(int(out.get("height", 1080)) * self.k / 2) * 2)
        self.fps = fps
        self.draft = draft
        self.edl_dir = Path(edl_dir)
        self.work = Path(work)
        (self.work / "seg").mkdir(parents=True, exist_ok=True)
        (self.work / "fonts").mkdir(exist_ok=True)
        (self.work / "text").mkdir(exist_ok=True)
        self.grade = edl.get("grade", "course")
        self.seg_crf = 23 if draft else int(edl.get("work_crf", 12))
        self.seg_preset = "ultrafast" if draft else "veryfast"
        self.lut_dir = Path(lut_dir) if lut_dir else self.work / "luts"
        self.luts = set()
        self.default_font = font or edl.get("font")

    def grade_chain(self, spec, tag, seed):
        if spec in (None, "", "none", False):
            return ""
        if isinstance(spec, dict):
            if spec.get("filter"):
                return spec["filter"]
            if spec.get("pre"):
                rest = self.grade_chain({k: v for k, v in spec.items() if k != "pre"}, tag, seed)
                return f"{spec['pre']},{rest}" if rest else spec["pre"]
            if spec.get("spill"):
                opts = spec["spill"] if isinstance(spec["spill"], dict) else {}
                bad = sorted(set(opts) - set(SPILL_KEYS))
                if bad:
                    raise EdlError(f"grade spill: unknown key {', '.join(bad)}: use {', '.join(SPILL_KEYS)}")
                pre = chains.spill_rolloff(self.W, self.H, tag=f"{tag}sp", **opts)
                rest = self.grade_chain({k: v for k, v in spec.items() if k != "spill"}, tag, seed)
                return f"{pre},{rest}" if rest else pre
            base = spec.get("preset", "course")
            over = {k: v for k, v in spec.items() if k not in ("preset", "spill")}
            if over and base in chains.PRESETS:
                p = dict(chains.PRESETS[base])
                for k, v in over.items():
                    if k not in p:
                        raise EdlError(f"grade: {base} has no setting {k!r}: use {', '.join(p)}")
                    p[k] = tuple(tuple(x) if isinstance(x, list) else x for x in v) if isinstance(v, list) else v
                spec = p
            else:
                spec = base
        if isinstance(spec, dict) or spec in chains.PRESETS:
            p = chains.settings(spec)
            if p["lut"]:
                self.luts.add(p["lut"])
            return chains.chain(p, self.W, self.H, lut_dir=self.lut_dir, tag=tag, seed=seed)
        if spec in GRADES:
            return GRADES[spec]
        raise EdlError(f"unknown grade {spec!r}: use a finish preset ({', '.join(chains.PRESETS)}), "
                       f"{', '.join(g for g in GRADES if g != 'none')}, none or {{filter: ...}}")

    def path(self, p):
        return str(Path(self.edl_dir, p))

    def font(self, path=None):
        path = path or self.default_font
        if path is None:
            return self._builtin_font()
        src = Path(self.path(path))
        if not src.is_file():
            raise EdlError(f"font {src} does not exist")
        return self._stage_font(src.read_bytes(), src.stem, src.suffix)

    def _builtin_font(self):
        from PIL import ImageFont

        f = ImageFont.load_default()
        data = getattr(f, "font_bytes", None)
        if not data:
            raise EdlError("this Pillow has no FreeType, so it has no default font: give 'font' in the EDL or --font")
        return self._stage_font(data, "-".join(f.getname()).replace(" ", ""), ".ttf")

    def _stage_font(self, data, stem, suffix):
        name = f"{stem}_{hashlib.sha1(data, usedforsecurity=False).hexdigest()[:12]}{suffix}"
        # A drive colon in fontfile breaks the filtergraph parser, so drawtext gets a path relative to the work dir.
        dst = self.work / "fonts" / name
        if not dst.exists():
            dst.write_bytes(data)
        return f"fonts/{name}"

    def text(self, s):
        h = _key(s)[:12]
        p = self.work / "text" / f"{h}.txt"
        if not p.exists():
            p.write_text(s, encoding="utf-8")
        return f"text/{h}.txt"


def fade_alpha_expr(a, b, f):
    if f <= 0:
        return f"between(t,{a:.4f},{b:.4f})"
    return (f"if(lt(t,{a:.4f}),0,if(lt(t,{a + f:.4f}),(t-{a:.4f})/{f:.4f},"
            f"if(lt(t,{b - f:.4f}),1,if(lt(t,{b:.4f}),({b:.4f}-t)/{f:.4f},0))))")


def title_graph(t, base, seg_s, t0, shot_s, ctx, tag, add_input=None):
    k, W, H, fps = ctx.k, ctx.W, ctx.H, ctx.fps
    a = t0 + float(t.get("at", 0.0))
    b = a + float(t["dur"]) if "dur" in t else t0 + shot_s
    f = float(t.get("fade", 0.5))
    f = min(f, (b - a) / 2)
    lines, cur = [], base
    if t.get("shade"):
        lines.append(f"color=c=black@{float(t['shade']):.3f}:s={W}x{H}:r={fps}:d={seg_s:.4f},"
                     f"format=rgba,fade=t=in:st={a:.4f}:d={f:.4f}:alpha=1,"
                     f"fade=t=out:st={b - f:.4f}:d={f:.4f}:alpha=1[{tag}sh]")
        lines.append(f"[{cur}][{tag}sh]overlay=0:0:format=gbrp[{tag}b0]")
        cur = f"{tag}b0"
    bar = t.get("bar")
    if bar:
        bw = int(round(float(bar.get("width", 480)) * k / 2) * 2)
        bh = max(2, int(round(float(bar.get("height", 6)) * k)))
        by = float(bar.get("y", 0)) * k
        lines.append(f"color=c={hex_color(bar.get('color', '#FF9404'))}:s={bw}x{bh}:r={fps}:"
                     f"d={seg_s:.4f},format=rgba,fade=t=in:st={a:.4f}:d={f:.4f}:alpha=1,"
                     f"fade=t=out:st={b - f:.4f}:d={f:.4f}:alpha=1[{tag}bar]")
        bx = "(W-w)/2" if bar.get("x", "center") == "center" else f"{float(bar['x']) * k:.1f}"
        lines.append(f"[{cur}][{tag}bar]overlay=x={bx}:y=H/2+{by:.1f}:format=gbrp[{tag}b1]")
        cur = f"{tag}b1"
    for j, im in enumerate(t.get("images", [])):
        idx = add_input(["-loop", "1", "-framerate", str(fps), "-t", f"{seg_s + 1:.4f}",
                         "-i", ctx.path(im["file"])])
        iw = int(round(float(im.get("width", 600)) * k / 2) * 2)
        ix = "(W-w)/2" if im.get("x", "center") == "center" else f"{float(im['x']) * k:.1f}"
        iy = float(im.get("y", 0)) * k
        lines.append(f"[{idx}:v]format=rgba,scale={iw}:-2:flags=lanczos,setpts=PTS-STARTPTS,"
                     f"fade=t=in:st={a:.4f}:d={f:.4f}:alpha=1,"
                     f"fade=t=out:st={b - f:.4f}:d={f:.4f}:alpha=1[{tag}im{j}]")
        lines.append(f"[{cur}][{tag}im{j}]overlay=x={ix}:y=H/2+{iy:.1f}-h/2:format=gbrp[{tag}i{j}]")
        cur = f"{tag}i{j}"
    alpha = fade_alpha_expr(a, b, f)
    dts = []
    for ln in t.get("lines", []):
        font = ctx.font(ln.get("font", t.get("font")))
        size = int(round(float(ln.get("size", 72)) * k))
        x = ln.get("x", "center")
        xs = "(w-text_w)/2" if x == "center" else f"{float(x) * k:.1f}"
        ys = f"(h-text_h)/2+{float(ln.get('y', 0)) * k:.1f}"
        sh = max(1, int(round(float(ln.get("shadow", 3)) * k)))
        dts.append(f"drawtext=fontfile={font}:textfile={ctx.text(str(ln['text']))}:"
                   f"expansion=none:fontsize={size}:fontcolor={hex_color(ln.get('color', '#FFFFFF'))}:"
                   f"x={xs}:y={ys}:shadowcolor=black@0.55:shadowx={sh}:shadowy={sh}:"
                   f"alpha='{alpha}'")
    if dts:
        lines.append(f"[{cur}]" + ",".join(dts) + f"[{tag}out]")
        cur = f"{tag}out"
    return lines, cur


def _film(src, ctx):
    folder = Path(ctx.path(src["film"]))
    film, _ = footage.film_source(folder, footage.read_film_json(folder))
    return {**{k: v for k, v in src.items() if k != "film"}, **film}


def build_segment(s, i, ctx):  # noqa: C901 pre-existing when the slop gate went on
    fps = ctx.fps
    hin, hout = s["_hin"], s["_hout"]
    shot_f = s["_e1"] - s["_e0"]
    nframes = hin + shot_f + hout
    seg_s = nframes / fps
    v0, v1 = -hin / fps, (shot_f + hout) / fps
    src = s.get("source") or {}
    if "film" in src:
        src = _film(src, ctx)
    kf = s["_kf"]
    inputs = []
    graph = []
    warn = []

    v, cum = remap_grid(kf, v0, v1)
    src_in = float(s.get("in", 0.0))
    a = src_in + cum
    o = v - v0
    src_start, src_end = float(a[0]), float(a[-1])

    if "slate" in src:
        col = hex_color(src.get("color", "#1C1C1C"))
        inputs += ["-f", "lavfi", "-i", f"color=c={col}:s={ctx.W}x{ctx.H}:r={fps}:d={seg_s + 1:.4f}"]
        font = ctx.font(src.get("font"))
        size = int(round(float(src.get("size", 48)) * ctx.k))
        chain = ["setpts=PTS-STARTPTS",
                 f"drawtext=fontfile={font}:textfile={ctx.text(str(src['slate']))}:expansion=none:"
                 f"fontsize={size}:fontcolor=0xD0D0D0:x=(w-text_w)/2:y=(h-text_h)/2"]
        src_fps = fps
        s.setdefault("grade", "title")
    elif "color" in src:
        inputs += ["-f", "lavfi", "-i",
                   f"color=c={hex_color(src['color'])}:s={ctx.W}x{ctx.H}:r={fps}:d={seg_s + 1:.4f}"]
        chain = ["setpts=PTS-STARTPTS"]
        src_fps = fps
    else:
        read_start = max(0.0, src_start)
        pad = max(0.0, -src_start)
        read_len = src_end - read_start + 1.0
        freeze = s.get("freeze")
        if freeze is not None:
            read_start, pad, read_len = float(freeze), 0.0, 0.5
        if "pattern" in src:
            pattern = ctx.path(src["pattern"])
            if "fps" not in src:
                raise EdlError(f"shot {s['id']}: an image sequence needs source fps")
            src_fps = float(src["fps"])
            first, last = footage.sequence_range(pattern)
            first = int(src.get("start_number", first))
            sn = first + int(math.floor(read_start * src_fps + 1e-6))
            if freeze is not None:
                sn = min(first + int(round(read_start * src_fps)), last)
            if freeze is None and (src_end * src_fps) > (last - first):
                warn.append(f"source ends at {(last - first) / src_fps:.2f} s, shot needs "
                            f"{src_end:.2f} s: last frame held")
            inputs += ["-framerate", f"{src_fps:g}", "-start_number", str(sn),
                       "-t", f"{read_len:.4f}", "-i", pattern]
            read_start = (sn - first) / src_fps
            pad = max(0.0, -src_start)
        elif "video" in src:
            path = ctx.path(src["video"])
            src_fps = float(src.get("fps") or footage.ffprobe_fps(path))
            inputs += ["-ss", f"{read_start:.4f}", "-t", f"{read_len:.4f}", "-i", path]
        else:
            raise EdlError(f"shot {s['id']}: source needs pattern, video, film, color or slate")
        if src_start < 0 and freeze is None:
            warn.append(f"handle starts {-src_start:.2f} s before the source: first frame held")
        chain = ["setpts=PTS-STARTPTS"]
        if pad > 0:
            chain.append(f"tpad=start_mode=clone:start_duration={pad:.4f}")
        min_speed = float(np.min(speed_at(v, kf)))
        try:
            mb = None if ctx.draft else parse_mblur(s.get("mblur"))
        except EdlError as err:
            raise EdlError(f"shot {s['id']}: {err}") from err
        if mb and freeze is None:
            shutter, mult, search = mb
            mult = mult or max(1, int(round(400 / src_fps)))
            slow = min_speed < 0.99
            mbc = chains.motion_blur_chain(int(round(src_fps)), int(round(src_fps)) if slow else fps,
                                           shutter, mult, speed=min_speed if slow else 1.0, shutter_fps=fps)
            if search:
                mbc = mbc.replace("vsbmc=1", f"vsbmc=1:search_param={search}", 1)
            chain.append(mbc)
        base = read_start - pad
        rel = a - base
        terms, o0 = [], float(o[0])
        pieces = []
        for j in range(len(rel) - 1):
            w = rel[j + 1] - rel[j]
            slope = (o[j + 1] - o[j]) / w if w > 1e-9 else 0.0
            if pieces and abs(pieces[-1][0] - slope) < 1e-9:
                pieces[-1][2] += w
            else:
                pieces.append([slope, rel[j], w])
        if not pieces:
            pieces = [[1.0, rel[0], 1.0]]
        pieces[-1][2] = 1e6
        for slope, r0, w in pieces:
            terms.append(f"{slope:.9f}*clip(T-{r0:.6f},0,{w:.6f})")
        if freeze is not None:
            chain = ["setpts=PTS-STARTPTS", "trim=end_frame=1",
                     f"tpad=stop_mode=clone:stop_duration={seg_s + 1:.4f}"]
        else:
            chain.append(f"setpts='({o0:.6f}+{'+'.join(terms)})/TB'")
        interp = "none" if freeze is not None or mb else s.get("interp", "auto")
        if interp == "auto":
            interp = "mci" if min_speed < 0.99 and src_fps * min_speed < fps * 0.95 else "none"
        if interp == "mci":
            chain.append(f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
        elif interp == "blend":
            chain.append(f"framerate=fps={fps}")
        s["_interp"] = interp
        if "crop" in s:
            cx, cy, cw, ch = s["crop"]
            chain.append(f"crop={cw}:{ch}:{cx}:{cy}")
        if s.get("hflip"):
            chain.append("hflip")
    chain.append(f"fps={fps}")
    chain.append(f"scale={ctx.W}:{ctx.H}:flags=lanczos:force_original_aspect_ratio=increase")
    chain.append(f"crop={ctx.W}:{ctx.H}")
    chain.append("format=gbrp")
    try:
        gc = "" if s.get("no_grade") else ctx.grade_chain(s.get("grade", ctx.grade), "fx", i + 1)
    except (EdlError, ValueError) as err:
        raise EdlError(f"shot {s['id']}: {err}") from err
    if gc:
        if "mergeplanes" in gc:
            # Image sequences carry SAR 0:1, and mergeplanes refuses planes with mixed SAR.
            chain.append("setsar=1")
        chain.append(gc)
    graph.append("[0:v]" + ",".join(chain) + "[g]")
    cur = "g"

    def add_input(args):
        n_in = sum(1 for x in inputs if x == "-i")
        inputs.extend(args)
        return n_in

    ov = s.get("overlay")
    if ov:
        idx = sum(1 for x in inputs if x == "-i")
        opat = ctx.path(ov["pattern"])
        ofps = float(ov.get("fps", fps))
        ofirst, _ = footage.sequence_range(opat)
        osn = ofirst + int(round(float(ov.get("start", 0.0)) * ofps))
        inputs += ["-framerate", f"{ofps:g}", "-start_number", str(osn), "-i", opat]
        off = hin / fps + float(ov.get("at", 0.0))
        of = float(ov.get("fade", 0.25))
        ochain = ["format=rgba"]
        if "dur" in ov:
            ochain.append(f"trim=duration={float(ov['dur']):.4f}")
        ochain += [f"scale={ctx.W}:{ctx.H}", f"setpts=PTS-STARTPTS+{off:.4f}/TB", f"fps={fps}"]
        if of > 0:
            ochain.append(f"fade=t=in:st={off:.4f}:d={of:.4f}:alpha=1")
            if "dur" in ov:
                ochain.append(f"fade=t=out:st={off + float(ov['dur']) - of:.4f}:d={of:.4f}:alpha=1")
        graph.append(f"[{idx}:v]" + ",".join(ochain) + "[ov]")
        graph.append(f"[{cur}][ov]overlay=0:0:eof_action=pass:repeatlast=0:format=gbrp[gov]")
        cur = "gov"

    if s.get("title"):
        tl, cur = title_graph(s["title"], cur, seg_s, hin / fps, shot_f / fps, ctx, "t", add_input)
        graph += tl

    # On gbrp the fade filter uses a black level of 16, so the dips run after the conversion to yuv420p.
    dips = []
    if s.get("_dip_in"):
        dips.append(f"fade=t=in:st={hin / fps:.4f}:d={s['_dip_in'] / fps:.4f}")
    if s.get("_dip_out"):
        dips.append(f"fade=t=out:st={(hin + shot_f - s['_dip_out']) / fps:.4f}:"
                    f"d={s['_dip_out'] / fps:.4f}")
    graph.append(f"[{cur}]tpad=stop_mode=clone:stop_duration={max(5.0, seg_s + 1):g},"
                 f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
                 + "".join("," + d for d in dips) + "[vout]")
    gtext = ";\n".join(graph) + "\n"
    sig, _ = footage.input_signature(inputs)
    lut_keys = "".join(luts.recipe_key(p, luts.SIZE) for n, p in sorted(luts.LUTS.items()) if f"{n}.cube" in gtext)
    base_key = json.dumps(inputs) + gtext + str(nframes) + ctx.seg_preset + str(ctx.seg_crf) + lut_keys
    key = _key(base_key + sig)[:16]
    out = ctx.work / "seg" / f"{i:02d}_{s['id']}_{key}.mp4"
    gfile = ctx.work / "seg" / f"{i:02d}_{s['id']}_{key}.graph.txt"
    args = (["ffmpeg", "-y", "-v", "error", "-nostdin"] + inputs +
            ["-/filter_complex", str(gfile), "-map", "[vout]", "-an",
             "-c:v", "libx264", "-preset", ctx.seg_preset, "-crf", str(ctx.seg_crf), "-tune", "grain",
             "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-colorspace", "bt709", "-color_range", "tv", "-r", str(fps),
             "-frames:v", str(nframes), str(out)])
    return {"id": s["id"], "args": args, "graph": gtext, "gfile": gfile, "out": out,
            "frames": nframes, "warn": warn}


def sfx_time(e, plan):
    fps = plan["fps"]
    t = float(e.get("at", 0.0))
    if "shot" in e:
        ids = {s["id"]: s for s in plan["shots"]}
        if e["shot"] not in ids:
            raise EdlError(f"sfx {e.get('file')}: shot {e['shot']!r} is not in the EDL")
        t += ids[e["shot"]]["_e0"] / fps
    elif "beat" in e or "bar" in e:
        if plan["grid"] is None:
            raise EdlError(f"sfx {e.get('file')}: beat and bar need a beat grid")
        t += plan["grid"].beat_time(int(e["beat"])) if "beat" in e else plan["grid"].bar_time(int(e["bar"]))
    return t


def build_assembly(edl, plan, segs, ctx, out_path):
    fps = ctx.fps
    out = edl.get("output") or {}
    shots = plan["shots"]
    total_s = plan["total_frames"] / fps
    inputs, g = [], []
    for sg in segs:
        inputs += ["-i", str(sg["out"])]
    for i in range(len(segs)):
        g.append(f"[{i}:v]settb=AVTB,setpts=PTS-STARTPTS[v{i}]")
    cur = "v0"
    for i in range(1, len(segs)):
        tr = shots[i]["_tr"]
        e = shots[i]["_e0"]
        if tr["type"] in ("cut", "dip"):
            g.append(f"[{cur}][v{i}]concat=n=2:v=1:a=0[c{i}]")
        else:
            d = tr["frames"] / fps
            # xfade starts at the first frame at or after offset, so an offset that rounds up slips a frame.
            off = (e - tr["frames"] // 2) / fps - 1e-4
            if tr["type"] == "whip":
                dirn = tr.get("dir", "left")
                if dirn not in ("left", "right", "up", "down"):
                    raise EdlError(f"shot {shots[i]['id']}: whip dir {dirn!r}: use left, right, up or down")
                name = {"left": "slideleft", "right": "slideright",
                        "up": "slideup", "down": "slidedown"}[dirn]
                ang = 0 if dirn in ("left", "right") else 90
                r = float(tr.get("blur", 60)) * ctx.k
                q = d / 4
                stages = [(off, off + q, r * 0.4), (off + q, off + 3 * q, r),
                          (off + 3 * q, off + d, r * 0.4)]
                blur = ",".join(f"dblur=angle={ang}:radius={rr:.1f}:"
                                f"enable='between(t,{a0:.4f},{a1:.4f})'"
                                for a0, a1, rr in stages)
                g.append(f"[{cur}][v{i}]xfade=transition={name}:duration={d:.6f}:"
                         f"offset={off:.6f},{blur}[c{i}]")
            else:
                name = tr.get("xfade") or XFADE[tr["type"]]
                g.append(f"[{cur}][v{i}]xfade=transition={name}:duration={d:.6f}:"
                         f"offset={off:.6f}[c{i}]")
        cur = f"c{i}"
    vf = []
    fi, fo = float(out.get("fade_in", 0)), float(out.get("fade_out", 0))
    if fi > 0:
        vf.append(f"fade=t=in:st=0:d={fi:.4f}")
    if fo > 0:
        vf.append(f"fade=t=out:st={total_s - fo:.4f}:d={fo:.4f}")
    vf.append("format=yuv420p")
    g.append(f"[{cur}]" + ",".join(vf) + "[vout]")

    a_in, a_lines = build_audio(edl, plan, ctx, len(segs), with_music=True)
    inputs += a_in
    g += a_lines
    gfile = write_graph(ctx.work, "assembly", ";\n".join(g) + "\n")
    crf = 23 if ctx.draft else int(out.get("crf", 18))
    preset = "ultrafast" if ctx.draft else out.get("preset", "medium")
    tune = [] if ctx.draft or not out.get("tune") else ["-tune", str(out["tune"])]
    return (["ffmpeg", "-y", "-v", "error", "-nostdin"] + inputs +
            ["-/filter_complex", str(gfile), "-map", "[vout]", "-map", "[aout]",
             "-c:v", "libx264", "-preset", preset, "-crf", str(crf)] + tune +
            ["-profile:v", "high",
             "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-colorspace", "bt709", "-color_range", "tv", "-r", str(fps),
             "-frames:v", str(plan["total_frames"]),
             "-c:a", "aac", "-b:a", str(out.get("audio_bitrate", "256k")), "-ar", "48000",
             "-movflags", "+faststart", str(out_path)])


def gain_expr(points):
    pts = sorted((float(t), float(d)) for t, d in points)
    terms = [f"{pts[0][1]:.3f}"]
    for (t0, d0), (t1, d1) in zip(pts, pts[1:], strict=False):
        if t1 > t0 and d1 != d0:
            terms.append(f"{(d1 - d0) / (t1 - t0):.6f}*clip(t-{t0:.4f},0,{t1 - t0:.4f})")
    return f"pow(10,({'+'.join(terms)})/20)"


def build_audio(edl, plan, ctx, nin, with_music=True):
    out = edl.get("output") or {}
    total_s = plan["total_frames"] / ctx.fps
    inputs, g, alabels = [], [], []
    music = edl.get("music") or {}
    sfx = edl.get("sfx") or []
    duck = []
    for e in sfx:
        if float(e.get("duck_db", 0)) != 0:
            t = sfx_time(e, plan)
            ln = float(e.get("duck_len", 1.0))
            duck.append((t, t + ln, 10 ** (float(e["duck_db"]) / 20)))
    if with_music and music.get("file"):
        inputs += ["-i", ctx.path(music["file"])]
        st = float(music.get("start", 0.0))
        ch = ["aresample=48000", "aformat=channel_layouts=stereo"]
        if st >= 0:
            ch += [f"atrim=start={st:.4f}", "asetpts=PTS-STARTPTS"]
        else:
            ch += [f"adelay={-st * 1000:.0f}:all=1"]
        ch.append(f"volume={float(music.get('gain_db', 0)):.2f}dB")
        if music.get("gain_points"):
            ch.append(f"volume='{gain_expr(music['gain_points'])}':eval=frame")
        if duck:
            parts = []
            for a0, a1, gfac in duck:
                parts.append(f"(1-{1 - gfac:.4f}*clip(min((t-{a0:.3f})/0.06,({a1:.3f}-t)/0.06),0,1))")
            ch.append(f"volume='{'*'.join(parts)}':eval=frame")
        ch += ["apad", f"atrim=end={total_s:.4f}"]
        mfi, mfo = float(music.get("fade_in", 0)), float(music.get("fade_out", 0))
        if mfi > 0:
            ch.append(f"afade=t=in:st=0:d={mfi:.4f}")
        if mfo > 0:
            st_fo = float(music.get("fade_out_at", total_s - mfo))
            ch.append(f"afade=t=out:st={st_fo:.4f}:d={mfo:.4f}")
        g.append(f"[{nin}:a]" + ",".join(ch) + "[mus]")
        alabels.append("mus")
        nin += 1
    for j, e in enumerate(sfx):
        if "file" not in e:
            raise EdlError(f"sfx {j}: give a file")
        inputs += ["-i", ctx.path(e["file"])]
        t = sfx_time(e, plan)
        skip = float(e.get("in", 0.0)) + max(0.0, -t)
        ch = ["aresample=48000", "aformat=channel_layouts=stereo"]
        if skip > 0:
            ch += [f"atrim=start={skip:.4f}", "asetpts=PTS-STARTPTS"]
        dur = e.get("dur")
        if dur is not None:
            dur = float(dur) - max(0.0, -t)
            ch.append(f"atrim=end={dur:.4f}")
        if float(e.get("fade_in", 0)) > 0:
            ch.append(f"afade=t=in:st=0:d={float(e['fade_in']):.4f}")
        if float(e.get("fade_out", 0)) > 0 and dur is not None:
            fo = float(e["fade_out"])
            ch.append(f"afade=t=out:st={max(0.0, dur - fo):.4f}:d={fo:.4f}")
        ch += [f"volume={float(e.get('gain_db', 0)):.2f}dB", f"adelay={max(0, t) * 1000:.0f}:all=1"]
        g.append(f"[{nin}:a]" + ",".join(ch) + f"[sfx{j}]")
        alabels.append(f"sfx{j}")
        nin += 1
    lim = ",alimiter=limit=0.891:level=false:latency=true" if out.get("limiter", True) else ""
    if not alabels:
        g.append(f"anullsrc=r=48000:cl=stereo,atrim=end={total_s:.4f}[aout]")
    elif len(alabels) == 1:
        g.append(f"[{alabels[0]}]apad,atrim=end={total_s:.4f}{lim}[aout]")
    else:
        g.append("".join(f"[{x}]" for x in alabels)
                 + f"amix=inputs={len(alabels)}:duration=longest:dropout_transition=0:normalize=0,"
                 f"apad,atrim=end={total_s:.4f}{lim}[aout]")
    return inputs, g
