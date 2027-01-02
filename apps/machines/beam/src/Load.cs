using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using Microsoft.Win32;

namespace Lhre.Beam
{
    public sealed class Program
    {
        public long Id, Created; // Windows uses an id again, so both together name a program
        public string Name;
        public int Session;
        public double Total;     // CPU seconds since its start
        public double Threads;   // busy threads since the last reading
        public double Memory;
        public double Gpu;       // percent of the engine of a graphics card that it uses most
        internal bool Seen;
    }

    public sealed class GraphicsCard
    {
        public string Name;
        public bool Nvidia;
        public double? Total, Used, Util, Temp;
        // Why a value is null: `util`, `mem_used` or `temp`, and words for a person.
        public readonly Dictionary<string, string> Missing = new Dictionary<string, string>();
    }

    public sealed class Disk
    {
        public string Mount;
        public double Total, Used;
    }

    /// <summary>One reading of the load of the computer.</summary>
    public sealed class Load
    {
        public double Seconds; // since the reading before. 0 for the first one, which has no CPU load
        public int Threads;
        public double Busy, MemoryTotal, MemoryUsed;
        public List<Program> Programs = new List<Program>();
        public List<GraphicsCard> Cards = new List<GraphicsCard>();
        public List<Disk> Disks = new List<Disk>();

        // The virtual machine of WSL. Its own programs are not visible from Windows.
        static readonly string[] LinuxNames = { "vmmem", "vmmemWSL", "vmwp.exe", "wsl.exe", "wslhost.exe", "wslrelay.exe", "wslservice.exe" };

        public static bool IsLinux(Program program)
        {
            return LinuxNames.Contains(program.Name, StringComparer.OrdinalIgnoreCase);
        }

        public static bool IsOurs(Program program)
        {
            return program.Id == Me;
        }

        // The work that Windows gives itself, above all while nobody is there: its kernel, Defender, Update,
        // indexing, its services and what draws the screen.
        static readonly HashSet<string> WindowsNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "System", "Registry", "Memory Compression", "Secure System", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
            "lsass.exe", "svchost.exe", "fontdrvhost.exe", "dwm.exe", "audiodg.exe", "spoolsv.exe", "WmiPrvSE.exe", "sppsvc.exe",
            "MsMpEng.exe", "MpDefenderCoreService.exe", "MpCmdRun.exe", "NisSrv.exe", "SecurityHealthService.exe",
            "TiWorker.exe", "TrustedInstaller.exe", "MoUsoCoreWorker.exe", "UsoClient.exe", "CompatTelRunner.exe", "Defrag.exe",
            "mscorsvw.exe", "ngen.exe", "ngentask.exe", "SearchIndexer.exe", "SearchProtocolHost.exe", "SearchFilterHost.exe"
        };

        public static bool IsWindows(Program program)
        {
            return WindowsNames.Contains(program.Name);
        }

        static readonly long Me = System.Diagnostics.Process.GetCurrentProcess().Id;

        public double Linux { get { return Programs.Where(IsLinux).Sum(p => p.Threads); } }
        public double MemoryLinux { get { return Programs.Where(IsLinux).Sum(p => p.Memory); } }
        public IEnumerable<Program> OtherPrograms { get { return Programs.Where(p => !IsLinux(p) && !IsOurs(p)); } }
    }

    /// <summary>Reads the load. One call to Windows gives all processes of all processor groups, and a
    /// process of another account too. The usual calls of .NET count only the first 64 threads.</summary>
    public sealed class Meter
    {
        const int Ticks = 10000000; // Windows counts CPU time in units of 100 ns
        const uint Double = 0x200, NoLimit = 0x8000;

        readonly Dictionary<long, Program> programs = new Dictionary<long, Program>();
        readonly System.Diagnostics.Stopwatch since = new System.Diagnostics.Stopwatch();
        readonly int threads = (int)Win32.GetActiveProcessorCount(0xFFFF);
        IntPtr buffer = IntPtr.Zero, items = IntPtr.Zero;
        int size, itemsSize;
        double idle;
        IntPtr query, engines, memory;
        List<Disk> disks;
        int reads;
        // By its full path, so that no other file of this name can come first.
        readonly Nvidia nvidia = new Nvidia(() => new NvidiaDriver(Path.Combine(Environment.SystemDirectory, "nvml.dll")));

        /// <summary>The load since the last call. The first call gives no CPU load.</summary>
        public Load Read()
        {
            double seconds = since.Elapsed.TotalSeconds;
            var load = new Load { Threads = threads, Seconds = seconds };
            bool first = !since.IsRunning;
            since.Restart();
            ReadPrograms(load, first, seconds);
            ReadMemory(load);
            load.Cards = nvidia.Read(ReadCards());
            if (reads++ % 30 == 0) disks = ReadDisks();
            load.Disks = disks;
            return load;
        }

        void ReadPrograms(Load load, bool first, double seconds)
        {
            int needed;
            while (Win32.NtQuerySystemInformation(5, buffer, size, out needed) != 0)
            {
                if (needed <= size) throw new InvalidOperationException("Windows does not list its processes");
                Marshal.FreeHGlobal(buffer);
                size = needed + (1 << 18); // more processes can start before the next call
                buffer = Marshal.AllocHGlobal(size);
            }
            foreach (Program old in programs.Values) old.Seen = false;
            // The fields of SYSTEM_PROCESS_INFORMATION on 64 bits.
            for (IntPtr at = buffer; ; at += Marshal.ReadInt32(at, 0))
            {
                long id = Marshal.ReadInt64(at, 80), created = Marshal.ReadInt64(at, 32);
                double total = (Marshal.ReadInt64(at, 40) + Marshal.ReadInt64(at, 48)) / (double)Ticks;
                if (id == 0)
                {
                    // Process 0 is the time in which no thread ran.
                    if (!first) load.Busy = Math.Max(0, Math.Min(threads, threads - (total - idle) / seconds));
                    idle = total;
                }
                else
                {
                    Program program;
                    if (!programs.TryGetValue(id, out program) || program.Created != created)
                        programs[id] = program = new Program
                        {
                            Id = id, Created = created, Session = Marshal.ReadInt32(at, 100),
                            Name = Marshal.PtrToStringUni(Marshal.ReadIntPtr(at, 64), (ushort)Marshal.ReadInt16(at, 56) / 2)
                        };
                    program.Threads = first ? 0 : Math.Max(0, (total - program.Total) / seconds);
                    program.Total = total;
                    program.Memory = Marshal.ReadInt64(at, 8);
                    program.Gpu = 0;
                    program.Seen = true;
                    load.Programs.Add(program);
                }
                if (Marshal.ReadInt32(at, 0) == 0) break;
            }
            foreach (long gone in programs.Where(p => !p.Value.Seen).Select(p => p.Key).ToList()) programs.Remove(gone);
        }

        static void ReadMemory(Load load)
        {
            var now = new Win32.Memory { Size = Marshal.SizeOf(typeof(Win32.Memory)) };
            if (!Win32.GlobalMemoryStatusEx(ref now)) throw new InvalidOperationException("Windows does not give its memory");
            load.MemoryTotal = now.Total;
            load.MemoryUsed = now.Total - now.Free;
        }

        static readonly Regex Engine = new Regex(@"^pid_(\d+)_luid_0x[0-9A-F]+_0x([0-9A-F]+)_(phys_\d+_eng_\d+)", RegexOptions.IgnoreCase);
        static readonly Regex Adapter = new Regex(@"^luid_0x[0-9A-F]+_0x([0-9A-F]+)_phys_\d+", RegexOptions.IgnoreCase);

        /// <summary>The cards and their load, as Windows knows them. It also gives each program its part.</summary>
        List<GraphicsCard> ReadCards()
        {
            if (query == IntPtr.Zero)
            {
                if (Win32.PdhOpenQueryW(null, IntPtr.Zero, out query) != 0) throw new InvalidOperationException("Windows gives no counters");
                Win32.PdhAddEnglishCounterW(query, @"\GPU Engine(*)\Utilization Percentage", IntPtr.Zero, out engines);
                Win32.PdhAddEnglishCounterW(query, @"\GPU Adapter Memory(*)\Dedicated Usage", IntPtr.Zero, out memory);
            }
            // On a computer without a graphics card, the two counters do not exist. Then the list stays empty.
            if (Win32.PdhCollectQueryData(query) != 0) return new List<GraphicsCard>();

            var cards = new Dictionary<string, GraphicsCard>();
            Counter(memory, 0, (name, value) =>
            {
                Match found = Adapter.Match(name);
                GraphicsCard card = found.Success ? Hardware.Card(Convert.ToInt64(found.Groups[1].Value, 16)) : null;
                if (card == null) return;
                card.Used = value;
                cards[found.Groups[1].Value] = card;
            });
            var all = new Dictionary<string, double>();
            bool known = Counter(engines, 0.01, (name, value) =>
            {
                Match found = Engine.Match(name);
                if (!found.Success) return;
                string engine = found.Groups[2].Value + " " + found.Groups[3].Value;
                all[engine] = (all.ContainsKey(engine) ? all[engine] : 0) + value;
                // Id 0 is the work of the Linux environment. It is in no list of programs.
                Program program;
                if (programs.TryGetValue(long.Parse(found.Groups[1].Value), out program)) program.Gpu = Math.Max(program.Gpu, value);
            });
            // The busiest engine is what the Task Manager shows for a card.
            foreach (KeyValuePair<string, GraphicsCard> card in cards)
            {
                if (known) card.Value.Util = Math.Min(100, all.Where(e => e.Key.StartsWith(card.Key + " ")).Select(e => e.Value).DefaultIfEmpty(0).Max());
                else card.Value.Missing["util"] = "the counters of Windows have no value";
                card.Value.Missing["temp"] = "Windows does not give it";
            }
            return cards.Values.ToList();
        }

        /// <summary>Calls `each` with the name and the value of each instance from `least` up. False: Windows
        /// has no values, for example at the first reading.</summary>
        bool Counter(IntPtr counter, double least, Action<string, double> each)
        {
            int bytes = itemsSize, count = 0;
            int result = counter == IntPtr.Zero ? 1 : Win32.PdhGetFormattedCounterArrayW(counter, Double | NoLimit, ref bytes, ref count, items);
            if (counter != IntPtr.Zero && bytes > itemsSize)
            {
                Marshal.FreeHGlobal(items);
                itemsSize = bytes + (1 << 16);
                items = Marshal.AllocHGlobal(itemsSize);
                bytes = itemsSize;
                result = Win32.PdhGetFormattedCounterArrayW(counter, Double | NoLimit, ref bytes, ref count, items);
            }
            if (result != 0) return false;
            for (int i = 0; i < count; i++)
            {
                double value = BitConverter.Int64BitsToDouble(Marshal.ReadInt64(items, i * 24 + 16));
                if (Marshal.ReadInt32(items, i * 24 + 8) <= 1 && value >= least && value < 1e18)
                    each(Marshal.PtrToStringUni(Marshal.ReadIntPtr(items, i * 24)), value);
            }
            return true;
        }

        static List<Disk> ReadDisks()
        {
            return DriveInfo.GetDrives().Where(d => d.DriveType == DriveType.Fixed && d.IsReady).Select(d =>
                new Disk { Mount = d.Name.TrimEnd('\\'), Total = d.TotalSize, Used = d.TotalSize - d.TotalFreeSpace }).ToList();
        }
    }

    /// <summary>What does not change while the computer is on.</summary>
    public static class Hardware
    {
        const string Kernel = @"HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters";

        /// <summary>Windows counts its starts.</summary>
        public static string BootId()
        {
            return "start-" + (Registry.GetValue(Kernel, "BootId", null) ?? "unknown");
        }

        /// <summary>When Windows started. A computer that sleeps, or shuts down with the fast start, goes on with the old start.</summary>
        public static double BootedAt(double now)
        {
            return Math.Floor(now - GetTickCount64() / 1000.0);
        }

        [DllImport("kernel32.dll")] static extern ulong GetTickCount64();

        public static string Cpu()
        {
            var name = Registry.GetValue(@"HKEY_LOCAL_MACHINE\HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString", "") as string;
            return Regex.Replace(name ?? "", @"\((R|TM)\)|\bCPU\b|@.*|\d+-Cores?\b|\bProcessor\b|\s+(?=\s|$)", "", RegexOptions.IgnoreCase).Trim();
        }

        public static string Windows()
        {
            // The name of the product says 10 on Windows 11 too.
            string build = Registry.GetValue(@"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion", "CurrentBuildNumber", "0") as string;
            return int.Parse(build) >= 22000 ? "Windows 11" : "Windows 10";
        }

        /// <summary>The card with this number, or null. Windows gives each card a new number at each start.</summary>
        public static GraphicsCard Card(long luid)
        {
            using (RegistryKey cards = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\DirectX"))
            {
                if (cards == null) return null;
                foreach (string name in cards.GetSubKeyNames())
                    using (RegistryKey card = cards.OpenSubKey(name))
                    {
                        object number = card.GetValue("AdapterLuid"), total = card.GetValue("DedicatedVideoMemory"), vendor = card.GetValue("VendorId");
                        // The card that Windows draws by software has no memory.
                        if (number is long && total is long && (long)number == luid && (long)total > 0)
                            return new GraphicsCard { Name = card.GetValue("Description") as string, Nvidia = vendor is int && (int)vendor == 0x10DE, Total = (long)total };
                    }
            }
            return null;
        }
    }
}
