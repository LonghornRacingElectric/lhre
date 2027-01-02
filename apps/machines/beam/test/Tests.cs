using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;

namespace Lhre.Beam.Test
{
    /// <summary>Runs each public method of each class whose name ends with `Tests`. No test library comes with Windows.</summary>
    static class Tests
    {
        [STAThread]
        static int Main(string[] words)
        {
            if (words.Length > 0 && words[0] == "link") return FakeLink.Run(Console.In, Console.Out);
            if (words.Length > 1 && words[0] == "screens") return Math.Max(HiddenDesktop.Run(words[1], "loop-inside"), HiddenDesktop.Run(words[1], "screens-inside"));
            if (words.Length > 1 && words[0] == "loop-inside") return ScreenTest.Run(words[1], ScreenTest.RealLoop);
            if (words.Length > 1 && words[0] == "screens-inside") return ScreenTest.Run(words[1], ScreenTest.Everything);
            if (words.Length > 1 && words[0] == "records") return WriteRecords(words[1]);
            if (words.Length > 0 && words[0] == "cards") return ShowCards();
            if (words.Length > 4 && words[0] == "talk") return Talk(words[1], words[2], words[3], double.Parse(words[4]));

            int passed = 0, failed = 0;
            string only = words.Length > 0 ? words[0] : "";
            foreach (Type type in Assembly.GetExecutingAssembly().GetTypes().Where(t => t.Name.EndsWith("Tests") && t != typeof(Tests)))
                foreach (MethodInfo test in type.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.DeclaredOnly))
                {
                    string name = type.Name + "." + test.Name;
                    if (!name.Contains(only)) continue;
                    try
                    {
                        test.Invoke(Activator.CreateInstance(type), null);
                        passed++;
                    }
                    catch (TargetInvocationException error)
                    {
                        failed++;
                        Console.WriteLine("FAIL " + name + ": " + (error.InnerException is Failed ? error.InnerException.Message : error.InnerException.ToString()));
                    }
                }
            Console.WriteLine(passed + " passed, " + failed + " failed");
            return failed == 0 && passed > 0 ? 0 : 1;
        }

        /// <summary>The program without windows, against a real server, for handoff_test.py. It takes `wait SECONDS`,
        /// `claim NAME` or `done`, and then prints what it knows.</summary>
        static int Talk(string address, string token, string folder, double now)
        {
            var computer = new FakeComputer(now) { Reading = () => Fakes.Load(Fakes.Program("python.exe", 2.5, 0)) };
            var config = new Config { WatchOnly = false, Server = address, Token = token };
            var outbox = new Outbox(Path.Combine(folder, "outbox"), 10000000);
            var sender = new Sender(address, token, config.Name, new Dictionary<string, object> { { "yields", true }, { "threads", 128 } }, outbox, Console.Error.WriteLine);
            sender.Start();
            var screens = new NoScreens();
            var beam = new Beam(config, computer, screens, new Linux(null, Console.Error.WriteLine), outbox, sender, new Memory(folder), "start-7", text => { });
            for (string line; (line = Console.In.ReadLine()) != null;)
            {
                string[] command = line.Split(new[] { ' ' }, 2);
                if (command[0] == "claim") beam.PickName(command[1]);
                if (command[0] == "done") beam.Done();
                for (double end = computer.Now + (command[0] == "wait" ? double.Parse(command[1]) : 2); computer.Now < end; computer.Now++)
                {
                    beam.Tick();
                    System.Threading.Thread.Sleep(50); // the real server answers in real time
                }
                View view = screens.Last;
                Console.Out.WriteLine(Json.Write(new Dictionary<string, object> { { "state", view.Mode.ToString().ToLowerInvariant() }, { "person", view.Person }, { "people", view.People } }));
                Console.Out.Flush();
            }
            return 0;
        }

        /// <summary>What this computer says about its graphics cards, to compare with `nvidia-smi` and the Task Manager.</summary>
        static int ShowCards()
        {
            var meter = new Meter();
            meter.Read();
            System.Threading.Thread.Sleep(1000);
            foreach (GraphicsCard card in meter.Read().Cards)
                Console.WriteLine("{0}: {1}%, {2:0} of {3:0} MiB, {4} degrees. {5}", card.Name, card.Util, card.Used / (1 << 20), card.Total / (1 << 20), card.Temp,
                    string.Join(", ", card.Missing.Select(m => m.Key + ": " + m.Value)));
            return 0;
        }

        /// <summary>One record of each kind, for handoff_test.py. That test gives them to the real check of the server.</summary>
        static int WriteRecords(string file)
        {
            Load real = new Meter().Read(), invented = Fakes.Load(Fakes.Program("solver.exe", 12), Fakes.Program("vmmem", 90, 0, 7e10), Fakes.Program("MsMpEng.exe", 3, 0));
            var jobs = new List<Job> { new Job { Id = "beam-machine-3", Title = "Tire sweep", Person = "Ada Park" } };
            var state = new State(1800, 300, 1000, 1000);
            state.Claim("Dee Ito", 1000);
            state.Keep(5000, "kept free", 1001);
            state.Done(1002);
            var entries = new List<Dictionary<string, object>>();
            Action<string, object> add = (kind, record) => entries.Add(new Dictionary<string, object> { { "kind", kind }, { "record", record } });
            foreach (Load load in new[] { real, invented })
            {
                add("sample", Records.Sample("beam-machine", "start-1", 1000.123456, 12.34, load, true, jobs));
                add("sample", Records.Sample("beam-machine", "start-1", 1000, null, load, false, new List<Job>()));
                add("work", Records.Work("beam-machine", 1000, load, true, jobs));
                add("work", Records.Work("beam-machine", 1000, load, false, new List<Job>()));
            }
            foreach (Mark mark in state.TakeSaid()) add("mark", Records.MarkRecord("beam-machine", mark));
            add("event", Records.Event("beam-machine", 1000, "collector", "The program on the screens started"));
            File.WriteAllText(file, Json.Write(entries));
            return 0;
        }
    }

    sealed class Failed : Exception
    {
        public Failed(string text) : base(text) { }
    }

    static class Check
    {
        public static void Same(object expected, object real, string what = "")
        {
            if (!Equals(expected, real)) throw new Failed(what + " expected " + (expected ?? "null") + ", got " + (real ?? "null"));
        }

        public static void Near(double expected, double real, double by, string what = "")
        {
            if (!(Math.Abs(expected - real) <= by)) throw new Failed(what + " expected " + expected + ", got " + real);
        }

        public static void True(bool yes, string what)
        {
            if (!yes) throw new Failed(what);
        }

        public static void List(IEnumerable<string> real, params string[] expected)
        {
            Same(string.Join(" | ", expected), string.Join(" | ", real));
        }

        public static void Throws<T>(Action action, string words) where T : Exception
        {
            try { action(); }
            catch (T error)
            {
                True(error.Message.Contains(words), "the error does not say `" + words + "`: " + error.Message);
                return;
            }
            throw new Failed("no " + typeof(T).Name);
        }
    }
}
