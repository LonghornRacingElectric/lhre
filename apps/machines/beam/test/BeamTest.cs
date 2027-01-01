using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

namespace Lhre.Beam.Test
{
    /// <summary>The whole program without windows: what it shows, writes, says to Linux and sends.</summary>
    public sealed class BeamTests
    {
        static readonly double T0 = Fakes.At(12, 31, 14, 0);
        readonly string folder = Fakes.Folder();
        readonly FakeComputer computer = new FakeComputer(T0);
        readonly NoScreens screens = new NoScreens();
        readonly FakeLine line = new FakeLine();
        readonly List<string> log = new List<string>();
        readonly Config config = new Config { WatchOnly = false, Board = "https://jobs.example.org" };
        Outbox outbox;
        Sender sender;
        Memory memory;
        Beam beam;

        Beam Start()
        {
            outbox = new Outbox(Path.Combine(folder, "outbox"), 100000000);
            // Nobody starts this sender, so it only hands over the answers that the test gives it.
            sender = new Sender("http://127.0.0.1:9", "invented", config.Name, new Dictionary<string, object>(), outbox, log.Add);
            memory = new Memory(folder);
            return beam = new Beam(config, computer, config.WatchOnly ? null : screens, new Linux(() => line, log.Add), outbox, sender, memory, "start-7", log.Add);
        }

        void For(double seconds)
        {
            for (double end = computer.Now + seconds; computer.Now < end; computer.Now++) beam.Tick();
        }

        /// <summary>All records so far, as (kind, record).</summary>
        List<KeyValuePair<string, object>> Sent()
        {
            return Directory.GetFiles(Path.Combine(folder, "outbox")).OrderBy(f => f, StringComparer.Ordinal).Select(f => new KeyValuePair<string, object>(
                Path.GetFileNameWithoutExtension(f).Split('-').Last(), Json.Read(File.ReadAllText(f, Encoding.UTF8)))).ToList();
        }

        List<object> Marks()
        {
            return Sent().Where(s => s.Key == "mark").Select(s => s.Value).ToList();
        }

        void ServerSays(string mark, double? at = null)
        {
            sender.Answers.Enqueue(Json.Read("{\"status\": {\"at\": " + Json.Write(at ?? computer.Now) + ", \"machines\": [{\"name\": \"beam-machine\", \"mark\": " + mark + "}]}}"));
        }

        static string Claim(string person, double at)
        {
            return "{\"state\": \"reserved\", \"person\": \"" + person + "\", \"from_at\": " + Json.Write(at) + ", \"until_kind\": \"unknown\", \"via\": \"slack\"}";
        }

        /// <summary>Free, with a job: the notice is there.</summary>
        void GoNotice()
        {
            Start();
            line.Jobs.Add(Fakes.Job("beam-machine-1", "Crash cases", "Ada Park"));
            For(2110);
            Check.Same(true, screens.Last.Notice, "the notice");
        }

        public void TheDayOfAPerson()
        {
            Start();
            For(1700);
            Check.Same(false, screens.Last.Question || screens.Last.Notice || screens.Last.Card);
            For(200);
            Check.Same(true, screens.Last.Question, "the question after 30 minutes");
            Check.Near(200, screens.Last.Left, 2);
            line.Jobs.Add(Fakes.Job("beam-machine-1", "Crash cases", "Ada Park"));
            Check.Same(0, line.Heard.Count, "nothing starts in Linux during the question");
            For(210);
            Check.Same("free", line.LastState);
            Check.Same(true, screens.Last.Notice, "the notice");

            computer.Mouse++;
            beam.Touched();
            Check.Same(false, screens.Last.Notice, "the notice after a touch");
            Check.Same(true, screens.Last.Card, "the card");
            Check.Same("hold", line.LastState); // in the same moment, not at the next step

            beam.PickName("  Dee   Ito ");
            Check.Same("used", line.LastState);
            Check.Same(true, screens.Last.Thanks);
            Check.Same("Dee Ito", Json.Text(Marks().Single(), "person"));
            line.Jobs.Clear();
            computer.LastInput = computer.Now;
            For(9);
            Check.Same(false, screens.Last.Card, "the card after 8 s");
            Check.Same(true, line.Closed, "Linux is off while somebody works");

            For(600);
            computer.MoveMouse();
            beam.Done();
            Check.List(Marks().Select(m => Json.Text(m, "state") + " " + Json.Text(m, "via")), "reserved computer", "open computer");
            For(62);
            Check.Same(Mode.Free, screens.Last.Mode);
            Check.Same("Last used by Dee Ito, today until 2:45 PM", screens.Last.LastUsed);
        }

        public void TheCardLeavesAfter30SecondsAndTheHoldGoesOn()
        {
            GoNotice();
            computer.MoveMouse();
            beam.Touched();
            For(29);
            Check.Same(true, screens.Last.Card);
            beam.CardUsed(); // the mouse is on it
            For(29);
            Check.Same(true, screens.Last.Card);
            For(3);
            Check.Same(false, screens.Last.Card);
            Check.Same(Mode.Hold, screens.Last.Mode);
            For(240);
            Check.Same(true, screens.Last.Notice, "after a bump, the notice comes back");
        }

        public void TheEchoOfTheNoticeIsNoTouch()
        {
            GoNotice();
            computer.MoveMouse();
            beam.Touched();
            beam.Bumped();
            while (!screens.Last.Notice) For(1);
            computer.LastInput = computer.Now; // Windows counts an input when the notice takes the keyboard
            For(1);
            Check.Same(true, screens.Last.Notice, "nobody moved the mouse");
            For(5);
            computer.PressKey();
            For(1);
            Check.Same(false, screens.Last.Notice, "a key that went to another program");
        }

        public void AMouseMoveInTheFirstMomentOfTheNoticeIsATouch()
        {
            GoNotice();
            computer.MoveMouse();
            beam.Touched();
            beam.Bumped();
            while (!screens.Last.Notice) For(1);
            computer.MoveMouse();
            For(1);
            Check.Same(false, screens.Last.Notice);
        }

        public void TheNoticeGoesWhenTheJobsAreDone()
        {
            GoNotice();
            line.Jobs.Clear();
            For(7);
            Check.Same(false, screens.Last.Notice);
            Check.Same(true, screens.Last.JobsDone, "the short message");
            For(60);
            Check.Same(false, screens.Last.JobsDone);
        }

        public void WhenLinuxGoesSilentTheMessageDoesNotSayDone()
        {
            GoNotice();
            line.Silent = true;
            for (int i = 0; i < 100; i++)
            {
                For(1);
                Check.Same(false, screens.Last.JobsDone);
            }
            Check.Same(false, screens.Last.Notice);
        }

        public void AMouseAnswerLeavesTheQuestionInReachAndAKeyDoesNot()
        {
            Start();
            For(1900);
            computer.MoveMouse();
            beam.Tick();
            Check.Same(true, screens.Last.Question && screens.Last.Answered, "after the mouse");
            For(3);
            beam.QuestionUsed(); // the mouse is on it
            For(3);
            Check.Same(true, screens.Last.Question);
            For(5);
            Check.Same(false, screens.Last.Question);

            For(1900);
            Check.Same(true, screens.Last.Question);
            computer.PressKey();
            beam.Tick();
            Check.Same(false, screens.Last.Question, "after a key");
        }

        public void ThreeWaysToAnswerTheQuestion()
        {
            Start();
            For(1900);
            computer.MoveMouse();
            beam.StillHere();
            Check.Same(false, screens.Last.Question);
            Check.Same(Mode.Used, screens.Last.Mode);
            For(1900);
            computer.MoveMouse();
            beam.Tick();
            beam.Done();
            Check.Same(false, screens.Last.Question);
            For(62);
            Check.Same(Mode.Free, screens.Last.Mode);
        }

        public void ATimeoutEndsTheClaimFromSlack()
        {
            Start();
            For(20);
            ServerSays(Claim("Dee Ito", computer.Now - 5));
            For(5);
            Check.Same("Dee Ito", screens.Last.Person);
            Check.Same(0, Marks().Count, "the server knows this claim");
            For(2200);
            object mark = Marks().Single();
            Check.Same("open", Json.Text(mark, "state"));
            Check.Same("timeout", Json.Text(mark, "via"));
            Check.Same("Dee Ito", memory.LastPerson);
            // An answer that the server wrote before it got our mark changes nothing.
            ServerSays(Claim("Dee Ito", T0 + 15));
            For(5);
            Check.Same(Mode.Free, screens.Last.Mode);
        }

        public void TheLastFiveNamesStayAfterARestart()
        {
            Start();
            foreach (string name in new[] { "Ada Park", "Ben Ortiz", "Cam Reyes", "Dee Ito", "Eli Moss", "Ada Park and Fay Lund" })
            {
                For(1);
                ServerSays(Claim(name, computer.Now));
                For(1);
            }
            Check.List(new Memory(folder).Recents, "Ada Park", "Fay Lund", "Eli Moss", "Dee Ito", "Cam Reyes");
        }

        public void KeepItFreeUntilTomorrowAsksForTheNameToo()
        {
            GoNotice();
            computer.MoveMouse();
            beam.Touched();
            beam.KeepFree();
            Check.Same(Fakes.At(1, 1, 8, 0, 2027), Json.Number(Marks().Single(), "until_at"));
            Check.Same("kept free until Jan 1, 8 AM", Json.Text(Marks().Single(), "reason"));
            For(2);
            Check.Same(true, screens.Last.Card && !screens.Last.Thanks, "the card still asks");
            beam.PickName("Dee Ito");
            Check.Same(Fakes.At(1, 1, 8, 0, 2027), Json.Number(Marks().Last(), "until_at"));
            For(10000);
            Check.Same(Mode.Used, screens.Last.Mode);
        }

        public void RecordsInTheirTime()
        {
            Start();
            For(300);
            List<KeyValuePair<string, object>> sent = Sent();
            Check.Same(30, sent.Count(s => s.Key == "sample"));
            Check.Same(10, sent.Count(s => s.Key == "work"));
            Check.List(sent.Where(s => s.Key == "event").Select(s => Json.Text(s.Value, "kind")), "boot", "collector");
            object last = sent.Last(s => s.Key == "sample").Value;
            Check.Same(T0 + 290, Json.Number(last, "at"));
            Check.Same(290.0, Json.Number(last, "idle_for"));
            Start();
            Check.List(Sent().Where(s => s.Key == "event").Select(s => Json.Text(s.Value, "kind")).Skip(2), "collector"); // no start of the computer
        }

        public void AFileThatAnotherProgramHoldsDoesNotEndTheProgram()
        {
            Start();
            For(5);
            using (File.Open(Path.Combine(folder, "memory.json"), FileMode.Open, FileAccess.Read, FileShare.None)) beam.PickName("Dee Ito");
            Check.Same("Dee Ito", screens.Last.Person);
            Check.True(log.Last().StartsWith("cannot write a file"), log.Last());
            Check.Same("Dee Ito", Json.Text(Marks().Single(), "person"));
        }

        public void WatchingShowsNothingStartsNothingAndSendsOnlySamples()
        {
            config.WatchOnly = true;
            computer.Reading = () => Fakes.Load(Fakes.Program("browser.exe", computer.Now < T0 + 3600 ? 1.1 : 0), Fakes.Program("vmmem", 50, 0));
            Start();
            For(20);
            ServerSays(Claim("Dee Ito", computer.Now));
            For(6000);
            computer.MoveMouse();
            For(400);
            Check.Same(0, line.Heard.Count, "lines to Linux");
            Check.List(Sent().Select(s => s.Key).Distinct(), "sample");
            Check.Same(false, sender.WantPeople);
            string all = string.Join("\n", log);
            foreach (string words in new[]
            {
                "watch only", "counts as use: browser.exe kept a thread busy for 10 minutes", "The last one was browser.exe", "used -> asking: no input", "would show the question",
                "asking -> free", "\"via\":\"timeout\"", "free -> hold", "hold -> free: it was a bump", "the server says: reserved for Dee Ito, through slack", "This program used"
            }) Check.True(all.Contains(words), "the log does not say `" + words + "`:\n" + all);
            Check.True(!all.Contains("somebody works in Linux"), "without the link, nobody knows whose work it is");
        }

        public void AWrongClockIsSaidOnceWithTheTimeOfTheServer()
        {
            Start();
            For(5);
            ServerSays("{\"state\": \"open\", \"from_at\": null}", computer.Now - 400);
            For(5);
            ServerSays("{\"state\": \"open\", \"from_at\": null}", computer.Now - 400);
            For(5);
            object sent = Sent().Single(s => s.Key == "event" && Json.Text(s.Value, "kind") == "service").Value;
            Check.Same("The clock of this computer is 400 s ahead of the server", Json.Text(sent, "text"));
            Check.Same(T0 + 5 - 400, Json.Number(sent, "at"), "the server would refuse our time");
            ServerSays("{\"state\": \"open\", \"from_at\": null}", computer.Now - 100);
            For(5);
            Check.True(log.Last().Contains("right again"), log.Last());
        }

        public void LinuxGetsTheMemoryThatWindowsCanSpare()
        {
            computer.Reading = () =>
            {
                Load load = Fakes.Load(Fakes.Program("vmmem", 0.5, 0, 50e9));
                load.MemoryTotal = 270e9;
                load.MemoryUsed = 100e9;
                return load;
            };
            Start();
            For(2102);
            Check.Same(212e9, Json.Number(Json.Read(line.Heard[0]), "max_memory")); // 270 - 100 + 50, and 8 stay free
            computer.Reading = () => { Load load = Fakes.Load(); load.MemoryTotal = 270e9; load.MemoryUsed = 20e9; return load; };
            For(20);
            Check.Same(220.0 * (1 << 30), Json.Number(Json.Read(line.Heard.Last()), "max_memory"));
        }

        public void WorkOfAnotherInLinuxIsNeverDisturbed()
        {
            // 2 threads in the other Linux environment, and nobody touches the computer.
            computer.Reading = () => Fakes.Load(Fakes.Program("vmmem", 2, 0));
            line.Jobs.Add(Fakes.Job("beam-machine-1", "Crash cases", "Ada Park"));
            Start();
            For(20000);
            Check.Same(Mode.Used, screens.Last.Mode);
            Check.Same(0, line.Heard.Count, "lines to our Linux environment");
        }

        public void OurJobsDoNotStopThemselves()
        {
            computer.Reading = () => Fakes.Load(Fakes.Program("vmmem", line.Heard.Count > 0 ? 100 : 0, 0)); // the link says 96.2
            GoNotice();
            For(5000);
            Check.Same(true, screens.Last.Notice);
        }

        public void AReadingOfAMomentIsNoSample()
        {
            // The first reading after a start has no time to measure, and would say any number.
            double seconds = 0.05;
            computer.Reading = () =>
            {
                Load load = Fakes.Load(Fakes.Program("python.exe", 100));
                load.Seconds = seconds;
                return load;
            };
            Start();
            For(5);
            Check.Same(0, Sent().Count(s => s.Key == "sample" || s.Key == "work"));
            Check.True(!log.Any(l => l.Contains("counts as use")), "a moment counts as use");
            seconds = 10;
            For(10);
            Check.Same(1, Sent().Count(s => s.Key == "sample"));
        }

        public void TheNamesOfTheWorkspaceComeOnceAnHour()
        {
            Start();
            For(12);
            Check.Same(true, sender.WantPeople);
            sender.Answers.Enqueue(Json.Read("{\"people\": [{\"id\": \"U1\", \"name\": \"Ada Park\"}]}"));
            For(12);
            Check.Same(false, sender.WantPeople);
            Check.List(screens.Last.People, "Ada Park");
            Check.List(new Memory(folder).People, "Ada Park");
            For(3600);
            Check.Same(true, sender.WantPeople);
        }
    }
}
