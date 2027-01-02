using System;
using System.Collections.Generic;
using System.Linq;

namespace Lhre.Beam
{
    /// <summary>Whether programs of other people use the computer, and which one. CONTRACT.md has the rule:
    /// one program of the person at the screen for 10 minutes, or all together, or the graphics card, or work in
    /// Linux that is not ours.
    /// When it is not clear, it decides for the person, because our jobs can wait.</summary>
    public sealed class Use
    {
        public const double OneProgram = 0.8, Together = 4, Graphics = 10; // threads, threads, percent
        const double InLinux = 1, MostInLinux = 2; // threads
        const double Overhead = 0.1; // of our jobs. The virtual machine works for them too. Nobody measured it yet
        const int Long = 60, Minute = 6; // readings, one each 10 s

        sealed class Reading
        {
            public double Linux; // threads that are not of our jobs
            public Dictionary<string, double> Threads = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
            public Dictionary<string, double> AtScreen = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
            public Dictionary<string, double> Graphics = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        }

        readonly HashSet<string> never;
        readonly Queue<Reading> readings = new Queue<Reading>();

        /// <summary>The program that counts as use now, or null.</summary>
        public string Program { get; private set; }

        /// <summary>The same in words, for the log, or null.</summary>
        public string Why { get; private set; }

        /// <summary>All programs that count, in threads, mean of the last minute.</summary>
        public double Threads { get; private set; }

        /// <summary>The program with the most threads in the last minute, and what it had.</summary>
        public string Most { get; private set; }

        /// <summary>`never` has the names of programs that do not count, for example a sync program.</summary>
        public Use(IEnumerable<string> never)
        {
            this.never = new HashSet<string>(never, StringComparer.OrdinalIgnoreCase);
            Most = "nothing";
        }

        /// <summary>Call it with each reading of the load, one each 10 s. `ours` is how many threads our jobs in Linux
        /// have. Null: nobody knows, so the work in Linux never counts.</summary>
        public void Add(Load load, double? ours)
        {
            var reading = new Reading();
            // A peak counts as 2 threads at most. Our jobs make such peaks too, before the link names them.
            if (ours != null) reading.Linux = Math.Max(0, Math.Min(MostInLinux, load.Linux - ours.Value * (1 + Overhead)));
            foreach (Program program in load.Programs)
            {
                if (Load.IsOurs(program) || Load.IsLinux(program) || Load.IsWindows(program) || never.Contains(program.Name)) continue;
                // All processes of one name together, because a solver can start one for each core.
                Plus(reading.Threads, program.Name, program.Threads);
                if (program.Session != 0) Plus(reading.AtScreen, program.Name, program.Threads);
                Plus(reading.Graphics, program.Name, program.Gpu);
            }
            readings.Enqueue(reading);
            if (readings.Count > Long) readings.Dequeue();

            List<Reading> minute = readings.Skip(readings.Count - Minute).ToList();
            KeyValuePair<string, double> most = Highest(minute, r => r.Threads, minute.Count, double.MaxValue);
            KeyValuePair<string, double> graphics = Highest(minute, r => r.Graphics, minute.Count, double.MaxValue);
            // One reading counts as one thread at most. So a short peak is not 10 minutes of work, and a
            // solver that waits for its disk now and then still is.
            KeyValuePair<string, double> steady = Highest(readings, r => r.AtScreen, Long, 1);
            Threads = minute.Average(r => r.Threads.Values.Sum());
            Most = most.Key == null ? "nothing" : most.Key + " with " + most.Value.ToString("0.0");

            Program = Why = null;
            // The small number is for the sum of 60 rounded numbers.
            if (steady.Key != null && steady.Value >= OneProgram - 1e-9)
            {
                Program = steady.Key;
                Why = Program + " kept a thread busy for 10 minutes";
            }
            else if (readings.Sum(r => r.Linux) / Long > InLinux + 1e-9)
            {
                Program = "Linux";
                Why = "somebody works in Linux for 10 minutes, with " + minute.Average(r => r.Linux).ToString("0.0") + " threads or more besides our jobs";
            }
            else if (Threads > Together)
            {
                Program = most.Key;
                Why = "other programs have " + Threads.ToString("0.0") + " threads, most of them " + Most;
            }
            else if (graphics.Key != null && graphics.Value > Graphics)
            {
                Program = graphics.Key;
                Why = Program + " uses " + graphics.Value.ToString("0") + "% of the graphics card";
            }
        }

        static void Plus(Dictionary<string, double> sums, string name, double value)
        {
            if (value <= 0) return;
            double before;
            sums.TryGetValue(name, out before);
            sums[name] = before + value;
        }

        /// <summary>The name with the highest mean over `count` readings.</summary>
        static KeyValuePair<string, double> Highest(IEnumerable<Reading> readings, Func<Reading, Dictionary<string, double>> which, int count, double most)
        {
            var sums = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
            foreach (Reading reading in readings)
                foreach (KeyValuePair<string, double> program in which(reading)) Plus(sums, program.Key, Math.Min(most, program.Value) / count);
            return sums.OrderByDescending(s => s.Value).FirstOrDefault();
        }
    }
}
