"""Encoding presets: the size budget and the ffmpeg arguments."""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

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



class MakeSmallTest(unittest.TestCase):
    """make_small with a stand-in for ffmpeg: pass 1 writes the pass logs, pass 2 writes the output."""

    def fake_ffmpeg(self, out_mb=20.0, fail_pass=None):
        calls = []

        def run(cmd, check):
            calls.append(cmd)
            n = cmd[cmd.index("-pass") + 1]
            log = cmd[cmd.index("-passlogfile") + 1]
            if n == "1":
                for suffix in ("-0.log", "-0.log.mbtree"):
                    with open(log + suffix, "w") as f:      # fails if the folder is missing, as ffmpeg does
                        f.write("stats")
            if n == fail_pass:
                raise subprocess.CalledProcessError(1, cmd)
            if n == "2":
                with open(cmd[-1], "wb") as f:
                    f.truncate(int(out_mb * 1e6))
            return subprocess.CompletedProcess(cmd, 0)

        return calls, mock.patch.object(encode.subprocess, "run", run)

    def test_runs_both_passes_into_a_new_folder_and_removes_the_pass_logs(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            out = os.path.join(d, "share", "small.mp4")
            calls, patch = self.fake_ffmpeg(out_mb=20.0)
            with patch:
                self.assertAlmostEqual(encode.make_small("master.mp4", out, 90), 20.0)
            self.assertEqual([c[c.index("-pass") + 1] for c in calls], ["1", "2"])
            self.assertEqual(sorted(os.listdir(os.path.join(d, "share"))), ["small.mp4"])

    def test_a_failed_pass_raises_and_leaves_no_pass_logs(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            out = os.path.join(d, "small.mp4")
            calls, patch = self.fake_ffmpeg(fail_pass="2")
            with patch, self.assertRaises(subprocess.CalledProcessError):
                encode.make_small("master.mp4", out, 90)
            self.assertEqual(os.listdir(d), [])

    def test_an_output_over_the_limit_is_an_error(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            out = os.path.join(d, "small.mp4")
            _, patch = self.fake_ffmpeg(out_mb=31.0)
            with patch, self.assertRaises(RuntimeError) as e:
                encode.make_small("master.mp4", out, 90, max_mb=30.0)
            self.assertIn("31.0 MB", str(e.exception))


if __name__ == "__main__":
    unittest.main()
