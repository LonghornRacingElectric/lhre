"""Graphics cards, temperatures, power and what a machine is. The Orin files hold what jet-sone gave."""

import contextlib
import io
import sys
import unittest
from unittest import mock

from lhr_machines.sample import about, hardware
from lhr_machines.sample.for_tests import FakeMachine

INTEL = "processor\t: 0\nmodel name\t: Intel(R) Xeon(R) CPU E5-2650 v4 @ 2.20GHz\nphysical id\t: {}\n"


class Library:
    """The functions of NVIDIA's library that we call, with the order of its header file."""

    def __init__(self, start=0, temperature=0):
        self._start, self._temperature = start, temperature

    def nvmlInit_v2(self):
        return self._start

    def nvmlDeviceGetCount_v2(self, count):
        count._obj.value = 1

    def nvmlDeviceGetHandleByIndex_v2(self, index, card):
        card._obj.value = 77

    def nvmlDeviceGetName(self, card, name, size):
        name.value = b"Quadro M4000"

    def nvmlDeviceGetUtilizationRates(self, card, rates):
        rates[0], rates[1] = 61, 7  # of the cores, of the memory bus
        return 0

    def nvmlDeviceGetMemoryInfo(self, card, memory):
        memory[0], memory[1], memory[2] = 8000, 5000, 3000  # total, free, used
        return 0

    def nvmlDeviceGetTemperature(self, card, sensor, value):
        value._obj.value = 41
        return self._temperature


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux files")
class Hardware(unittest.TestCase):
    def setUp(self):
        self.machine = FakeMachine(self)

    def jetson(self):
        """The files of jet-sone at rest, where the GPU is off and has no temperature."""
        put = self.machine.put
        put("proc/device-tree/model", "NVIDIA Jetson AGX Orin Developer Kit\0")
        put("etc/nvpmodel.conf", "< POWER_MODEL ID=0 NAME=MAXN >\nCPU_ONLINE CORE_0 1\n< POWER_MODEL ID=3 NAME=MODE_50W >\n")
        put("var/lib/nvpmodel/status", "pmode:0003")
        for number, (label, millivolt, milliamp) in enumerate([
                ("VDD_GPU_SOC", 20112, 120), ("VDD_CPU_CV", 20112, 20), ("VIN_SYS_5V0", 5048, 780),
                ("VDDQ_VDD2_1V8AO", 5048, 100)], 1):
            put(f"sys/class/hwmon/hwmon6/in{number}_label", f"{label}\n")
            put(f"sys/class/hwmon/hwmon6/in{number}_input", f"{millivolt}\n")
            put(f"sys/class/hwmon/hwmon6/curr{number}_input", f"{milliamp}\n")
        put("sys/class/hwmon/hwmon6/in7_label", "sum of shunt voltages\n")
        put("sys/class/devfreq/17000000.gpu/device/load", "345\n")
        self.clocks(cpu=(729600, 2201600), gpu=(306000000, 1300500000))
        for number, (kind, value) in enumerate([("cpu-thermal", 45281), ("gpu-thermal", None), ("tj-thermal", 99000)]):
            put(f"sys/class/thermal/thermal_zone{number}/type", f"{kind}\n")
            if value:
                put(f"sys/class/thermal/thermal_zone{number}/temp", f"{value}\n")

    def clocks(self, cpu, gpu):
        for limit, cpu_value, gpu_value in zip(("min", "max"), cpu, gpu, strict=True):
            self.machine.put(f"sys/devices/system/cpu/cpu0/cpufreq/scaling_{limit}_freq", f"{cpu_value}\n")
            self.machine.put(f"sys/class/devfreq/17000000.gpu/{limit}_freq", f"{gpu_value}\n")

    def test_an_orin(self):
        self.jetson()
        record = self.machine.sampler().sample({})
        self.assertEqual(record["gpu"], [{"name": "Jetson AGX Orin GPU", "util": 34.5, "mem_used": None,
                                          "mem_total": None, "temp": None}])
        self.assertEqual(record["temps"], {"cpu": 45.3, "gpu": None})
        # 20.112 x 0.12 + 20.112 x 0.02 + 5.048 x 0.78 = 6.753 W. VDDQ is inside the third.
        self.assertEqual(record["power"], {"watts": 6.8, "mode": "MODE_50W", "clocks": "stock"})
        self.machine.put("sys/class/thermal/thermal_zone1/temp", "51093\n")
        record = self.machine.sampler().sample({})
        self.assertEqual((record["gpu"][0]["temp"], record["temps"]["gpu"]), (51.1, 51.1))
        with mock.patch.object(hardware.ctypes, "CDLL", return_value=Library()):  # an Orin has the library too
            self.assertEqual(len(self.machine.sampler().sample({})["gpu"]), 1)

    def test_pinned_clocks(self):
        self.jetson()
        for cpu, gpu, clocks in [((2201600, 2201600), (1300500000, 1300500000), "pinned"),
                                 ((729600, 2201600), (1300500000, 1300500000), "gpu pinned")]:
            self.clocks(cpu, gpu)
            self.assertEqual(self.machine.sampler().sample({})["power"]["clocks"], clocks)

    def test_an_nvidia_card(self):
        for number, value in enumerate((59000, 73000)):
            self.machine.put(f"sys/class/thermal/thermal_zone{number}/type", "x86_pkg_temp\n")
            self.machine.put(f"sys/class/thermal/thermal_zone{number}/temp", f"{value}\n")
        with mock.patch.object(hardware.ctypes, "CDLL", return_value=Library()):
            record = self.machine.sampler().sample({})
        self.assertEqual(record["gpu"], [{"name": "Quadro M4000", "util": 61, "mem_used": 3000, "mem_total": 8000, "temp": 41}])
        self.assertEqual(record["temps"], {"cpu": 73.0, "gpu": 41})
        self.assertIsNone(record["power"])

    def test_a_value_that_the_card_does_not_give_is_null(self):
        with mock.patch.object(hardware.ctypes, "CDLL", return_value=Library(temperature=3)):  # 3: not supported
            record = self.machine.sampler().sample({})
        self.assertEqual((record["gpu"][0]["temp"], record["temps"]["gpu"], record["gpu"][0]["util"]), (None, None, 61))

    def test_a_driver_that_does_not_start_is_told(self):
        said = io.StringIO()
        with mock.patch.object(hardware.ctypes, "CDLL", return_value=Library(start=18)), contextlib.redirect_stderr(said):
            self.assertEqual(self.machine.sampler().sample({})["gpu"], [])
        self.assertIn("error 18", said.getvalue())

    def test_an_amd_processor_has_another_sensor(self):
        self.machine.put("sys/class/hwmon/hwmon2/name", "k10temp\n")
        self.machine.put("sys/class/hwmon/hwmon2/temp1_input", "62125\n")
        self.assertEqual(self.machine.sampler().sample({})["temps"], {"cpu": 62.1, "gpu": None})

    def about(self, config, cpuinfo):
        self.machine.put("etc/os-release", 'PRETTY_NAME="Ubuntu 26.04.1 LTS"\nNAME="Ubuntu"\nVERSION_ID="26.04"\n')
        self.machine.put("proc/cpuinfo", cpuinfo)
        root = str(self.machine.root)
        return about(config, f"{root}/proc", f"{root}/sys", root)

    def test_about_a_pc(self):
        config = {"name": "hil", "role": "Simulation and CI", "takes_jobs": True, "caps": {"allow_exclusive": True}}
        self.machine.put("opt/lhr/current/VERSION", "f7045df2\n")
        with mock.patch.object(hardware.ctypes, "CDLL", return_value=Library()):
            self.assertEqual(self.about(config, INTEL.format(0) + INTEL.format(1)), {
                "role": "Simulation and CI", "os": "Ubuntu 26.04", "cpu": "2x Xeon E5-2650 v4", "threads": 48,
                "memory": 65_536_000, "gpu": "Quadro M4000", "takes_jobs": True, "yields": False,
                "caps": {"allow_exclusive": True}, "version": "f7045df2"})

    def test_about_an_orin(self):
        self.jetson()
        found = self.about({"name": "jet-sone"}, "processor\t: 0\nCPU part\t: 0xd42\n")
        self.assertEqual((found["cpu"], found["gpu"], found["role"], found["takes_jobs"], found["version"]),
                         ("Jetson AGX Orin", "Jetson AGX Orin GPU", None, False, None))

    def test_about_a_strange_machine(self):
        self.machine.put("etc/os-release", "NAME=Linux\n")
        self.machine.put("proc/cpuinfo", "")
        root = str(self.machine.root)
        with self.assertLogs(level="ERROR"):
            found = about({"role": "Test"}, f"{root}/proc", f"{root}/sys", root)
        self.assertEqual((found["role"], found["os"], found["cpu"], found["threads"]), ("Test", None, None, 48))

    def test_a_sensor_that_fails_costs_only_its_value(self):
        self.jetson()
        self.machine.put("sys/class/hwmon/hwmon6/curr2_input", "broken\n")
        self.machine.put("sys/class/devfreq/17000000.gpu/device/load", "\n")
        with self.assertLogs(level="ERROR"):
            sampler = self.machine.sampler()
            record = sampler.sample({})
        self.assertEqual((record["gpu"], record["power"], record["temps"]["cpu"]), ([], None, 45.3))
        self.assertEqual({event["text"].partition(" failed")[0] for event in sampler.events()}, {"GPU", "power"})
        (self.machine.root / "sys/class/hwmon/hwmon6/curr2_input").unlink()
        self.assertEqual(sampler.sample({})["power"], {"watts": None, "mode": "MODE_50W", "clocks": "stock"})

    def test_names_of_processors(self):
        for name, short in [("AMD Ryzen 7 5800HS with Radeon Graphics", "Ryzen 7 5800HS"),
                            ("AMD Ryzen Threadripper PRO 5995WX 64-Cores", "Ryzen Threadripper PRO 5995WX"),
                            ("13th Gen Intel(R) Core(TM) i7-1360P", "13th Gen Core i7-1360P")]:
            self.assertEqual(self.about({}, f"model name\t: {name}\nphysical id\t: 0\n")["cpu"], short)


if __name__ == "__main__":
    unittest.main()
