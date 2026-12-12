"""Encoding presets: the size budget and the ffmpeg arguments."""

import unittest

from overlay_video import encode


class EncodeTest(unittest.TestCase):
    def test_small_fits_the_budget(self):
        kbps = encode.small_video_kbps(90, max_mb=30, audio_kbps=96, margin=0.85)
        self.assertEqual(kbps, 2170)
        self.assertLess((kbps + 96) * 90 / 8000, 30 * 0.86)
        self.assertGreater(encode.small_video_kbps(30), encode.small_video_kbps(120))

    def test_small_refuses_impossible_budgets(self):
        with self.assertRaises(ValueError):
            encode.small_video_kbps(0)
        with self.assertRaises(ValueError):
            encode.small_video_kbps(3600, max_mb=30)

    def test_two_pass_arguments(self):
        p1, p2 = encode.small_cmds("master.mp4", "out/small.mp4", 90)
        self.assertEqual(p1[p1.index("-pass") + 1], "1")
        self.assertEqual(p2[p2.index("-pass") + 1], "2")
        self.assertEqual(p1[p1.index("-b:v") + 1], "2170k")
        self.assertEqual(p1[p1.index("-passlogfile") + 1], p2[p2.index("-passlogfile") + 1])
        self.assertIn("-an", p1)
        self.assertEqual(p2[-1], "out/small.mp4")

    def test_master_reads_frames_and_takes_audio_from_the_clip(self):
        cmd = encode.master_cmd("full.mp4", (1920, 1080), "30000/1001", "clip.mp4", 140, 90)
        self.assertEqual(cmd[cmd.index("-s") + 1], "1920x1080")
        self.assertEqual(cmd[cmd.index("-crf") + 1], "17")
        self.assertIn("1:a?", cmd)
        self.assertEqual(cmd[cmd.index("-ss") + 1], "140.000")


if __name__ == "__main__":
    unittest.main()
