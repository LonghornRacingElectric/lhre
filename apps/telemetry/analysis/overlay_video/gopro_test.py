"""GPMF parsing on a tiny synthetic payload built in the test."""

import contextlib
import csv
import io
import os
import struct
import tempfile
import unittest
from unittest import mock

import numpy as np

from overlay_video import gopro


def entry(key, typ, size, repeat, payload):
    head = key.encode() + typ.encode("latin-1") + bytes([size]) + struct.pack(">H", repeat)
    return head + payload + b"\0" * (-len(payload) % 4)


def nest(key, *children):
    body = b"".join(children)
    return entry(key, "\0", 4, len(body) // 4, body)


def gps_stream(lat, lon, fix=3, gpsu=b"261208172825.800"):
    scal = struct.pack(">5i", 10_000_000, 10_000_000, 1000, 1000, 100)
    rows = b"".join(struct.pack(">5i", int(la * 1e7), int(lo * 1e7), 150_000, 11_000, 1_100)
                    for la, lo in zip(lat, lon, strict=True))
    return nest("STRM",
                entry("STNM", "c", 1, 5, b"GPS 5"),
                entry("GPSF", "L", 4, 1, struct.pack(">I", fix)),
                entry("GPSU", "U", 16, 1, gpsu),
                entry("GPSP", "S", 2, 1, struct.pack(">H", 150)),
                entry("SCAL", "l", 4, 5, scal),
                entry("GPS5", "l", 20, len(lat), rows))


def imu_stream(key, rows, scal):
    data = b"".join(struct.pack(">3h", *r) for r in rows)
    return nest("STRM", entry("SCAL", "s", 2, 1, struct.pack(">h", scal)), entry(key, "s", 6, len(rows), data))


class GpmfTest(unittest.TestCase):
    def payloads(self):
        p1 = nest("DEVC", gps_stream([30.1, 30.2], [-97.6, -97.7]),
                  imu_stream("GYRO", [(939, 0, -939), (0, 0, 0), (1, 2, 3), (4, 5, 6)], 939))
        p2 = nest("DEVC", gps_stream([30.3, 30.4], [-97.8, -97.9], gpsu=b"261208172826.801"),
                  imu_stream("GYRO", [(0, 939, 0)] * 4, 939))
        return p1 + p2, [(0.0, 1.0, len(p1)), (1.0, 1.0, len(p2))]

    def test_padding_and_strings(self):
        buf = entry("STNM", "c", 1, 5, b"GPS 5") + entry("TSMP", "L", 4, 1, struct.pack(">I", 7))
        keys = [k[0] for k in gopro.klv(buf)]
        self.assertEqual(keys, ["STNM", "TSMP"])
        self.assertEqual(gopro.parse_payload(buf)["STNM"], ["GPS 5"])

    def test_scaled_streams_and_times(self):
        buf, packets = self.payloads()
        d = gopro.parse(buf, packets)
        np.testing.assert_allclose(d["GPS5"][:, 0], [30.1, 30.2, 30.3, 30.4], atol=1e-7)
        np.testing.assert_allclose(d["GPS5"][:, 3], [11.0] * 4)          # 2D speed, m/s
        np.testing.assert_allclose(d["GPS5_t"], [0.25, 0.75, 1.25, 1.75])
        np.testing.assert_allclose(d["GYRO"][0], [1.0, 0.0, -1.0])
        np.testing.assert_allclose(d["GYRO_t"][:4], [0.125, 0.375, 0.625, 0.875])
        self.assertEqual(len(d["GYRO"]), 8)

    def test_gps_fix_and_dop_are_not_scaled(self):
        buf, packets = self.payloads()
        d = gopro.parse(buf, packets)
        np.testing.assert_array_equal(d["GPSF"].ravel(), [3, 3])
        np.testing.assert_array_equal(d["GPSP"].ravel(), [150, 150])

    def test_gpsu(self):
        self.assertAlmostEqual(gopro.gpsu_to_unix("261208172825.800"), 1796750905.8, places=3)
        buf, packets = self.payloads()
        d = gopro.parse(buf, packets)
        np.testing.assert_allclose(d["GPSU_t"], [0.0, 1.0])
        np.testing.assert_allclose(d["GPSU_utc"] - d["GPSU_t"], [1796750905.8, 1796750905.801], atol=1e-3)
        with self.assertRaises(ValueError):
            gopro.gpsu_to_unix("nonsense")

    def test_orientation_quaternions_are_kept_and_scaled(self):
        rows = [(32767, 0, 0, 0), (23170, 0, 23170, 0)]
        data = b"".join(struct.pack(">4h", *r) for r in rows)
        p = nest("DEVC", nest("STRM", entry("SCAL", "s", 2, 1, struct.pack(">h", 32767)),
                              entry("IORI", "s", 8, 2, data)))
        d = gopro.parse(p, [(10.0, 1.0, len(p))])
        np.testing.assert_allclose(d["IORI"], [[1, 0, 0, 0], [0.7071, 0, 0.7071, 0]], atol=1e-4)
        np.testing.assert_allclose(d["IORI_t"], [10.25, 10.75])
        self.assertNotIn("CORI", d)                    # a payload without CORI gives no CORI key
        cori = struct.pack(">4h", 23170, 23170, 0, 0) + struct.pack(">4h", 32767, 0, 0, 0)
        p2 = nest("DEVC", nest("STRM", entry("SCAL", "s", 2, 1, struct.pack(">h", 32767)),
                               entry("CORI", "s", 8, 2, cori)),
                  nest("STRM", entry("SCAL", "s", 2, 1, struct.pack(">h", 32767)), entry("IORI", "s", 8, 2, data)))
        d = gopro.parse(p2, [(20.0, 1.0, len(p2))])
        np.testing.assert_allclose(d["CORI"], [[0.7071, 0.7071, 0, 0], [1, 0, 0, 0]], atol=1e-4)
        np.testing.assert_allclose(d["CORI_t"], [20.25, 20.75])
        np.testing.assert_allclose(d["IORI"][1], [0.7071, 0, 0.7071, 0], atol=1e-4)

    def test_placeholder_gpsu_before_lock_is_skipped(self):
        p = nest("DEVC", gps_stream([30.1], [-97.6], fix=0, gpsu=b"151018000001.499"))
        d = gopro.parse(p, [(0.0, 1.0, len(p))])
        self.assertEqual(len(d["GPSU_utc"]), 0)


class LockTest(unittest.TestCase):
    def test_samples_before_lock_are_dropped(self):
        gp = {"GPS5_t": np.arange(0, 4, 0.1), "GPS5": np.tile([30.139, -97.634, 150, 10, 10], (40, 1)),
              "GPSF_t": np.arange(0.5, 4, 1.0), "GPSF": np.array([[0], [2], [3], [3]])}
        gp["GPS5"][35] = [0, 0, 0, 0, 0]                    # some models log 0, 0 without a fix
        want = gp["GPS5_t"] > 1.0 + 1e-9
        want[35] = False
        np.testing.assert_array_equal(gopro.gps5_locked(gp), want)

    def test_without_gpsf_only_zero_positions_are_dropped(self):
        gp = {"GPS5_t": np.arange(3.0), "GPS5": np.array([[0.0, 0, 0, 0, 0], [30.1, -97.6, 0, 0, 0], [30.1, -97.6, 0, 0, 0]])}
        np.testing.assert_array_equal(gopro.gps5_locked(gp), [False, True, True])



class ExtractTest(unittest.TestCase):
    """extract with a stand-in for ffprobe and ffmpeg. No video file, no ffmpeg."""

    def fake_tools(self, streams="0,avc1\n1,mp4a\n2,tmcd\n3,gpmd\n", cut=0):
        buf, packets = GpmfTest().payloads()
        calls = []

        def run(cmd):
            calls.append(cmd)
            if cmd[0] == "ffprobe" and "stream=index,codec_tag_string" in cmd:
                return streams
            if cmd[0] == "ffprobe":
                return "".join(f"{t:.6f},{dur:.6f},{n}\n" for t, dur, n in packets)
            with open(cmd[-1], "wb") as f:                   # ffmpeg copies the data stream
                f.write(buf[:len(buf) - cut])
            return ""

        return calls, mock.patch.object(gopro, "_run", run)

    def test_extracts_the_gpmf_stream(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            out = os.path.join(d, "work")
            calls, patch = self.fake_tools()
            with patch, contextlib.redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(gopro.main(["clip.MP4", "--out", out]), 0)
            self.assertEqual(calls[2][calls[2].index("-map") + 1], "0:3")    # the gpmd stream, not stream 0
            self.assertIn("GPS5: 4 samples", printed.getvalue())
            with np.load(os.path.join(out, "gopro.npz")) as saved:
                np.testing.assert_allclose(saved["GPS5"][:, 0], [30.1, 30.2, 30.3, 30.4], atol=1e-7)
            with open(os.path.join(out, "gpmf_packets.csv"), newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], ["clip_t", "duration", "size"])
            self.assertEqual(len(rows), 3)

    def test_a_clip_without_gpmf_is_refused(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            _, patch = self.fake_tools(streams="0,avc1\n1,mp4a\n")
            with patch, self.assertRaises(SystemExit) as e:
                gopro.extract("clip.MP4", d)
            self.assertIn("no GPMF", str(e.exception))

    def test_a_short_copy_is_refused(self):
        # The copied bytes must add up to the packet sizes, or every time after the gap is wrong.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            _, patch = self.fake_tools(cut=4)
            with patch, self.assertRaises(SystemExit) as e:
                gopro.extract("clip.MP4", d)
            self.assertIn("the packets add to", str(e.exception))
            self.assertFalse(os.path.exists(os.path.join(d, "gopro.npz")))


if __name__ == "__main__":
    unittest.main()
