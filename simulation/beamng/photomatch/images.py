"""Put a game screenshot and a photo in the same frame, blend them and measure how far a patch moved."""
import numpy as np
from PIL import Image, ImageDraw, ImageOps
from scipy.signal import fftconvolve

from beamng.photomatch import pose as pose_mod


def crop_to_aspect(img, aspect):
    """Crop the centre of an image to width / height = aspect."""
    w = round(img.height * aspect)
    if w <= img.width:
        x0 = (img.width - w) // 2
        return img.crop((x0, 0, x0 + w, img.height))
    h = round(img.width / aspect)
    y0 = (img.height - h) // 2
    return img.crop((0, y0, img.width, y0 + h))


def frame_pair(game, photo):
    """The game shot cropped to the photo's aspect, and the photo resized to the same pixels.

    This is correct when the game camera has the photo's pose and vertical field of view, and the photo's principal
    point is its centre.
    """
    photo = ImageOps.exif_transpose(photo).convert("RGB")
    game = crop_to_aspect(game.convert("RGB"), photo.width / photo.height)
    return game, photo.resize(game.size, Image.LANCZOS)


def edges(img):
    """Gradient magnitude of the grey image, as floats."""
    gy, gx = np.gradient(np.asarray(img.convert("L"), float))
    return np.hypot(gx, gy)


def _edge_image(img):
    e = edges(img)
    return Image.fromarray(np.uint8(255 * np.clip(e / max(np.percentile(e, 99), 1e-9), 0, 1)))


def blend_sheet(game, photo):
    """Three panels: the game shot, a 50 % blend with the photo, and the edges (photo red, game green)."""
    g, p = frame_pair(game, photo)
    sheet = Image.new("RGB", (3 * g.width, g.height))
    sheet.paste(g, (0, 0))
    sheet.paste(Image.blend(g, p, 0.5), (g.width, 0))
    sheet.paste(Image.merge("RGB", (_edge_image(p), _edge_image(g), Image.new("L", g.size))), (2 * g.width, 0))
    return sheet


def overlay(game, pose, xyz, radius_px=5):
    """Mark where the points project in a game shot from the pose. They must land on the same car features."""
    img = game.convert("RGB")
    d = ImageDraw.Draw(img)
    for u, v in pose_mod.project_game(xyz, pose, img.width, img.height):
        d.ellipse([u - radius_px, v - radius_px, u + radius_px, v + radius_px], outline=(255, 0, 0), width=2)
    return img


def _window_sums(a, h, w):
    c = np.pad(a.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    return c[h:, w:] - c[:-h, w:] - c[h:, :-w] + c[:-h, :-w]


def match_offset(game, photo, box, search_px=70):
    """Where a patch of the game shot is in the photo: (dx, dy, score), photo minus game, in the framed pixels.

    box is (x0, y0, x1, y1) in the game shot after frame_pair. The match is a normalized cross-correlation of the
    edge images, so colour and light differences matter less. A score under about 0.3 is not a reliable match.
    """
    g, p = frame_pair(game, photo)
    ge, pe = edges(g), edges(p)
    x0, y0, x1, y1 = box
    tpl = ge[y0:y1, x0:x1]
    rx0, ry0 = max(0, x0 - search_px), max(0, y0 - search_px)
    reg = pe[ry0:min(pe.shape[0], y1 + search_px), rx0:min(pe.shape[1], x1 + search_px)]
    h, w = tpl.shape
    t = tpl - tpl.mean()
    num = fftconvolve(reg, t[::-1, ::-1], mode="valid")
    var = _window_sums(reg ** 2, h, w) - _window_sums(reg, h, w) ** 2 / (h * w)
    den = np.sqrt(np.clip(var, 0, None)) * np.sqrt((t ** 2).sum())
    ncc = np.where(den > 1e-9, num / np.where(den > 1e-9, den, 1.0), 0.0)
    iy, ix = np.unravel_index(np.argmax(ncc), ncc.shape)
    return int(rx0 + ix - x0), int(ry0 + iy - y0), float(ncc[iy, ix])
