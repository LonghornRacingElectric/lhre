import hashlib
from pathlib import Path

import numpy as np


def to_lin(a):
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def to_srgb(a):
    a = np.clip(a, 0.0, 1.0)
    return np.where(a <= 0.0031308, a * 12.92, 1.055 * a ** (1 / 2.4) - 0.055)


def lanczos2_taps():
    # Output pixel j is centred between source pixels 2j and 2j+1, so the 8 taps sit at offsets -3 to 4 from 2j.
    d = (np.arange(-3, 5) - 0.5) / 2.0
    w = np.sinc(d) * np.sinc(d / 2.0)
    return w / w.sum()


W2 = lanczos2_taps()


def half_lanczos2(a):
    for axis in (0, 1):
        n = a.shape[axis] // 2
        pad = [(0, 0)] * a.ndim
        pad[axis] = (3, 4)
        b = np.pad(a, pad, mode="edge")
        acc = None
        for k, wk in enumerate(W2):
            sl = [slice(None)] * a.ndim
            sl[axis] = slice(k, k + 2 * n, 2)
            term = wk * b[tuple(sl)]
            acc = term if acc is None else acc + term
        a = acc
    return a


def ss_frame(png, path, fmt="png8", quality=97, delete=True):
    from PIL import Image
    in_memory = isinstance(png, Image.Image)
    a = np.asarray((png if in_memory else Image.open(png)).convert("RGB"), np.float32) / 255.0
    lin = half_lanczos2(to_lin(a).astype(np.float32))
    s = to_srgb(lin)
    path = Path(path)
    tmp = path.with_name(path.stem + ".part" + path.suffix)
    if fmt == "png16":
        import cv2  # Pillow cannot write a 16-bit RGB PNG
        v = (s * 65535.0 + 0.5).astype(np.uint16)
        cv2.imwrite(str(tmp), v[..., ::-1], [cv2.IMWRITE_PNG_COMPRESSION, 3])
    else:
        im = Image.fromarray((s * 255.0 + 0.5).astype(np.uint8))
        if fmt == "jpg":
            im.save(tmp, "JPEG", quality=quality, subsampling=0)
        else:
            im.save(tmp, "PNG", compress_level=3)
    # A frame appears under its own name only when whole, so a resumed pass can trust it.
    tmp.replace(path)
    if delete and not in_memory:
        Path(png).unlink()
    return hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()


def downscale(path, size):
    from PIL import Image
    a = to_lin(np.asarray(Image.open(path).convert("RGB"), np.float32) / 255.0)
    ch = [np.asarray(Image.fromarray(np.ascontiguousarray(a[..., i], np.float32))
                     .resize(size, Image.Resampling.LANCZOS)) for i in range(3)]
    return Image.fromarray((to_srgb(np.stack(ch, -1)) * 255.0 + 0.5).astype(np.uint8))


def downscale_folder(src, dst, size, quality):
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    files = sorted(Path(src).glob("f_*.jpg"))
    for f in files:
        downscale(f, size).save(dst / f.name, quality=quality)
    return len(files)
