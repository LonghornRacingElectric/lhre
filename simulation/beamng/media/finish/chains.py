from pathlib import Path

from beamng.media.finish import luts

PRESETS = {
    "course": dict(lut="lhr_golden", sharpen=0.30, glow=(0.78, 0.14, (1.0, 0.66, 0.40)),
                   vignette=0.25, grain=(13, 0.65), ca=0.0),
    "garage_night": dict(lut="lhr_night", sharpen=0.20, glow=(0.70, 0.20, (1.0, 0.72, 0.50)),
                         vignette=0.32, grain=(15, 0.70), ca=0.0),
    "gopro": dict(lut="lhr_golden", sharpen=0.35, glow=(0.82, 0.08, (1.0, 0.80, 0.62)),
                  vignette=0.22, grain=(9, 0.55), ca=0.0012),
    "title": dict(lut=None, sharpen=0.0, glow=None, vignette=0.25, grain=(11, 0.65), ca=0.0),
}


def settings(preset):
    if isinstance(preset, dict):
        return preset
    if preset not in PRESETS:
        raise ValueError(f"unknown finish preset {preset!r}: use one of {', '.join(PRESETS)}")
    return PRESETS[preset]


def ff_path(p):
    # Option level: escape : and '. Graph level: quote, and close the quote around each '.
    s = str(Path(p).resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return "'" + s.replace("'", "'\\''") + "'"


def grade(preset, lut_dir=luts.OUT):
    lut = settings(preset)["lut"]
    return f"lut3d=file={ff_path(Path(lut_dir) / (lut + '.cube'))}:interp=tetrahedral" if lut else "null"


def chain(preset, w=1920, h=1080, *, lut_dir=luts.OUT, tag="fx", seed=1, lut=True, texture=True):
    p = settings(preset)
    k = h / 1080.0
    parts = ["format=gbrp"]
    if lut and p["lut"]:
        parts.append(grade(p, lut_dir))
    if not texture:
        return ",".join(parts)
    if p["sharpen"]:
        parts.append(f"cas=strength={p['sharpen']:.2f}")
    s = ",".join(parts)
    if p["glow"]:
        s += "," + _glow(w, h, *p["glow"], tag=tag)
    if p["ca"]:
        s += "," + _ca(w, h, p["ca"], tag=tag)
    s += f",vignette=angle={p['vignette']:.3f}:mode=forward:eval=init:dither=1"
    if p["grain"]:
        st, size = p["grain"]
        s += "," + _grain(st, size * k, seed, tag=tag)
    return s


def _glow(w, h, thr, opacity, tint, tag):
    qw, qh = max(2, (w // 4) // 2 * 2), max(2, (h // 4) // 2 * 2)
    t = int(round(thr * 255))
    # pow() of a value under the threshold is positive too, so if() keeps those values at 0.
    knee = f"if(gt(val,{t}),pow((val-{t})/{255 - t},2)*255,0)"
    tr, tg, tb = tint
    return (f"split=2[{tag}m][{tag}h];"
            f"[{tag}h]scale={qw}:{qh}:flags=area,lutrgb=r='{knee}':g='{knee}':b='{knee}',"
            f"split=2[{tag}h1][{tag}h2];"
            f"[{tag}h1]gblur=sigma={2.0 * h / 1080:.2f}[{tag}t];"
            f"[{tag}h2]gblur=sigma={12.0 * h / 1080:.2f}[{tag}w];"
            f"[{tag}t][{tag}w]blend=all_mode=average,"
            f"scale={w}:{h}:flags=bicubic,"
            f"colorchannelmixer=rr={tr}:gg={tg}:bb={tb},format=gbrp[{tag}g];"
            f"[{tag}m][{tag}g]blend=all_mode=screen:all_opacity={opacity:.3f}")


def _ca(w, h, e, tag):
    rw, rh = int(round(w * (1 + e) / 2) * 2), int(round(h * (1 + e) / 2) * 2)
    bw, bh = int(round(w * (1 - e) / 2) * 2), int(round(h * (1 - e) / 2) * 2)
    # mergeplanes refuses inputs with a non-square sample aspect ratio, hence setsar=1.
    return (f"format=gbrp,extractplanes=r+g+b[{tag}r][{tag}gp][{tag}b];"
            f"[{tag}r]scale={rw}:{rh}:flags=bicubic,crop={w}:{h},setsar=1[{tag}r2];"
            f"[{tag}b]scale={bw}:{bh}:flags=bicubic,pad={w}:{h}:-1:-1,"
            f"fillborders=left={(w - bw) // 2}:right={(w - bw) // 2}:top={(h - bh) // 2}:"
            f"bottom={(h - bh) // 2}:mode=smear,setsar=1[{tag}b2];"
            f"[{tag}gp][{tag}b2][{tag}r2]mergeplanes=map0s=0:map0p=0:map1s=1:map1p=0:"
            f"map2s=2:map2p=0:format=gbrp")


def _grain(strength, sigma, seed, tag):
    # noise works in 8 bits only. 128/255 is not half scale, so the 16-bit lutyuv moves it to exactly half.
    return (f"scale=out_color_matrix=bt709:out_range=pc,format=yuv444p16le,split=2[{tag}y][{tag}n];"
            f"[{tag}n]format=yuv444p,lutyuv=y=128:u=128:v=128,"
            f"noise=c0s={int(strength)}:c0f=t:c0_seed={seed},"
            f"gblur=sigma={sigma:.2f}:planes=1,format=yuv444p16le,"
            f"lutyuv=y=val-128:u=32768:v=32768[{tag}gr];"
            f"[{tag}y][{tag}gr]blend=c0_mode=overlay:c1_mode=normal:c2_mode=normal,"
            f"scale=in_color_matrix=bt709:in_range=pc,format=gbrp")


def spill_rolloff(w=1920, h=1080, t_off=None, fade=0.4, tag="sp"):
    red = ("clip(((r(X,Y)-b(X,Y))/(r(X,Y)+1)-0.25)/0.25,0,1)*clip((r(X,Y)-g(X,Y))/(r(X,Y)+1)*4,0,1)"
           "*clip((r(X,Y)-60)/80,0,1)*255")
    green = "clip((g(X,Y)-r(X,Y))/(g(X,Y)+1)*4,0,1)*clip((g(X,Y)-50)/60,0,1)*255"
    gate = "clip(1+(r(X,Y)-g(X,Y))/(g(X,Y)+1)*4,0,1)"
    if t_off is not None:
        gate += f"*clip(({t_off}-T)/{fade},0,1)"
    gate += "*255"
    q, half = f"{w // 4}:{h // 4}", f"{w // 2}:{h // 2}"
    # gbrp planes: c0 is G, c1 is B, c2 is R.
    return (f"split=3[{tag}0][{tag}1][{tag}2];"
            f"[{tag}1]scale={q}:flags=area,split=2[{tag}q1][{tag}q2];"
            f"[{tag}q1]geq=r='{red}':g='{red}':b='{red}'," + ",".join(["dilation"] * 10)
            + f",gblur=sigma=6[{tag}r0];"
            f"[{tag}q2]geq=r='{green}':g='{green}':b='{green}'," + ",".join(["dilation"] * 4)
            + f",gblur=sigma=3[{tag}gr];"
            f"[{tag}r0][{tag}gr]blend=all_expr='A*(1-B/255)',scale={w}:{h}:flags=bicubic[{tag}r];"
            f"[{tag}2]scale={half}:flags=area,geq=r='{gate}':g='{gate}':b='{gate}',"
            f"scale={w}:{h}:flags=bicubic[{tag}g];"
            f"[{tag}r][{tag}g]blend=all_mode=multiply[{tag}m];"
            f"[{tag}0][{tag}m]blend=c0_expr='A-B/255*max(A-60,0)*0.85':c1_expr='A-B/255*max(A-50,0)*0.9'"
            ":c2_expr='A-B/255*max(A-100,0)*0.55'")


def downscale_chain(w=1920, h=1080):
    return (f"zscale=tin=iec61966-2-1:t=linear:min=gbr:m=gbr:rin=full:r=full,format=gbrpf32le,"
            f"zscale=w={w}:h={h}:f=lanczos:param_a=2,"
            f"zscale=tin=linear:t=iec61966-2-1,format=gbrp")


def motion_blur_chain(src_fps=100, out_fps=50, shutter=180.0, mult=4, speed=1.0, shutter_fps=50.0):
    hi = src_fps * mult
    # Slow motion: the exposure is a share of a shutter_fps output frame, shortened by the speed.
    exposure = shutter / 360.0 / shutter_fps * speed if speed != 1.0 else shutter / 360.0 / out_fps
    n = max(1, int(round(exposure * hi)))
    mi = "" if mult == 1 else (f"minterpolate=fps={hi}:mi_mode=mci:mc_mode=aobmc:"
                                f"me_mode=bidir:vsbmc=1,")
    if n > 1:
        return f"{mi}tmix=frames={n},fps={out_fps}"
    return f"{mi}fps={out_fps}"


def prep_chain(src_fps=100, out_fps=50, src_w=1920, src_h=1080, w=1920, h=1080, shutter=180.0, mult=4, speed=1.0):
    parts = []
    if (src_w, src_h) != (w, h):
        parts.append(downscale_chain(w, h))
    parts.append(motion_blur_chain(src_fps, out_fps, shutter, mult, speed))
    return ",".join(parts)
