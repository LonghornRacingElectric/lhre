using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;

namespace Lhre.Beam
{
    /// <summary>The records that wait for the server: one file each, as in `lhre_machines/push.py`. So nothing
    /// is lost while the server is down or the computer restarts.</summary>
    public sealed class Outbox
    {
        const long Batch = 1000000; // bytes of records in one call
        const int MostInBatch = 500;

        readonly string folder;
        readonly long limit;
        int number;

        /// <summary>`limit` is for load and work, in bytes. Marks and events always stay.</summary>
        public Outbox(string folder, long limit)
        {
            this.folder = folder;
            this.limit = limit;
            Directory.CreateDirectory(folder);
        }

        public void Add(string kind, double at, Dictionary<string, object> record)
        {
            // The number keeps the order of two records of the same time. It starts again with the program.
            string name = at.ToString("0000000000.000", CultureInfo.InvariantCulture) + "-" + (number++ % 1000000).ToString("000000") + "-" + kind + ".json";
            string half = Path.Combine(folder, name + ".new"), whole = Path.Combine(folder, name);
            File.WriteAllText(half, Json.Write(record), new UTF8Encoding(false));
            File.Move(half, whole);
        }

        static string Kind(FileInfo file)
        {
            return Path.GetFileNameWithoutExtension(file.Name).Split('-').Last();
        }

        List<FileInfo> Waiting()
        {
            return new DirectoryInfo(folder).GetFiles("*.json").OrderBy(f => f.Name, StringComparer.Ordinal).ToList();
        }

        void Trim(List<FileInfo> waiting)
        {
            long held = 0;
            foreach (FileInfo file in waiting.Where(f => Kind(f) == "sample" || Kind(f) == "work").Reverse().ToList())
            {
                held += file.Length;
                if (held <= limit) continue;
                file.Delete();
                waiting.Remove(file);
            }
        }

        /// <summary>The next files for one call, oldest first, and their entries as JSON.</summary>
        public List<FileInfo> Next(out List<string> entries)
        {
            List<FileInfo> waiting = Waiting(), files = new List<FileInfo>();
            Trim(waiting);
            entries = new List<string>();
            long size = 0;
            foreach (FileInfo file in waiting)
            {
                string text = File.ReadAllText(file.FullName, Encoding.UTF8);
                try { Json.Read(text); }
                catch (FormatException)
                {
                    // A power cut can leave an empty file. In a batch it would stop all others for ever.
                    file.Delete();
                    continue;
                }
                if (files.Count > 0 && (size + text.Length > Batch || files.Count >= MostInBatch)) break;
                size += text.Length;
                files.Add(file);
                entries.Add("{\"kind\":" + Json.Write(Kind(file)) + ",\"record\":" + text + "}");
            }
            return files;
        }
    }
}
