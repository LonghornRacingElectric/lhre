using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Threading;

[assembly: AssemblyTitle("LHRe Beam")]
[assembly: AssemblyDescription("Shows who has the computer, and runs team jobs while nobody uses it")]
// Without this, .NET gives the window sizes of Windows 7 on a second monitor with another scale.
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]

namespace Lhre.Beam
{
    /// <summary>The computer that the program runs on.</summary>
    public sealed class RealComputer : IComputer
    {
        readonly Meter meter = new Meter();
        uint tick;
        double lastInput;

        public double Now { get { return Words.Seconds(DateTime.UtcNow); } }
        public TimeZoneInfo Zone { get { return TimeZoneInfo.Local; } }
        public bool KeysAreDown { get { return Win32.AnyKeyDown(); } }
        public List<Monitor> Monitors { get { return Win32.Monitors(); } }

        public double LastInput
        {
            get
            {
                uint now = Win32.LastInputTick();
                // Only a new tick gives a new time. Else the two clocks would drift, and look like input.
                if (now != tick || lastInput == 0) lastInput = Now - unchecked((uint)Environment.TickCount - now) / 1000.0;
                tick = now;
                return lastInput;
            }
        }

        public long Mouse
        {
            get
            {
                Win32.Point point;
                return Win32.GetCursorPos(out point) ? (long)point.X << 32 | (uint)point.Y : 0;
            }
        }

        public Load ReadLoad()
        {
            return meter.Read();
        }
    }

    public static class Start
    {
        const long OutboxLimit = 50000000; // about 2 days of load and work

        [STAThread]
        static int Main()
        {
            string folder = AppDomain.CurrentDomain.BaseDirectory;
            var log = new Log(Path.Combine(folder, "beam.log"));
            bool first;
            // The task starts the program each minute. Two of them would both show the notice.
            using (new Mutex(true, @"Local\lhre-beam", out first))
            {
                if (!first) return 0;
                // What nobody expected goes to the log, and the program ends. The task starts it again, and
                // until then our jobs stop, because the Linux environment hears nothing.
                AppDomain.CurrentDomain.UnhandledException += (sender, error) =>
                {
                    log.Write("stopped by an error: " + error.ExceptionObject);
                    // At once, before Windows shows a message about it to the person at the computer.
                    System.Diagnostics.Process.GetCurrentProcess().Kill();
                };
                try
                {
                    Config config = Config.Read(File.ReadAllLines(Path.Combine(folder, "beam.conf")));
                    if (config.WatchOnly) Watch(config, folder, log);
                    else Work(config, folder, log);
                    return 0;
                }
                catch (Exception error)
                {
                    if (!(error is FormatException || error is IOException)) throw;
                    log.Write("cannot start: " + error.Message);
                    return 2;
                }
            }
        }

        static void Watch(Config config, string folder, Log log)
        {
            Beam beam = Connect(config, folder, log, new RealComputer(), c => null);
            while (true) Thread.Sleep((int)(beam.Tick() * 1000));
        }

        // A method of its own, so that watching never loads the parts of Windows that draw.
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Work(Config config, string folder, Log log)
        {
            var computer = new RealComputer();
            Screens screens = null;
            Beam beam = Connect(config, folder, log, computer, c => screens = new Screens(c, config.Board, log.Write, true));
            screens.Run(beam);
        }

        static Beam Connect(Config config, string folder, Log log, IComputer computer, Func<IComputer, IScreens> screens)
        {
            Outbox outbox = null;
            Sender sender = null;
            if (config.Server != null)
            {
                outbox = new Outbox(Path.Combine(folder, "outbox"), OutboxLimit);
                sender = new Sender(config.Server, config.Token, config.Name, About(config, computer), outbox, log.Write);
                sender.Start();
            }
            Func<ILine> open = null;
            if (config.Link != null && !config.WatchOnly) open = () => new ProcessLine(config.Link, log.Write);
            return new Beam(config, computer, screens(computer), new Linux(open, log.Write), outbox, sender, new Memory(folder), Hardware.BootId(), log.Write);
        }

        static Dictionary<string, object> About(Config config, IComputer computer)
        {
            Load load = computer.ReadLoad();
            return new Dictionary<string, object>
            {
                { "role", config.Role }, { "os", Hardware.Windows() }, { "cpu", Hardware.Cpu() }, { "threads", load.Threads }, { "memory", load.MemoryTotal },
                { "gpu", load.Cards.Count == 0 ? null : load.Cards[0].Name }, { "takes_jobs", !config.WatchOnly && config.Link != null }, { "yields", true },
                { "caps", new Dictionary<string, object>() }, { "version", Version() }, { "booted_at", Hardware.BootedAt(computer.Now) }
            };
        }

        static string Version()
        {
            var version = Attribute.GetCustomAttribute(typeof(Start).Assembly, typeof(AssemblyInformationalVersionAttribute)) as AssemblyInformationalVersionAttribute;
            return version == null ? null : version.InformationalVersion;
        }
    }
}
