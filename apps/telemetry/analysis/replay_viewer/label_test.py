"""The label band and the ffmpeg command that burns it in."""

import os
import tempfile
import unittest
from unittest import mock

from replay_viewer import label


class LabelTest(unittest.TestCase):
    def test_band_is_as_wide_as_its_longest_line_and_one_text_line_high_per_line(self):
        img = label.band_image(["Real car, GoPro", "w0174.62"])
        short = label.band_image(["w0174.62"])
        self.assertLess(short.width, img.width)
        self.assertLess(img.width, 300)
        self.assertEqual(img.height, 2 * round(label.FONT_PX * 1.3) + 2 * label.PAD_PX)
        alpha = img.getchannel("A")
        self.assertEqual(alpha.getpixel((img.width - 1, 0)), label.BAND_ALPHA)
        # The text is white and opaque somewhere in the first line.
        self.assertEqual(alpha.crop((0, 0, 400, label.PAD_PX + label.FONT_PX)).getextrema()[1], 255)

    def test_command_overlays_the_band_at_the_bottom_and_sets_title_and_comment(self):
        cmd = label.ffmpeg_command("in.mp4", "band.png", "out.mp4", ["Real car", "day 93", "w0174.62"])
        self.assertEqual(cmd[cmd.index("-filter_complex") + 1],
                         "[0:v][1:v]overlay=(main_w-overlay_w)/2:main_h-overlay_h[v]")
        self.assertIn("0:a?", cmd)
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "copy")
        meta = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-metadata"]
        self.assertEqual(meta, ["title=Real car", "comment=day 93. w0174.62"])
        self.assertEqual(cmd[-1], "out.mp4")

    def test_label_will_not_write_over_its_input(self):
        with self.assertRaises(ValueError):
            label.label("a.mp4", "a.mp4", ["x"])
        # A hard link resolves to another path, but ffmpeg would still truncate the input through it.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            video, link = os.path.join(d, "a.mp4"), os.path.join(d, "b.mp4")
            with open(video, "wb") as f:
                f.write(b"video")
            os.link(video, link)
            with self.assertRaises(ValueError):
                label.label(video, link, ["x"])

    def test_an_output_name_that_starts_with_a_hyphen_is_not_an_option(self):
        # Path("./-labeled.mp4") drops the "./". As the last argument, "-labeled.mp4" would be an ffmpeg option.
        with mock.patch.object(label.subprocess, "run") as run:
            label.label("in.mp4", "./-labeled.mp4", ["x"])
        out = run.call_args[0][0][-1]
        self.assertTrue(os.path.isabs(out), out)
        self.assertEqual(os.path.basename(out), "-labeled.mp4")


if __name__ == "__main__":
    unittest.main()
