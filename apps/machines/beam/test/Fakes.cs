using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace Lhre.Beam.Test
{
    static class Fakes
    {
        static long next = 100000000; // above each real process

        public static readonly TimeZoneInfo Austin = TimeZoneInfo.FindSystemTimeZoneById("Central Standard Time");

        /// <summary>A time in Austin as seconds since 1970.</summary>
        public static double At(int month, int day, int hour, int minute, int year = 2026)
        {
            return Words.Seconds(TimeZoneInfo.ConvertTimeToUtc(new DateTime(year, month, day, hour, minute, 0), Austin));
        }

        /// <summary>A program of the person at the screen (session 1), or of a service or ssh (session 0).</summary>
        public static Program Program(string name, double threads, int session = 1, double memory = 1e8, double gpu = 0)
        {
            return new Program
            {
                Id = next++, Name = name, Threads = threads, Session = session, Memory = memory, Gpu = gpu, Total = 1000 * threads,
                Created = new DateTime(2026, 12, 31, 12, 0, 0, DateTimeKind.Utc).ToFileTimeUtc()
            };
        }

        public static Load Load(params Program[] programs)
        {
            return new Load
            {
                Seconds = 10, Threads = 128, Busy = programs.Sum(p => p.Threads) + 0.5, MemoryTotal = 256.0 * (1 << 30), MemoryUsed = 71.0 * (1 << 30),
                Programs = programs.ToList(), Cards = { new GraphicsCard { Name = "RTX A4000", Total = 16e9, Used = 2e9, Util = 12, Temp = 38 } },
                Disks = { new Disk { Mount = "C:", Total = 2e12, Used = 1e12 } }
            };
        }

        public static Job Job(string id, string title, string person, string kind = "unknown", double? high = null)
        {
            return new Job { Id = id, Title = title, Person = person, EndKind = kind, EndHigh = high };
        }

        /// <summary>An empty folder for one test.</summary>
        public static string Folder()
        {
            string folder = Path.Combine(Path.GetTempPath(), "lhre-beam-test-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            AppDomain.CurrentDomain.ProcessExit += delegate { Directory.Delete(folder, true); };
            return folder;
        }
    }

    /// <summary>A computer with a clock and a mouse that the test moves.</summary>
    sealed class FakeComputer : IComputer
    {
        public double Now { get; set; }
        public double LastInput { get; set; }
        public long Mouse { get; set; }
        public bool KeysAreDown { get; set; }
        public List<Monitor> Monitors { get; set; }
        public TimeZoneInfo Zone { get { return Fakes.Austin; } }
        public Func<Load> Reading = () => Fakes.Load();

        public FakeComputer(double now)
        {
            Now = LastInput = now;
            Monitors = new List<Monitor> { new Monitor { Right = 1920, Bottom = 1080, WorkRight = 1920, WorkBottom = 1040, Scale = 1 } };
        }

        public Load ReadLoad()
        {
            return Reading();
        }

        public void MoveMouse()
        {
            Mouse++;
            LastInput = Now;
        }

        public void PressKey()
        {
            LastInput = Now;
        }
    }

    /// <summary>The Linux side, as a list of jobs that the test changes.</summary>
    sealed class FakeLine : ILine
    {
        public readonly List<string> Heard = new List<string>();
        public readonly Queue<string> Answers = new Queue<string>();
        public List<Job> Jobs = new List<Job>();
        public double Threads = 96.2;
        public bool Silent, Closed, Killed;
        public bool Ended { get; set; }

        public string LastState { get { return Json.Text(Json.Read(Heard.Last()), "state"); } }

        public void Write(string line)
        {
            Heard.Add(line);
            if (!Silent) Answers.Enqueue(Answer(Jobs, Threads));
        }

        public static string Answer(List<Job> jobs, double threads = 96.2)
        {
            return Json.Write(new Dictionary<string, object>
            {
                { "jobs", jobs.Select(j => new Dictionary<string, object>
                    {
                        { "id", j.Id }, { "title", j.Title }, { "person", j.Person }, { "state", "running" },
                        { "end", new Dictionary<string, object> { { "kind", j.EndKind }, { "low", null }, { "high", j.EndHigh }, { "basis", null } } }
                    }).ToArray() },
                { "waiting", 0 }, { "threads", threads }, { "memory", 7.1e10 }
            });
        }

        public string Read()
        {
            return Answers.Count > 0 ? Answers.Dequeue() : null;
        }

        public void Close() { Closed = true; }
        public void Kill() { Killed = true; }
    }

    /// <summary>`beam-test.exe link`: a program that talks as `beam_link` does, for the test of the real pipes.
    /// It has one job in `free` and `hold`, and none else.</summary>
    static class FakeLink
    {
        public static int Run(TextReader lines, TextWriter answers)
        {
            for (string line; (line = lines.ReadLine()) != null;)
            {
                // With a UTF-8 console, .NET starts the pipe with a byte order mark. beam_link.py drops it too.
                string state = Json.Text(Json.Read(line.Substring(line.IndexOf('{'))), "state");
                if (state == "asking") return 3; // the test wants to see it end
                var jobs = new List<Job>();
                if (state == "free" || state == "hold") jobs.Add(Fakes.Job("beam-machine-1", "Crash cases", "Ada Park", "estimate", 1e9));
                answers.Write(FakeLine.Answer(jobs) + "\n");
                answers.Flush();
            }
            return 0;
        }
    }

    /// <summary>The driver of NVIDIA, with an error number for each call that the test wants to fail.</summary>
    sealed class FakeDriver : INvidia
    {
        public readonly Dictionary<string, int> Errors = new Dictionary<string, int>();
        public string[] Names = { "NVIDIA RTX A4000" };
        public ulong Total = 8589934592, UsedMemory = 1048576000; // 8192 and 1000 MiB
        public bool Closed;

        int Error(string call)
        {
            int error;
            return Errors.TryGetValue(call, out error) ? error : 0;
        }

        public int Count(out uint count) { count = (uint)Names.Length; return Error("count"); }
        public int Name(uint card, out string name) { name = Names[card]; return Error("name"); }
        public int Util(uint card, out uint percent) { percent = 40 + card; return Error("util"); }
        public int Memory(uint card, out ulong total, out ulong used) { total = Total; used = UsedMemory; return Error("memory"); }
        public int Temperature(uint card, out uint degrees) { degrees = 38 + card; return Error("temperature"); }
        public string Words(int error) { return "error " + error; }
        public void Dispose() { Closed = true; }
    }

    sealed class NoScreens : IScreens
    {
        public View Last;
        public void Show(View view) { Last = view; }
    }
}
