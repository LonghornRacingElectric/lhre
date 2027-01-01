using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace Lhre.Beam.Test
{
    /// <summary>Which programs count as use, and by which name the log calls them.</summary>
    public sealed class UseTests
    {
        readonly Use use = new Use(new[] { "onedrive.exe" });
        double? ours; // threads of our jobs in Linux. Null: nobody knows, because it only watches

        void Read(int times, params Program[] programs)
        {
            for (int i = 0; i < times; i++) use.Add(Fakes.Load(programs), ours);
        }

        public void ASmallSimulationCountsAfter10Minutes()
        {
            Read(59, Fakes.Program("solver.exe", 0.8));
            Check.Same(null, use.Program, "after 9:50");
            Read(1, Fakes.Program("solver.exe", 0.8));
            Check.Same("solver.exe", use.Program, "after 10:00");
            Check.True(use.Why.Contains("solver.exe"), use.Why);
        }

        public void LessThanThatDoesNot()
        {
            Read(200, Fakes.Program("browser.exe", 0.79));
            Check.Same(null, use.Program);
        }

        public void AShortPeakIsNot10MinutesOfWork()
        {
            // 3.9 threads for 7 minutes are more than 0.8 in the mean of 10 minutes.
            Read(18, Fakes.Program("installer.exe", 0));
            Read(42, Fakes.Program("installer.exe", 3.9));
            Check.Same(null, use.Program);
        }

        public void ASolverThatWaitsForItsDiskNowAndThenCounts()
        {
            for (int i = 0; i < 6; i++)
            {
                Read(9, Fakes.Program("solver.exe", 1.2));
                Read(1, Fakes.Program("solver.exe", 0));
            }
            Check.Same("solver.exe", use.Program);
        }

        public void TheProcessesOfOneProgramCountTogether()
        {
            Read(60, Fakes.Program("rank.exe", 0.3), Fakes.Program("RANK.exe", 0.3), Fakes.Program("rank.exe", 0.3));
            Check.Same("rank.exe", use.Program);
        }

        public void WorkOverSshCountsAbove4Threads()
        {
            Read(60, Fakes.Program("python.exe", 4, 0));
            Check.Same(null, use.Program, "4.0 threads in session 0");
            Read(6, Fakes.Program("python.exe", 2.3, 0), Fakes.Program("node.exe", 1.8, 0));
            Check.Same("python.exe", use.Program, "4.1 threads together");
        }

        public void TheMeanOfAMinuteCounts()
        {
            Read(5, Fakes.Program("python.exe", 1, 0));
            Read(1, Fakes.Program("python.exe", 18, 0));
            Check.Near(23 / 6.0, use.Threads, 1e-9);
            Check.Same(null, use.Program);
            Read(1, Fakes.Program("python.exe", 4, 0));
            Check.Same("python.exe", use.Program); // (4 x 1 + 18 + 4) / 6 = 4.3
        }

        public void WindowsLinuxTheListAndThisProgramNeverCount()
        {
            Program own = Fakes.Program("lhre-beam.exe", 9, 1, 1e8, 90);
            own.Id = System.Diagnostics.Process.GetCurrentProcess().Id;
            Read(100, own, Fakes.Program("MsMpEng.exe", 30, 0), Fakes.Program("TiWorker.exe", 9, 0), Fakes.Program("SearchIndexer.exe", 9, 0),
                Fakes.Program("vmmem", 100, 0), Fakes.Program("vmmemWSL", 100, 0), Fakes.Program("OneDrive.exe", 9), Fakes.Program("dwm.exe", 2, 1, 1e8, 60));
            Check.Same(null, use.Program);
            Check.Same(0.0, use.Threads);
        }

        public void WorkOfAnotherInLinuxCountsAfter10Minutes()
        {
            ours = 0;
            Read(60, Fakes.Program("vmmem", 1, 0));
            Check.Same(null, use.Program, "1.0 threads");
            Read(59, Fakes.Program("vmmem", 1.1, 0));
            Check.Same("Linux", use.Program, "1.1 threads for most of the 10 minutes");
            Check.True(use.Why.Contains("besides our jobs"), use.Why);
        }

        public void OurOwnJobsInLinuxAreNotWorkOfAnother()
        {
            // The virtual machine needs some load of its own for our 100 threads.
            ours = 100;
            Read(100, Fakes.Program("vmmemWSL", 110.9, 0));
            Check.Same(null, use.Program);
            Read(60, Fakes.Program("vmmemWSL", 116, 0));
            Check.Same("Linux", use.Program, "our 100 threads and 16 more");
        }

        public void AShortPeakInLinuxIsNotWorkOfAnother()
        {
            // The first minutes of this program are not 10 minutes.
            ours = 0;
            Read(20, Fakes.Program("vmmem", 120, 0));
            Check.Same(null, use.Program);
            // The start of Linux, or a job that the link does not name yet: 120 threads for 4 minutes.
            Read(60, Fakes.Program("vmmem", 0.1, 0));
            Read(24, Fakes.Program("vmmem", 120, 0));
            Check.Same(null, use.Program);
        }

        public void WhoOnlyWatchesCannotTellWhoseWorkInLinuxItIs()
        {
            ours = null;
            Read(100, Fakes.Program("vmmem", 100, 0));
            Check.Same(null, use.Program);
        }

        public void TheGraphicsCardCountsAbove10Percent()
        {
            Read(10, Fakes.Program("player.exe", 0.1, 1, 1e8, 10));
            Check.Same(null, use.Program);
            Read(6, Fakes.Program("render.exe", 0.1, 1, 1e8, 11));
            Check.Same("render.exe", use.Program);
            Read(6, Fakes.Program("render.exe", 0.1, 1, 1e8, 0));
            Check.Same(null, use.Program, "a minute later");
        }
    }

    /// <summary>The numbers in the records. handoff_test.py gives them to the check of the server too.</summary>
    public sealed class RecordsTests
    {
        static readonly List<Job> None = new List<Job>(), One = new List<Job> { Fakes.Job("beam-machine-3", "Tire sweep", "Ada Park") };
        readonly Load load = Fakes.Load(Fakes.Program("solver.exe", 12, 1, 6e9), Fakes.Program("python.exe", 2, 0, 1e9), Fakes.Program("MsMpEng.exe", 3, 0, 5e8),
            Fakes.Program("vmmem", 90, 0, 5e10), Fakes.Program("idle.exe", 0.01, 1, 1e8));

        static double Owner(object sample, string part, string owner)
        {
            return Json.Number(Json.Map(Json.Map(sample, part), "by_owner"), owner).Value;
        }

        public void WindowsSaysWhenItStarted()
        {
            double now = Words.Seconds(DateTime.UtcNow), at = Hardware.BootedAt(now);
            Check.True(at < now && at > now - 400 * 86400.0 && at == Math.Floor(at), "started at " + at);
            // The time since the start grows with the clock, so the start stays.
            System.Threading.Thread.Sleep(1100);
            Check.True(Math.Abs(Hardware.BootedAt(Words.Seconds(DateTime.UtcNow)) - at) <= 1, "the start moved");
        }

        public void ASampleSaysWhoseLoadItIs()
        {
            var sample = Records.Sample("beam-machine", "start-7", 1000, 12.34, load, true, One);
            Check.Same(107.51, Json.Number(Json.Map(sample, "cpu"), "busy")); // 12 + 2 + 3 + 90 + 0.01, and 0.5 of no program
            Check.Same(90.0, Owner(sample, "cpu", "filed"));
            Check.Same(14.01, Owner(sample, "cpu", "unfiled"));
            Check.Same(3.5, Owner(sample, "cpu", "system"));
            Check.Same(5e10, Owner(sample, "memory", "filed"));
            Check.Same(7.1e9, Owner(sample, "memory", "unfiled"));
            Check.Same(12.3, Json.Number(sample, "idle_for"));
            Check.Same(90.0, Json.Number(Json.Map(Json.Map(sample, "cpu"), "by_job"), "beam-machine-3"));
            Check.Same(128.0, Json.Number(Json.Map(sample, "cpu"), "threads"));
        }

        public void LoadInLinuxWithoutOurEnvironmentIsWorkOfAnother()
        {
            var sample = Records.Sample("beam-machine", "start-7", 1000, null, load, false, None);
            Check.Same(0.0, Owner(sample, "cpu", "filed"));
            Check.Same(104.01, Owner(sample, "cpu", "unfiled"));
            Check.Same(null, sample["idle_for"]);
        }

        public void EachValueThatIsMissingHasAReason()
        {
            var sample = Records.Sample("beam-machine", "start-7", 1000, 1, load, true, One);
            Check.Same(38.0, Json.Number(Json.Map(sample, "temps"), "gpu"));
            Check.Same(38.0, ((Dictionary<string, object>)((object[])sample["gpu"])[0])["temp"]);
            Check.List(Json.Map(sample, "missing").Select(m => m.Key + ": " + m.Value), "temps.cpu: Windows does not give it");

            load.Cards = new List<GraphicsCard> { new GraphicsCard { Name = "A", Util = 3, Used = 5, Temp = 40 }, new GraphicsCard { Name = "B" } };
            load.Cards[1].Missing["util"] = "no driver";
            load.Cards[1].Missing["mem_used"] = "no driver";
            load.Cards[1].Missing["temp"] = "no sensor";
            sample = Records.Sample("beam-machine", "start-7", 1000, 1, load, true, One);
            Check.List(Json.Map(sample, "missing").Select(m => m.Key + ": " + m.Value), "temps.cpu: Windows does not give it", "gpu.util: B: no driver", "gpu.mem_used: B: no driver", "gpu.temp: B: no sensor");
            Check.Same(40.0, Json.Number(Json.Map(sample, "temps"), "gpu"));
            var second = (Dictionary<string, object>)((object[])sample["gpu"])[1];
            Check.Same(null, second["util"]);
            Check.Same(null, second["mem_used"]);

            load.Cards = new List<GraphicsCard>();
            sample = Records.Sample("beam-machine", "start-7", 1000, 1, load, true, One);
            Check.List(Json.Map(sample, "missing").Keys, "temps.cpu");
            Check.Same(null, Json.Map(sample, "temps")["gpu"]);
        }

        public void TwoJobsGetNoLoadOfTheirOwn()
        {
            // Nobody knows which one of them has the 90 threads.
            var sample = Records.Sample("beam-machine", "start-7", 1000, 1, load, true, One.Concat(One).ToList());
            Check.Same(0, Json.Map(Json.Map(sample, "cpu"), "by_job").Count);
        }

        public void WorkHasTheNamesOfProgramsAndNothingElseOfThem()
        {
            var work = Records.Work("beam-machine", 1000, load, true, One);
            var groups = ((object[])work["groups"]).Cast<Dictionary<string, object>>().ToList();
            Check.List(groups.Select(g => g["title"] + "/" + g["owner"] + "/" + g["cpu"]), "Tire sweep/filed/90", "solver.exe/unfiled/12", "MsMpEng.exe/system/3", "python.exe/unfiled/2");
            Check.Same("job:beam-machine-3", groups[0]["key"]);
            Check.Same("program:solver.exe", groups[1]["key"]);
            var process = (Dictionary<string, object>)((object[])groups[1]["processes"]).Single();
            Check.Same("solver.exe", process["command"]);
            Check.Same(null, process["user"]);
            Check.Same(null, groups[1]["folder"]);
            Check.Same(1798718400.0, process["started_at"]); // 2026-12-31 12:00 UTC
        }

        public void TheMarkOfThisMachineComesFromTheAnswer()
        {
            string answer = @"{""ok"": true, ""status"": {""at"": 5, ""machines"": [{""name"": ""hil"", ""mark"": {""state"": ""closed"", ""from_at"": 9}},
                {""name"": ""beam-machine"", ""mark"": {""state"": ""reserved"", ""person"": ""Dee\nIto"", ""from_at"": 1798479600.123, ""until_at"": null, ""until_kind"": ""unknown"", ""via"": ""slack""}}]}}";
            Mark mark = Records.MarkFrom(Json.Read(answer), "beam-machine");
            Check.Same("reserved", mark.State);
            Check.Same("Dee Ito", mark.Person);
            Check.Near(1798479600.123, mark.FromAt, 1e-4);
            Check.Same("slack", mark.Via);
            Check.Same(null, mark.UntilAt);
            Check.Same(null, Records.MarkFrom(Json.Read(answer), "other"));
            // Answers that break the contract must not stop the screens.
            foreach (string bad in new[] { "{}", "[]", "3", @"{""status"": []}", @"{""status"": {""machines"": [3, null, {""name"": ""beam-machine"", ""mark"": 4}]}}" })
                Check.Same(null, Records.MarkFrom(Json.Read(bad), "beam-machine"), bad);
        }

        public void AMarkThatNobodyEverMadeIsOld()
        {
            Mark mark = Records.MarkFrom(Json.Read(@"{""status"": {""machines"": [{""name"": ""b"", ""mark"": {""state"": ""open"", ""from_at"": null}}]}}"), "b");
            Check.Same(0.0, mark.FromAt);
        }

        public void TheNamesOfTheWorkspace()
        {
            List<string> names = Records.PeopleFrom(Json.Read(@"{""people"": [{""id"": ""U1"", ""name"": ""Ada Park""}, {""id"": ""U2"", ""name"": ""  ""}, {""id"": ""U3"", ""name"": ""Ben Ortiz""}, 7]}"));
            Check.List(names, "Ada Park", "Ben Ortiz");
            Check.Same(null, Records.PeopleFrom(Json.Read("{}")), "an answer without names keeps the old ones");
        }
    }

    /// <summary>The values of a graphics card: from the driver of NVIDIA, else from Windows, else a reason.</summary>
    public sealed class CardsTests
    {
        readonly FakeDriver driver = new FakeDriver();
        int opened;

        Nvidia Make()
        {
            return new Nvidia(() => { opened++; return driver; });
        }

        static GraphicsCard Windows(string name, bool nvidia, double used)
        {
            return new GraphicsCard { Name = name, Nvidia = nvidia, Total = 8.46e9, Used = used, Util = 7, Missing = { { "temp", "Windows does not give it" } } };
        }

        static string Text(GraphicsCard c)
        {
            return c.Name + " " + c.Util + "% " + c.Used + "/" + c.Total + " " + c.Temp + " " + string.Join(", ", c.Missing.Select(m => m.Key + ": " + m.Value));
        }

        public void TheDriverKnowsBetterThanWindows()
        {
            List<GraphicsCard> cards = Make().Read(new List<GraphicsCard> { Windows("NVIDIA RTX A4000", true, 9) });
            Check.List(cards.Select(Text), "NVIDIA RTX A4000 40% 1048576000/8589934592 38 ");
        }

        public void OneWrongCallCostsOnlyItsValue()
        {
            driver.Errors["temperature"] = 3;
            driver.Errors["memory"] = 13;
            List<GraphicsCard> cards = Make().Read(new List<GraphicsCard> { Windows("NVIDIA RTX A4000", true, 9) });
            // The memory comes from Windows then. Nobody else has the temperature.
            Check.List(cards.Select(Text), "NVIDIA RTX A4000 40% 9/8460000000  temp: the NVIDIA driver says: error 3");
        }

        public void AMemoryThatCannotBeIsNoMemory()
        {
            driver.UsedMemory = ulong.MaxValue; // the sign of the driver for "not available"
            List<GraphicsCard> cards = Make().Read(new List<GraphicsCard>());
            Check.Same(null, cards.Single().Used);
            Check.True(cards.Single().Missing["mem_used"].Contains("driver"), cards.Single().Missing["mem_used"]);
        }

        public void EachCardComesOnce()
        {
            driver.Names = new[] { "NVIDIA RTX A4000", "NVIDIA T400" };
            List<GraphicsCard> cards = Make().Read(new List<GraphicsCard> { Windows("Intel Graphics", false, 1), Windows("NVIDIA T400", true, 2), Windows("RTX A4000 (other words)", true, 3) });
            Check.List(cards.Select(c => c.Name + " " + c.Util), "NVIDIA RTX A4000 40", "NVIDIA T400 41", "Intel Graphics 7");
            // A card that computes only is not in the list of Windows.
            cards = Make().Read(new List<GraphicsCard>());
            Check.List(cards.Select(c => c.Name), "NVIDIA RTX A4000", "NVIDIA T400");
        }

        public void TwoCardsDoNotSwapTheirValues()
        {
            driver.Names = new[] { "NVIDIA RTX A4000", "NVIDIA T400" };
            driver.Errors["memory"] = 13;
            List<GraphicsCard> cards = Make().Read(new List<GraphicsCard> { Windows("NVIDIA T400", true, 2), Windows("RTX A4000 (other words)", true, 3) });
            Check.List(cards.Select(c => c.Name + " " + c.Used), "NVIDIA RTX A4000 3", "NVIDIA T400 2");
        }

        public void WithoutTheDriverWindowsSaysWhatItCan()
        {
            var none = new Nvidia(() => { opened++; throw new DllNotFoundException("nvml.dll is not there"); });
            for (int i = 0; i < 30; i++)
            {
                List<GraphicsCard> cards = none.Read(new List<GraphicsCard> { Windows("Intel Graphics", false, 1), Windows("NVIDIA RTX A4000", true, 9) });
                Check.List(cards.Select(Text), "NVIDIA RTX A4000 7% 9/8460000000  temp: nvml.dll is not there", "Intel Graphics 7% 1/8460000000  temp: Windows does not give it");
            }
            Check.Same(1, opened, "tries in 5 minutes");
            none.Read(new List<GraphicsCard>());
            Check.Same(2, opened, "tries after 5 minutes");
        }

        public void AfterAnUpdateOfTheDriverItStartsAgain()
        {
            Nvidia nvidia = Make();
            nvidia.Read(new List<GraphicsCard>());
            driver.Errors["count"] = 18;
            List<GraphicsCard> cards = nvidia.Read(new List<GraphicsCard> { Windows("NVIDIA RTX A4000", true, 9) });
            Check.Same(true, driver.Closed);
            Check.Same(9.0, cards.Single().Used);
            Check.Same("the NVIDIA driver says: error 18", cards.Single().Missing["temp"]);
            driver.Errors.Clear();
            for (int i = 0; i < 30; i++) cards = nvidia.Read(new List<GraphicsCard>());
            Check.Same(38.0, cards.Single().Temp);
        }

        public void AWrongFileIsNoDriver()
        {
            string system = Environment.SystemDirectory;
            Check.Throws<DllNotFoundException>(() => new NvidiaDriver(Path.Combine(system, "no-such-file.dll")), "no-such-file.dll of the NVIDIA driver does not load");
            Check.Throws<DllNotFoundException>(() => new NvidiaDriver(Path.Combine(system, "version.dll")), "version.dll of the NVIDIA driver does not start");
        }
    }

    public sealed class WordsTests
    {
        readonly double now = Fakes.At(12, 31, 19, 42);

        string End(string kind, double? high)
        {
            return Words.End(kind, high, now, Fakes.Austin);
        }

        public void EndsOfJobs()
        {
            Check.Same("until about 9:40 PM", End("estimate", Fakes.At(12, 31, 21, 40)));
            Check.Same("until 11 PM", End("declared", Fakes.At(12, 31, 23, 0)));
            Check.Same("until about Jan 4, 6 PM", End("approximate", Fakes.At(1, 4, 18, 0, 2027)));
            Check.Same("no end", End("indefinite", Fakes.At(1, 7, 18, 0, 2027)));
            Check.Same("", End("unknown", null));
            Check.Same("about done", End("estimate", now - 60));
            foreach (double wrong in new[] { 1e17, double.NaN, double.PositiveInfinity }) Check.Same("", End("estimate", wrong));
        }

        public void LastUse()
        {
            Check.Same("Last used by Dee Ito, yesterday until 6:10 PM", Words.LastUsed("Dee Ito", Fakes.At(12, 30, 18, 10), now, Fakes.Austin));
            Check.Same("Last used today until 9:05 AM", Words.LastUsed(null, Fakes.At(12, 31, 9, 5), now, Fakes.Austin));
            Check.Same("Last used by Dee Ito, on Dec 24 until 6:00 PM", Words.LastUsed("Dee Ito", Fakes.At(12, 24, 18, 0), now, Fakes.Austin));
        }

        public void Tomorrow()
        {
            Check.Same(Fakes.At(1, 1, 8, 0, 2027), Words.Tomorrow(now, Fakes.Austin));
            Check.Same(Fakes.At(1, 1, 8, 0, 2027), Words.Tomorrow(Fakes.At(1, 1, 2, 0, 2027), Fakes.Austin), "at 2 AM");
            Check.Same(Fakes.At(1, 2, 8, 0, 2027), Words.Tomorrow(Fakes.At(1, 1, 7, 0, 2027), Fakes.Austin), "at 7 AM");
        }

        public void Countdowns()
        {
            Check.Same("5:00", Words.Countdown(300));
            Check.Same("0:09", Words.Countdown(8.2));
            Check.Same("0:00", Words.Countdown(-3));
            Check.Same("30 minutes", Words.Minutes(1800));
            Check.Same("1 minute", Words.Minutes(60));
        }

        public void TextsOfOthersBecomeOnePlainLine()
        {
            Check.Same("a b c", Words.Clean(" a\r\n\tb \u0000 c ", 50));
            Check.Same("abc", Words.Clean("a\u202Eb\u200Fc\uD800", 50), "signs that turn the text, and half a letter");
            Check.Same("\uD83D\uDE97 x", Words.Clean("\uD83D\uDE97 x", 50));
            Check.Same("<Run>{0}&", Words.Clean("<Run>{0}&", 50));
            Check.Same("abcde", Words.Clean("abcdefgh", 5));
            Check.Same("", Words.Clean(null, 5));
        }

        public void Search()
        {
            string[] names = { "Ben Ortiz", "Zoé Brandt", "Ada Park", "Abe Zorn", "Bo Park", "Ada Park" };
            Check.List(Words.Find(names, "zo", 6), "Zoé Brandt", "Abe Zorn");
            Check.List(Words.Find(names, "par", 6), "Ada Park", "Bo Park");
            Check.List(Words.Find(names, "park a", 1), "Ada Park");
            Check.List(Words.Find(names, "ZOÉ", 6), "Zoé Brandt");
            Check.List(Words.Find(names, "r", 2), "Abe Zorn", "Ada Park");
            Check.List(Words.Find(names, "xyz", 6), new string[0]);
            Check.List(Words.Find(names, "\uD83D", 1), "Abe Zorn");
        }
    }

    public sealed class QrTests
    {
        /// <summary>The same address, written by another program: qrcode 8.3.1 for Python, with correction M.</summary>
        const string Expected = @"
#######.....####...##.#######
#.....#...#.#######.#.#.....#
#.###.#.###..#.#..###.#.###.#
#.###.#.#.##..##.#.#..#.###.#
#.###.#.#...#..##.###.#.###.#
#.....#.#........#....#.....#
#######.#.#.#.#.#.#.#.#######
........#...#.#.#..##........
#.#####..#......####..#####..
#...##.##...####.###.##.#...#
###.#.#..#...#####..#.##.....
#.#.##...##..#.#....###.##.#.
#.##..#.#..##.##.#.....#.##..
.#.##...#####..##########...#
#####.#..###......#......##..
....#..#.####.#.#.#.#...#..#.
##.#.###..##....##.#.....##..
#.#.##.#..#..###.####.###.#.#
#..##.#...##.#####...###..#..
#..#....##..##.#.....#.#...#.
#..######...#.##.#..#####.###
........###.#..##..##...#####
#######....#.....#.##.#.###..
#.....#.##..#.#.#..##...#..#.
#.###.#.#..##...#.#.#####.#.#
#.###.#.#.##.###.###.....##..
#.###.#.#.#....###.#########.
#.....#.....##.#.##.##...#.#.
#######.###.####...#......#..";

        public void TheCodeIsTheSameAsThatOfAnotherProgram()
        {
            Compare("https://jobs.example.org/how", Expected);
            Compare("https://a-much-longer-name.of-a-site.example.org/how?from=beam-machine", TwoBlocks);
        }

        /// <summary>Version 5 has its data in two blocks.</summary>
        const string TwoBlocks = @"
#######.###.#..###.###.#..###.#######
#.....#....##.....##..#.##..#.#.....#
#.###.#..##.#######..#.#...#..#.###.#
#.###.#.##.###.#..#......##.#.#.###.#
#.###.#.#..#.#.#.#...#.#.####.#.###.#
#.....#.###...#.##.#......#.#.#.....#
#######.#.#.#.#.#.#.#.#.#.#.#.#######
........##......#..#.#.#...#.........
#...#.###.####.##..####.#..#######..#
.#.....####.##....##...#..##.#..####.
#..########..#.#.###.#.#####.#.###...
.#........#..#.###.###....##...##.##.
#####.#..#..#.#.##...#..#..#..##..###
#.......##.#..###.#..#.#.###....##...
.#.##.##..#.#.##.#..#..#..###..#####.
.##....#..####.#.##.###.#.###.###.#..
####..#.#.###.##..#..####..#..##.####
..##....##....#.#..###.#..####..####.
#...#.##.#...##.###.#..#####..#......
...#.#.....#..#..##..###........#.##.
#####.#...###..#.######.#..#.###.##..
..#.....##.###.####.#..#.####..##....
###..##..#.....#..#.##.##..#..#####..
#.####.##.#######....#.##.#.#.###.##.
....#.#.#...##..#..##..##....###.###.
#.#..#..#....##..###.#.#.####...#....
...#.##.####.#.#..##...######.####...
..#..#........####.###.##.#.#..##.###
#####.#.#........#..#####...#####.###
........##...#.##.#..#.##.#.#...#....
#######.#####..###..#..#..#.#.#.#....
#.....#..#.########.#.#...#.#...####.
#.###.#.#...####..#...#.#.#.#######.#
#.###.#....#..#.#..##..#.###.###.#..#
#.###.#..##.##..###.#..##.#.#.#......
#.....#..####....##..####.#.....####.
#######.#...#.####.###.#...#...#..###";

        static void Compare(string address, string expected)
        {
            bool[,] code = Qr.Make(address);
            int size = code.GetLength(0);
            var text = new StringBuilder();
            for (int y = 0; y < size; y++)
            {
                text.Append('\n');
                for (int x = 0; x < size; x++) text.Append(code[y, x] ? '#' : '.');
            }
            Check.Same(expected.Replace("\r", ""), text.ToString(), address);
        }

        public void ATooLongAddressSaysSo()
        {
            Qr.Make(new string('a', 106));
            Check.Throws<ArgumentException>(() => Qr.Make(new string('a', 107)), "too long");
        }
    }

    public sealed class ConfigTests
    {
        public void WithoutAWordItOnlyWatches()
        {
            Config config = Config.Read(new string[0]);
            Check.True(config.WatchOnly, "watch only");
            Check.Same(30.0, config.QuietMinutes);
            Check.Same(5.0, config.AskMinutes);
            Check.Same(220.0, config.MaxMemoryGb);
        }

        public void EachLine()
        {
            Config config = Config.Read(new[] { "# a comment", "", "name = b", " watch_only=false ", "server = http://s:8092", "token = a=b", "board = https://jobs.example.org/",
                "never_counts = a.exe, b c.exe ,", "quiet_minutes = 0.5", "link = wsl.exe -d Team -u root --exec python3 -m x" });
            Check.Same(false, config.WatchOnly);
            Check.Same("a=b", config.Token);
            Check.Same("https://jobs.example.org", config.Board);
            Check.List(config.NeverCounts, "a.exe", "b c.exe");
            Check.Same(0.5, config.QuietMinutes);
            Check.Same("wsl.exe -d Team -u root --exec python3 -m x", config.Link);
        }

        public void AWrongLineStopsTheStart()
        {
            // A wrong word must not become the real mode, and the board must never be a program.
            foreach (string wrong in new[] { "watch_only = no", "watchonly = true", "words", "board = calc.exe", "board = file:///c:/x.exe", "quiet_minutes = 0", "ask_minutes = NaN", "server = http://s" })
                Check.Throws<FormatException>(() => Config.Read(new[] { wrong }), "beam.conf");
        }
    }

    public sealed class OutboxTests
    {
        readonly string folder = Fakes.Folder();

        static Dictionary<string, object> Record(int number, int length = 0)
        {
            return new Dictionary<string, object> { { "n", number }, { "fill", new string('x', length) } };
        }

        static List<int> Numbers(List<string> entries)
        {
            return entries.Select(e => (int)Json.Number(Json.Map(Json.Read(e), "record"), "n").Value).ToList();
        }

        public void RecordsGoInTheirOrderWithTheirKind()
        {
            var outbox = new Outbox(folder, 1000000);
            outbox.Add("mark", 20, Record(2));
            outbox.Add("sample", 3, Record(1));
            outbox.Add("mark", 20, Record(3));
            List<string> entries;
            Check.Same(3, outbox.Next(out entries).Count);
            Check.List(Numbers(entries).Select(n => n.ToString()), "1", "2", "3");
            Check.List(entries.Select(e => Json.Text(Json.Read(e), "kind")), "sample", "mark", "mark");
        }

        public void TheLimitDropsOldLoadAndNeverAMark()
        {
            var outbox = new Outbox(folder, 2500);
            outbox.Add("mark", 1, Record(1, 1000));
            for (int i = 2; i <= 5; i++) outbox.Add(i % 2 == 0 ? "sample" : "work", i, Record(i, 1000));
            outbox.Add("event", 6, Record(6, 1000));
            List<string> entries;
            outbox.Next(out entries);
            Check.List(Numbers(entries).Select(n => n.ToString()), "1", "4", "5", "6");
        }

        public void ALargeOutboxGoesInParts()
        {
            var outbox = new Outbox(folder, 100000000);
            for (int i = 1; i <= 3; i++) outbox.Add("work", i, Record(i, 400000));
            List<string> entries;
            Check.Same(2, outbox.Next(out entries).Count);
            outbox.Add("work", 0, Record(0, 3000000));
            Check.Same(1, outbox.Next(out entries).Count, "one record that is larger than a part goes alone");
        }

        public void AHalfFileDoesNotStopTheOthers()
        {
            var outbox = new Outbox(folder, 1000000);
            File.WriteAllText(Path.Combine(folder, "0000000001.000-000000-sample.json"), "{\"n\": 1");
            File.WriteAllText(Path.Combine(folder, "0000000002.000-000000-sample.json"), "");
            outbox.Add("mark", 3, Record(3));
            List<string> entries;
            Check.Same(1, outbox.Next(out entries).Count);
            Check.List(Numbers(entries).Select(n => n.ToString()), "3");
        }
    }

    /// <summary>A server for one connection at a time, on the loopback address.</summary>
    sealed class SmallServer : IDisposable
    {
        readonly TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
        public readonly List<string> Heads = new List<string>(), Bodies = new List<string>();
        public string Status = "200 OK", Answer = "{\"ok\": true, \"refused\": [], \"status\": {}}", Extra = "";

        public SmallServer()
        {
            listener.Start();
            new Thread(Run) { IsBackground = true }.Start();
        }

        public string Address { get { return "http://127.0.0.1:" + ((IPEndPoint)listener.LocalEndpoint).Port; } }

        void Run()
        {
            while (true)
            {
                TcpClient client;
                try { client = listener.AcceptTcpClient(); }
                catch (SocketException) { return; } // the test is over
                using (client)
                using (NetworkStream stream = client.GetStream())
                {
                    var head = new StringBuilder();
                    while (!head.ToString().EndsWith("\r\n\r\n")) head.Append((char)stream.ReadByte());
                    string length = head.ToString().Split('\n').First(l => l.StartsWith("Content-Length:")).Split(':')[1];
                    var body = new byte[int.Parse(length)];
                    for (int at = 0; at < body.Length;) at += stream.Read(body, at, body.Length - at);
                    using (var unzip = new StreamReader(new GZipStream(new MemoryStream(body), CompressionMode.Decompress), Encoding.UTF8)) Bodies.Add(unzip.ReadToEnd());
                    Heads.Add(head.ToString());
                    byte[] answer = Encoding.UTF8.GetBytes(Answer);
                    byte[] top = Encoding.ASCII.GetBytes("HTTP/1.1 " + Status + "\r\n" + Extra + "Content-Length: " + answer.Length + "\r\nConnection: close\r\n\r\n");
                    stream.Write(top, 0, top.Length);
                    stream.Write(answer, 0, answer.Length);
                }
            }
        }

        public void Dispose()
        {
            listener.Stop();
        }
    }

    public sealed class SenderTests
    {
        readonly string folder = Fakes.Folder();
        readonly List<string> log = new List<string>();

        Sender Make(string address, out Outbox outbox)
        {
            outbox = new Outbox(folder, 1000000);
            outbox.Add("sample", 1, new Dictionary<string, object> { { "machine", "beam-machine" }, { "title", "Zoé" } });
            return new Sender(address, "invented", "beam-machine", new Dictionary<string, object> { { "yields", true } }, outbox, log.Add);
        }

        int Waiting { get { return Directory.GetFiles(folder).Length; } }

        public void ABatchAsTheContractSays()
        {
            using (var server = new SmallServer())
            {
                Outbox outbox;
                Sender sender = Make(server.Address, out outbox);
                sender.WantPeople = true;
                Check.Same(true, sender.SendOne());
                Check.Same(0, Waiting, "files after the answer");
                Check.Same(false, sender.SendOne(), "a second call");
                Check.True(server.Heads[0].StartsWith("POST /ingest HTTP/1.1"), server.Heads[0]);
                Check.True(server.Heads[0].Contains("Authorization: Bearer invented\r\n"), "the token");
                object body = Json.Read(server.Bodies[0]);
                Check.Same("beam-machine", Json.Text(body, "machine"));
                Check.Same(true, Json.Map(body, "about")["yields"]);
                Check.List(Json.List(body, "want").Cast<string>(), "people");
                object entry = Json.List(body, "records").Cast<object>().Single();
                Check.Same("sample", Json.Text(entry, "kind"));
                Check.Same("Zoé", Json.Text(Json.Map(entry, "record"), "title"));
                object answer;
                Check.True(sender.Answers.TryDequeue(out answer), "the answer");
            }
        }

        public void ARecordStaysUntilTheServerTakesIt()
        {
            using (var server = new SmallServer { Status = "500 Broken" })
            {
                Outbox outbox;
                Sender sender = Make(server.Address, out outbox);
                Check.Throws<WebException>(() => sender.SendOne(), "500");
                Check.Same(1, Waiting);
                server.Status = "200 OK";
                server.Answer = "not json";
                Check.Throws<FormatException>(() => sender.SendOne(), "JSON");
                Check.Same(1, Waiting);
            }
        }

        public void TheTokenNeverFollowsToAnotherAddress()
        {
            using (var other = new SmallServer())
            using (var server = new SmallServer { Status = "307 Go", Extra = "Location: " + other.Address + "/ingest\r\n" })
            {
                Outbox outbox;
                Sender sender = Make(server.Address, out outbox);
                Check.Throws<WebException>(() => sender.SendOne(), "307");
                Check.Same(0, other.Heads.Count, "calls to the other address");
                Check.Same(1, Waiting);
            }
        }

        public void ARefusedRecordGoesAndTheLogSaysWhy()
        {
            using (var server = new SmallServer { Answer = "{\"ok\": true, \"refused\": [\"record 0: sample: too long\", \"record 1: x\"], \"status\": {}}" })
            {
                Outbox outbox;
                Sender sender = Make(server.Address, out outbox);
                sender.SendOne();
                Check.Same(0, Waiting);
                Check.List(log, "the server refused a record: record 0: sample: too long");
            }
        }

        public void ItGoesOnByItselfWhenTheServerComesBack()
        {
            using (var server = new SmallServer { Status = "503 Later" })
            {
                Outbox outbox;
                Sender sender = Make(server.Address, out outbox);
                sender.Start();
                For(() => log.Count > 0);
                Check.True(log[0].Contains("503"), log[0]);
                server.Status = "200 OK";
                sender.Wake();
                For(() => Waiting == 0);
                For(() => log.Count > 1);
                Check.Same("the server answers again", log[1]);
            }
        }

        public static void For(Func<bool> done)
        {
            for (int i = 0; i < 500 && !done(); i++) Thread.Sleep(20);
            Check.True(done(), "it did not happen in 10 s");
        }
    }

    public sealed class LinuxTests
    {
        const double Spare = 2e11;
        readonly List<FakeLine> lines = new List<FakeLine>();
        readonly List<string> log = new List<string>();
        readonly Linux linux;
        List<Job> jobs = new List<Job> { Fakes.Job("beam-machine-1", "Crash cases", "Ada Park", "declared", 99) };
        bool silent;
        double now = 1000;

        public LinuxTests()
        {
            linux = new Linux(() =>
            {
                lines.Add(new FakeLine { Jobs = jobs, Silent = silent });
                return lines.Last();
            }, log.Add);
        }

        void For(double seconds, Mode mode)
        {
            for (double end = now + seconds; now < end; now++) linux.Tick(now, mode, Spare);
        }

        public void ItStartsOnlyWhenJobsMayRun()
        {
            For(100, Mode.Used);
            For(100, Mode.Asking);
            Check.Same(0, lines.Count);
            For(3, Mode.Free);
            Check.Same(1, lines.Count);
            Check.Same("{\"state\":\"free\",\"max_memory\":200000000000}", lines[0].Heard[0]);
            Check.Same("Crash cases", linux.Jobs.Single().Title);
            Check.Same("declared", linux.Jobs.Single().EndKind);
            Check.Same(99.0, linux.Jobs.Single().EndHigh);
        }

        public void ItSaysEachChangeAtOnceAndElseEach5Seconds()
        {
            For(20, Mode.Free);
            Check.Same(4, lines[0].Heard.Count); // after 0, 5, 10 and 15 s
            linux.Tick(now + 0.1, Mode.Hold, Spare);
            Check.Same(5, lines[0].Heard.Count);
            Check.Same("hold", lines[0].LastState);
        }

        public void AChangeDoesNotWaitForAnAnswer()
        {
            silent = true;
            For(7, Mode.Free);
            Check.Same(1, lines[0].Heard.Count, "no second line before the first answer");
            linux.Tick(now, Mode.Hold, Spare);
            Check.Same("hold", lines[0].LastState);
        }

        public void ItEndsWhenSomebodyUsesTheComputerAndNoJobIsLeft()
        {
            For(10, Mode.Free);
            For(10, Mode.Used);
            Check.Same("used", lines[0].LastState);
            Check.Same(false, lines[0].Closed, "a job still ends");
            lines[0].Jobs = new List<Job>();
            For(10, Mode.Used);
            Check.Same(true, lines[0].Closed);
            Check.Same(false, linux.IsOpen);
            For(100, Mode.Used);
            Check.Same(1, lines.Count);
        }

        public void SilenceStartsItAgainLaterAndLater()
        {
            For(10, Mode.Free);
            lines[0].Silent = true;
            For(26, Mode.Free);
            Check.Same(true, lines[0].Killed);
            silent = true;
            For(10, Mode.Free);
            Check.Same(2, lines.Count, "after 10 s");
            For(80, Mode.Free);
            Check.Same(false, lines[1].Killed, "Linux needs time to start");
            For(5, Mode.Free);
            Check.Same(true, lines[1].Killed);
            For(15, Mode.Free);
            Check.Same(2, lines.Count, "before 20 s");
            For(6, Mode.Free);
            Check.Same(3, lines.Count, "after 20 s");
            Check.Same(1, log.Count, "lines in the log");
        }

        public void TheNoticeStaysAsLongAsAJobCanStillRun()
        {
            // agentd stops all jobs 60 s after the last line. Until then, somebody must see the notice.
            For(10, Mode.Free);
            lines[0].Ended = true;
            double heard = linux.HeardJobsAt;
            silent = true;
            while (now <= heard + 60) For(1, Mode.Free);
            Check.Same(1, linux.Jobs.Count);
            For(2, Mode.Free);
            Check.Same(0, linux.Jobs.Count);
        }

        public void AnErrorInLinuxIsNotAnAnswerAboutJobs()
        {
            For(10, Mode.Free);
            lines[0].Silent = true;
            lines[0].Answers.Enqueue("{\"error\": \"agentd does not run\"}");
            For(1, Mode.Free);
            Check.Same(1, linux.Jobs.Count, "the last known jobs");
            Check.True(log.Single().Contains("agentd does not run"), log[0]);
            lines[0].Answers.Enqueue("no json");
            lines[0].Answers.Enqueue("[]");
            lines[0].Answers.Enqueue("{\"waiting\": 1, \"jobs\": [3, null, {\"id\": 5}, {\"id\": \"beam-machine-2\"}]}");
            For(1, Mode.Free);
            Check.Same("A team job", linux.Jobs.Single().Title, "a job without a title");
        }

        public void TheThreadsOfOurJobsAreTheHighestOfTheLast20Seconds()
        {
            // At the end of one job, the other side cannot tell the load of the others for 5 s, and says 0.
            For(6, Mode.Free);
            Check.Same(96.2, linux.Threads(now));
            lines[0].Threads = 0;
            For(12, Mode.Free);
            Check.Same(96.2, linux.Threads(now));
            For(15, Mode.Free);
            Check.Same(0.0, linux.Threads(now));
        }

        public void ALostLinkForgetsTheThreadsOfOurJobsWhenTheyStop()
        {
            For(10, Mode.Free);
            lines[0].Ended = true;
            silent = true;
            double heard = linux.HeardJobsAt;
            while (now <= heard + 60) For(1, Mode.Free);
            Check.Same(96.2, linux.Threads(now));
            For(2, Mode.Free);
            Check.Same(0.0, linux.Threads(now));
        }

        public void AComputerWithoutLinuxStartsNothing()
        {
            var none = new Linux(null, log.Add);
            none.Tick(now, Mode.Free, Spare);
            Check.Same(false, none.IsOpen);
        }

        public void RealPipes()
        {
            string command = System.Reflection.Assembly.GetExecutingAssembly().Location;
            Check.True(!command.Contains(" "), "this test needs a folder without a space in its name: " + command);
            var real = new Linux(() => new ProcessLine(command + " link", log.Add), log.Add);
            SenderTests.For(() => { real.Tick(now += 0.02, Mode.Free, Spare); return real.Jobs.Count == 1; });
            Check.Same("Ada Park", real.Jobs[0].Person);
            SenderTests.For(() => { real.Tick(now += 0.02, Mode.Used, Spare); return !real.IsOpen; });
            Check.Same(0, log.Count, "complaints");
            SenderTests.For(() => { real.Tick(now += 0.02, Mode.Free, Spare); return real.Jobs.Count == 1; });
            // The fake ends by itself in this state.
            SenderTests.For(() => { real.Tick(now += 0.02, Mode.Asking, Spare); return !real.IsOpen; });
            Check.True(log.Single().Contains("it ended"), log[0]);
        }
    }
}
