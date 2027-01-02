using System;
using System.Collections.Generic;
using System.Linq;

namespace Lhre.Beam
{
    using Map = Dictionary<string, object>;

    /// <summary>A job of ours, as the Linux environment names it.</summary>
    public sealed class Job
    {
        public string Id, Title, Person, EndKind;
        public double? EndHigh;
    }

    /// <summary>The records of CONTRACT.md that go to the server.</summary>
    public static class Records
    {
        const int MostGroups = 20, MostProcesses = 12;

        /// <summary>The load. `oursIsOn` is true while our Linux environment is on. Else, the load of Linux
        /// belongs to the work of somebody else there.</summary>
        public static Map Sample(string machine, string boot, double now, double? idleFor, Load load, bool oursIsOn, List<Job> jobs)
        {
            double linux = load.Linux;
            double people = load.OtherPrograms.Where(IsPeople).Sum(p => p.Threads);
            // Programs count by themselves, and Windows counts the idle time. The two differ a little.
            double busy = Math.Max(load.Busy, linux + people);
            double memoryLinux = load.MemoryLinux, memoryPeople = load.OtherPrograms.Where(IsPeople).Sum(p => p.Memory);
            double used = Math.Max(load.MemoryUsed, memoryLinux + memoryPeople);
            return new Map
            {
                { "schema", 1 }, { "kind", "sample" }, { "machine", machine }, { "at", At(now) }, { "boot_id", boot }, { "interval", 10 },
                { "cpu", new Map
                    {
                        { "threads", load.Threads }, { "busy", Round(busy) },
                        { "by_owner", Owners(linux, people, busy, oursIsOn) },
                        // The Linux environment gives one number for all its jobs.
                        { "by_job", oursIsOn && jobs.Count == 1 ? new Map { { jobs[0].Id, Round(linux) } } : new Map() },
                        { "pressure", null }, { "load1", null }
                    } },
                { "memory", new Map { { "total", load.MemoryTotal }, { "used", used }, { "by_owner", Owners(memoryLinux, memoryPeople, used, oursIsOn) } } },
                { "gpu", load.Cards.Select(c => new Map
                    {
                        { "name", c.Name }, { "util", c.Util == null ? (object)null : Math.Round(c.Util.Value) }, { "mem_used", c.Used }, { "mem_total", c.Total }, { "temp", c.Temp }
                    }).ToArray() },
                { "disks", load.Disks.Select(d => new Map { { "mount", d.Mount }, { "total", d.Total }, { "used", d.Used }, { "device", d.Mount } }).ToArray() },
                { "temps", new Map { { "cpu", null }, { "gpu", load.Cards.Max(c => c.Temp) } } },
                { "missing", Missing(load.Cards) },
                { "power", null },
                { "idle_for", idleFor == null ? (object)null : Math.Round(Math.Max(0, idleFor.Value), 1) }
            };
        }

        /// <summary>Why a value is null, in words for a person.</summary>
        static Map Missing(List<GraphicsCard> cards)
        {
            // Windows has no call for it, and each program that shows it brings a driver of its own.
            var missing = new Map { { "temps.cpu", "Windows does not give it" } };
            foreach (string value in new[] { "util", "mem_used", "temp" })
            {
                GraphicsCard without = cards.FirstOrDefault(c => c.Missing.ContainsKey(value));
                if (without != null) missing["gpu." + value] = (cards.Count > 1 ? without.Name + ": " : "") + without.Missing[value];
            }
            return missing;
        }

        static Map Owners(double linux, double people, double all, bool oursIsOn)
        {
            return new Map
            {
                { "filed", Round(oursIsOn ? linux : 0) }, { "ci", 0 }, { "unfiled", Round(people + (oursIsOn ? 0 : linux)) },
                { "system", Round(all - linux - people) }
            };
        }

        /// <summary>Not the work that Windows gives itself. Work that somebody started over ssh is work of a person.</summary>
        static bool IsPeople(Program program)
        {
            return !Load.IsWindows(program);
        }

        /// <summary>What runs now, one group for each name of a program. Never a command, a folder or a title
        /// of a window: everybody on the team reads this, and the people at this computer did not ask for it.</summary>
        public static Map Work(string machine, double now, Load load, bool oursIsOn, List<Job> jobs)
        {
            var groups = new List<Map>();
            foreach (var group in load.Programs.Where(p => !Load.IsOurs(p)).GroupBy(p => Load.IsLinux(p) ? "" : "program:" + p.Name))
            {
                bool linux = group.Key == "", ours = linux && oursIsOn;
                double cpu = group.Sum(p => p.Threads), memory = group.Sum(p => p.Memory);
                if (cpu < 0.05 && memory < 1e9) continue;
                Job job = ours && jobs.Count == 1 ? jobs[0] : null;
                groups.Add(new Map
                {
                    { "key", job != null ? "job:" + job.Id : linux ? "service:linux" : group.Key },
                    { "owner", ours ? "filed" : linux || IsPeople(group.First()) ? "unfiled" : "system" },
                    { "job", job == null ? null : job.Id },
                    { "title", job != null ? job.Title : linux ? "Linux environment" : group.First().Name },
                    { "cpu", Round(cpu) }, { "memory", memory }, { "cpu_seconds", Math.Round(group.Sum(p => p.Total)) },
                    { "started_at", group.Min(p => Started(p)) },
                    { "nice", null }, { "folder", null }, { "login", null }, { "container", null },
                    { "processes", group.OrderByDescending(p => p.Threads).Take(MostProcesses).Select(p => new Map
                        {
                            { "pid", p.Id }, { "command", p.Name }, { "cpu", Round(p.Threads) }, { "memory", p.Memory },
                            { "started_at", Started(p) }, { "user", null }
                        }).ToArray() }
                });
            }
            return new Map
            {
                { "schema", 1 }, { "kind", "work" }, { "machine", machine }, { "at", At(now) },
                { "groups", groups.OrderByDescending(g => (double)g["cpu"]).Take(MostGroups).ToArray() }
            };
        }

        public static Map MarkRecord(string machine, Mark mark)
        {
            return new Map
            {
                { "schema", 1 }, { "machine", machine }, { "state", mark.State }, { "person", mark.Person }, { "reason", mark.Reason },
                { "from_at", mark.FromAt }, { "until_at", mark.UntilAt }, { "until_kind", mark.UntilKind }, { "job", mark.Job }, { "via", mark.Via }
            };
        }

        public static Map Event(string machine, double now, string kind, string text)
        {
            return new Map { { "schema", 1 }, { "machine", machine }, { "at", At(now) }, { "kind", kind }, { "text", text } };
        }

        /// <summary>The mark of our machine in the answer of the server, or null.</summary>
        public static Mark MarkFrom(object answer, string machine)
        {
            foreach (object found in Json.List(Json.Map(answer, "status"), "machines"))
            {
                Map mark = Json.Map(found, "mark");
                if (Json.Text(found, "name") != machine || Json.Text(mark, "state") == null) continue;
                string person = Words.Clean(Json.Text(mark, "person"), 60), reason = Words.Clean(Json.Text(mark, "reason"), 200);
                return new Mark
                {
                    State = Json.Text(mark, "state"), Person = person == "" ? null : person, Reason = reason == "" ? null : reason,
                    FromAt = Json.Number(mark, "from_at") ?? 0, UntilAt = Json.Number(mark, "until_at"),
                    UntilKind = Json.Text(mark, "until_kind"), Job = Json.Text(mark, "job"), Via = Json.Text(mark, "via")
                };
            }
            return null;
        }

        /// <summary>The names in `people` of the answer, or null if the answer has none.</summary>
        public static List<string> PeopleFrom(object answer)
        {
            List<string> names = Json.List(answer, "people").Cast<object>()
                .Select(p => Words.Clean(Json.Text(p, "name"), 60)).Where(n => n != "").Distinct().ToList();
            return names.Count == 0 ? null : names;
        }

        static double At(double now)
        {
            return Math.Round(now, 1);
        }

        static double Round(double value)
        {
            return Math.Round(value, 2);
        }

        static double Started(Program program)
        {
            return Math.Round(Words.Seconds(DateTime.FromFileTimeUtc(program.Created)));
        }
    }
}
