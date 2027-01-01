using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

namespace Lhre.Beam
{
    /// <summary>What must outlive a restart: who used the computer, and the names of the workspace.</summary>
    public sealed class Memory
    {
        const int Recent = 5;

        readonly string file, peopleFile;
        public List<string> Recents = new List<string>(); // who claimed the computer, newest first
        public List<string> People = new List<string>();
        public double PeopleAt;
        public string LastPerson, BootId;
        public double? LastAt;

        public Memory(string folder)
        {
            file = Path.Combine(folder, "memory.json");
            peopleFile = Path.Combine(folder, "people.json");
            object kept = Read(file), people = Read(peopleFile);
            Recents = Names(kept, "recents").Take(Recent).ToList();
            LastPerson = Json.Text(kept, "last_person");
            LastAt = Json.Number(kept, "last_at");
            BootId = Json.Text(kept, "boot_id");
            People = Names(people, "people");
            PeopleAt = Json.Number(people, "at") ?? 0;
        }

        static List<string> Names(object from, string key)
        {
            return Json.List(from, key).Cast<object>().Select(n => Words.Clean(n as string, 60)).Where(n => n != "").ToList();
        }

        static object Read(string file)
        {
            try { return File.Exists(file) ? Json.Read(File.ReadAllText(file, Encoding.UTF8)) : null; }
            catch (FormatException) { return null; } // cut off by a power loss. It fills again by itself
        }

        static void Write(string file, Dictionary<string, object> value)
        {
            File.WriteAllText(file + ".new", Json.Write(value), new UTF8Encoding(false));
            File.Delete(file);
            File.Move(file + ".new", file);
        }

        public void Save()
        {
            Write(file, new Dictionary<string, object>
            {
                { "recents", Recents }, { "last_person", LastPerson }, { "last_at", LastAt }, { "boot_id", BootId }
            });
        }

        /// <summary>Two people can claim together in Slack. Then the mark says `Ada Park and Ben Ortiz`.</summary>
        public void Claimed(string person)
        {
            foreach (string name in person.Split(new[] { " and " }, StringSplitOptions.RemoveEmptyEntries).Reverse())
            {
                Recents.Remove(name);
                Recents.Insert(0, name);
            }
            Recents = Recents.Take(Recent).ToList();
            Save();
        }

        public void KnowPeople(List<string> names, double now)
        {
            People = names;
            PeopleAt = now;
            Write(peopleFile, new Dictionary<string, object> { { "people", People }, { "at", PeopleAt } });
        }
    }
}
