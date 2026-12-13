"""Burns a label into a video, so that the video says what it shows when someone opens or shares it alone.

The label is white text on a dark band at the bottom centre of each frame, as wide as the text, so that it
does not cover the overlay panels in the corners. The file also gets the label as its title
(the first line) and its comment (the other lines). The game capture (python -m beamng.replay.capture) labels the
game videos the same way. Use this tool for the real videos:

    py replay_viewer.label --video w0174.62.real.mp4 --out labeled/w0174.62.real.mp4 \\
        --text "Real car, GoPro, day 93, HyperSmooth undone" --text "w0174.62, clip 173.62 s to 179.69 s"

`py` runs Python with -I. See overlay_video/README.md, "Pipeline".

It encodes with libx264 at CRF 18 and copies the audio. On Windows the encode runs at below-normal priority.
"""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FONT_PX = 15
PAD_PX = 6
BAND_ALPHA = 170
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def band_image(lines, font_px=FONT_PX):
    """The label band: the lines in white on a dark, partly clear band as wide as the longest line."""
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(size=font_px)
    line_h = round(font_px * 1.3)
    width = round(max(font.getlength(line) for line in lines)) + 2 * PAD_PX
    img = Image.new("RGBA", (width, len(lines) * line_h + 2 * PAD_PX), (0, 0, 0, BAND_ALPHA))
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((PAD_PX, PAD_PX + i * line_h), line, font=font, fill=(255, 255, 255, 255))
    return img


def ffmpeg_command(video, band_png, out, lines):
    """Puts the band at the bottom centre of every frame, copies the audio and sets the title and the comment."""
    return ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(band_png),
            "-filter_complex", "[0:v][1:v]overlay=(main_w-overlay_w)/2:main_h-overlay_h[v]", "-map", "[v]", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy",
            "-metadata", f"title={lines[0]}", "-metadata", f"comment={'. '.join(lines[1:])}",
            "-movflags", "+faststart", str(out)]


def label(video, out, lines):
    out = Path(out)
    # ffmpeg -y truncates the output, so it must not be the input under another name or a hard link.
    if out.resolve() == Path(video).resolve() or (out.exists() and os.path.samefile(out, video)):
        raise ValueError("write the labeled video to another file")
    out.parent.mkdir(parents=True, exist_ok=True)
    flags = BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
    with tempfile.TemporaryDirectory() as tmp:
        band = Path(tmp) / "band.png"
        band_image(lines).save(band)
        # An absolute path, so that an output named "-x.mp4" is not read as an ffmpeg option.
        subprocess.run(ffmpeg_command(video, band, out.absolute(), lines), check=True, creationflags=flags)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--video", required=True)
    p.add_argument("--out", required=True, help="the labeled video, not the input file")
    p.add_argument("--text", action="append", required=True, help="a line of the label. Repeat it")
    a = p.parse_args(argv)
    label(a.video, a.out, a.text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
