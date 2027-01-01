"""Graphics cards. The files and numbers of hil, telem-server, red-mesa and jet-sone on Jan 1, 2027."""

import contextlib
import ctypes
import io
import sys
import unittest
from unittest import mock

from lhre_machines.sample import graphics
from lhre_machines.sample.for_tests import FakeMachine

MIB = 2**20
NAMES = """# List of PCI ID's
1002  Advanced Micro Devices, Inc. [AMD/ATI]
\t1638  Cezanne [Radeon Vega Series / Radeon Vega Mobile Series]
\t\t1043 1722  a laptop
\t13f1  another maker, the same number
10de  NVIDIA Corporation
\t0fbb  GM204 High Definition Audio Controller
\t13f1  GM204GL [Quadro M4000]
\t\t10de 1153  Quadro M4000
\t2520  GA106M [GeForce RTX 3060 Mobile / Max-Q]
8086  Intel Corporation
\t3e92  CoffeeLake-S GT2
"""


class Library:
    """The functions of NVIDIA's library that we call, with one card. The numbers are those of nvidia-smi."""

    def __init__(self, start=0, name=b"Quadro M4000", bus=3, util=61, temperature=0, old=False):
        self._start, self._name, self._bus, self.util, self._temperature = start, name, bus, util, temperature
        self.asked = 0
        if not old:
            self.nvmlDeviceGetMemoryInfo_v2 = self._memory

    def nvmlInit_v2(self):
        return self._start

    def nvmlDeviceGetCount_v2(self, count):
        count._obj.value = 1

    def nvmlDeviceGetHandleByIndex_v2(self, index, card):
        card._obj.value = 77

    def nvmlDeviceGetPciInfo_v3(self, card, place):
        # char old[16]; unsigned domain, bus, device, kind, maker; char address[32]
        ctypes.memmove(place, b"0000:03:00.0\0\0\0\0" + b"".join(
            number.to_bytes(4, "little") for number in (0, self._bus, 0, 0, 0)), 36)

    def nvmlDeviceGetName(self, card, name, size):
        name.value = self._name

    def nvmlDeviceGetUtilizationRates(self, card, rates):
        self.asked += 1
        rates[0], rates[1] = self.util, 7  # of the cores, of the memory bus
        return 0

    def nvmlDeviceGetMemoryInfo(self, card, memory):
        memory[0], memory[1], memory[2] = 8192 * MIB, 8104 * MIB, 88 * MIB  # total, free, used and reserved
        return 0

    def _memory(self, card, memory):
        # unsigned version; unsigned long long total, reserved, free, used. The version has the size in it.
        if memory._obj.version != 40 + (2 << 24):
            return 25
        numbers = (ctypes.c_ulonglong * 5).from_buffer(memory._obj)
        numbers[1:] = [8192 * MIB, 80 * MIB, 8104 * MIB, 8 * MIB]
        return 0

    def nvmlDeviceGetTemperature(self, card, sensor, value):
        value._obj.value = 41
        return self._temperature


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux files")
class Graphics(unittest.TestCase):
    def setUp(self):
        self.machine = FakeMachine(self)
        self.machine.put("usr/share/misc/pci.ids", NAMES)
        self.now = 1000

    def pci(self, place, vendor, device, driver=None, kind="0x030000", **files):
        folder = f"sys/bus/pci/devices/0000:{place}"
        for name, text in {"vendor": f"0x{vendor}", "device": f"0x{device}", "class": kind, **files}.items():
            self.machine.put(f"{folder}/{name.replace('__', '/')}", f"{text}\n")
        if driver:
            (self.machine.root / folder / "driver").symlink_to(f"../../drivers/{driver}")

    def cards(self, library=None):
        root = str(self.machine.root)
        with mock.patch.object(ctypes, "CDLL", return_value=library) if library else contextlib.nullcontext():
            return graphics.Graphics(f"{root}/proc", f"{root}/sys", root, lambda: self.now)

    def test_used_memory_is_what_nvidia_smi_says(self):
        self.pci("03:00.0", "10de", "13f1", "nvidia", power__runtime_suspended_time="0")
        self.assertEqual(self.cards(Library()).read(), ([
            {"name": "Quadro M4000", "util": 61, "mem_used": 8 * MIB, "mem_total": 8192 * MIB, "temp": 41}], {}))

    def test_an_old_driver_has_only_the_old_question(self):
        self.pci("03:00.0", "10de", "13f1", "nvidia")
        card = self.cards(Library(old=True)).read()[0][0]
        self.assertEqual((card["mem_used"], card["mem_total"]), (88 * MIB, 8192 * MIB))

    def test_a_card_with_a_driver_that_says_little(self):
        self.pci("03:00.0", "10de", "13f1", "nouveau", hwmon__hwmon4__temp1_input="42000", power__runtime_status="active")
        why = "the driver nouveau does not say it"
        self.assertEqual(self.cards().read(), (
            [{"name": "Quadro M4000", "util": None, "mem_used": None, "mem_total": None, "temp": 42.0}],
            {"gpu.util": why, "gpu.mem_used": why}))

    def test_a_card_without_a_driver(self):
        self.pci("03:00.0", "10de", "13f1")
        found, missing = self.cards().read()
        self.assertEqual(found[0]["name"], "Quadro M4000")
        self.assertEqual(missing, dict.fromkeys(("gpu.util", "gpu.mem_used", "gpu.temp"), "no driver"))

    def test_a_laptop_with_two_cards(self):
        self.pci("04:00.0", "1002", "1638", "amdgpu", gpu_busy_percent="12", mem_info_vram_used="254099456",
                 mem_info_vram_total="536870912", hwmon__hwmon8__temp1_input="45250")
        self.pci("01:00.0", "10de", "2520", "nvidia")
        found, missing = self.cards(Library(name=b"NVIDIA GeForce RTX 3060 Laptop GPU", bus=1)).read()
        self.assertEqual([card["name"] for card in found], ["GeForce RTX 3060 Laptop GPU", "Radeon Vega Series"])
        self.assertEqual(found[1], {"name": "Radeon Vega Series", "util": 12, "mem_used": 254099456,
                                    "mem_total": 536870912, "temp": 45.2})
        self.assertEqual(missing, {})

    def test_what_is_no_graphics_card(self):
        self.pci("03:00.1", "10de", "0fbb", "snd_hda_intel", kind="0x040300")
        self.pci("05:00.0", "1a03", "2000", "ast")  # the console of a server
        self.pci("06:00.0", "1af4", "1050", "virtio-pci")  # a virtual machine
        self.assertEqual(self.cards().read(), ([], {}))

    def test_names(self):
        self.pci("00:02.0", "8086", "3e92", "i915")
        self.pci("01:00.0", "8086", "ffff", "i915")
        self.pci("02:00.0", "10de", "13f1", "nouveau")  # AMD has the same number in the list
        self.assertEqual(self.cards().names(), ["CoffeeLake-S GT2", "Graphics card 8086:ffff", "Quadro M4000"])
        (self.machine.root / "usr/share/misc/pci.ids").unlink()
        self.assertEqual(self.cards().names()[2], "Graphics card 10de:13f1")

    def test_a_card_that_windows_lends_is_not_on_the_bus(self):
        self.assertEqual(self.cards(Library()).read()[0][0]["util"], 61)

    def test_a_library_that_does_not_start(self):
        self.pci("03:00.0", "10de", "13f1", "nvidia")
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            found, missing = self.cards(Library(start=18)).read()
        self.assertIn("error 18", said.getvalue())
        self.assertEqual((found[0]["name"], missing["gpu.util"]), ("Quadro M4000", "the driver nvidia does not say it"))

    def test_a_value_that_the_card_does_not_give(self):
        self.pci("03:00.0", "10de", "13f1", "nvidia")
        found, missing = self.cards(Library(temperature=3)).read()  # 3: not supported
        self.assertEqual((found[0]["temp"], found[0]["util"], missing), (None, 61, {"gpu.temp": "the card does not say it"}))

    def sleeping(self, status, slept="2777806043"):
        self.pci("01:00.0", "10de", "2520", power__runtime_status=status, power__runtime_suspended_time=slept)

    def test_a_card_that_sleeps_is_not_woken(self):
        self.sleeping("active")
        library = Library(bus=1)
        cards = self.cards(library)
        cards.read()
        self.sleeping("suspended")
        found, missing = cards.read()
        self.assertEqual(library.asked, 1)
        self.assertEqual(found[0], {"name": "Quadro M4000", "util": 0, "mem_used": None, "mem_total": 8192 * MIB, "temp": None})
        self.assertEqual(missing, {"gpu.mem_used": "the GPU sleeps", "gpu.temp": "the GPU sleeps"})

    def test_an_idle_card_gets_time_to_fall_asleep(self):
        self.sleeping("active")
        library = Library(bus=1, util=0)
        cards = self.cards(library)
        asked = []
        for self.now in range(1000, 1070, 10):
            cards.read()
            asked.append(library.asked)
        self.assertEqual(asked, [1, 1, 1, 2, 2, 2, 3])
        library.util = 50  # a card that works cannot sleep, so each sample asks
        self.now = 1090
        for _ in range(3):
            self.assertEqual(cards.read()[0][0]["util"], 50)
        self.assertEqual(library.asked, 6)

    def test_a_card_that_somebody_woke_is_asked_at_once(self):
        library = Library(bus=1, util=0)
        self.sleeping("active")
        cards = self.cards(library)
        cards.read()
        self.sleeping("suspended")
        cards.read()
        self.sleeping("active")
        library.util = 50
        self.assertEqual(cards.read()[0][0]["util"], 50)

    def test_a_card_that_never_sleeps_is_asked_each_time(self):
        self.sleeping("active", slept="0")
        library = Library(bus=1, util=0)
        cards = self.cards(library)
        cards.read()
        cards.read()
        self.assertEqual(library.asked, 2)

    def test_the_sensors_of_an_idle_amd_card_rest_too(self):
        # To read a file of amdgpu wakes the card, or starts its time until sleep again.
        files = {"power__runtime_suspended_time": "5", "mem_info_vram_used": "1", "mem_info_vram_total": "9"}
        self.pci("04:00.0", "1002", "1638", "amdgpu", gpu_busy_percent="0", power__runtime_status="active", **files)
        cards = self.cards()
        seen = []
        for self.now in (1000, 1020, 1030):
            self.pci("04:00.0", "1002", "1638", gpu_busy_percent=f"{self.now - 1000}", power__runtime_status="active", **files)
            seen.append(cards.read()[0][0]["util"])
        self.assertEqual(seen, [0, 0, 30])
        self.pci("04:00.0", "1002", "1638", gpu_busy_percent="44", power__runtime_status="suspended", **files)
        self.assertEqual(cards.read()[0][0]["util"], 0)

    def test_a_card_that_does_not_say_its_load_rests_too(self):
        temps, files = [], {"power__runtime_suspended_time": "5"}
        self.pci("03:00.0", "10de", "13f1", **files)
        cards = self.cards()
        for self.now, temp in ((1000, 42000), (1020, 50000), (1030, 51000)):
            self.pci("03:00.0", "10de", "13f1", hwmon__hwmon4__temp1_input=temp, **files)
            temps.append(cards.read()[0][0]["temp"])
        self.assertEqual(temps, [42.0, 42.0, 51.0])

    def test_an_orin_while_its_gpu_sleeps(self):
        self.machine.put("proc/device-tree/model", "NVIDIA Jetson AGX Orin Developer Kit\0")
        self.machine.put("sys/class/devfreq/17000000.gpu/device/load", "0\n")
        self.machine.put("sys/class/thermal/thermal_zone1/type", "gpu-thermal\n")  # and no `temp`
        cards = self.cards(Library())  # an Orin has the library too, without values
        shared = "shares the memory of the machine"
        self.assertEqual(cards.read(), (
            [{"name": "Jetson AGX Orin GPU", "util": 0, "mem_used": None, "mem_total": None, "temp": None}],
            {"gpu.mem_used": shared, "gpu.temp": "the GPU sleeps"}))
        self.machine.put("sys/class/thermal/thermal_zone1/temp", "39343\n")
        self.assertEqual(cards.read()[1], {"gpu.mem_used": shared})


if __name__ == "__main__":
    unittest.main()
