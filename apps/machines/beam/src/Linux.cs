using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;

namespace Lhre.Beam
{
    /// <summary>One open connection to `beam_link`: lines out, lines in.</summary>
    public interface ILine
    {
        void Write(string line);
        string Read();     // the next line that came, or null
        bool Ended { get; }
        void Close();      // lets it end by itself, and ends it after 10 s
        void Kill();
    }

    /// <summary>The Linux environment with our jobs: says who has the computer, and hears what runs.
    /// It starts Linux only when jobs may run, and lets it go when the last job is gone.</summary>
    public sealed class Linux
    {
        const double Again = 5;        // seconds between two lines
        const double FirstAnswer = 90; // Linux has to start first
        const double NextAnswer = 20;
        const double JobsHold = 60;    // agentd stops all jobs after this time without a line
        const double LongestWait = 300;
        const double ThreadsHold = 20;

        readonly Func<ILine> open;
        readonly Action<string> log;
        ILine line;
        double heardAt, saidAt, retryAt, wait;
        bool answered, complained;
        int pending; // lines without an answer yet
        Mode saidMode;

        readonly Queue<KeyValuePair<double, double>> threads = new Queue<KeyValuePair<double, double>>(); // time, threads

        public List<Job> Jobs { get; private set; }
        public int Waiting { get; private set; }
        public double HeardJobsAt { get; private set; } // the last answer that named the jobs

        /// <summary>`open` is null if the computer has no Linux environment for us.</summary>
        public Linux(Func<ILine> open, Action<string> log)
        {
            this.open = open;
            this.log = log;
            Jobs = new List<Job>();
        }

        public bool IsOpen { get { return line != null; } }

        /// <summary>The busy threads of our jobs. It is the highest of the last answers, because an answer says 0 when
        /// a job ended just before it, and because the load of Windows comes from a slightly different time.</summary>
        public double Threads(double now)
        {
            while (threads.Count > (Jobs.Count > 0 ? 1 : 0) && now - threads.Peek().Key > ThreadsHold) threads.Dequeue();
            return threads.Select(t => t.Value).DefaultIfEmpty(0).Max();
        }

        public void Tick(double now, Mode mode, double maxMemory)
        {
            bool mayRun = mode == Mode.Free || mode == Mode.Hold;
            if (line == null && mayRun && open != null && now >= retryAt) Open(now);
            if (line != null) Hear(now);
            if (line != null && !mayRun && Jobs.Count == 0 && answered && pending == 0 && saidMode == mode)
            {
                // It answered to this state, and no job is left.
                line.Close();
                line = null;
            }
            if (line != null && (saidAt == 0 || mode != saidMode || (now - saidAt >= Again && pending == 0))) Say(now, mode, maxMemory);
            if (Jobs.Count > 0 && now - HeardJobsAt > JobsHold) Jobs = new List<Job>();
        }

        void Open(double now)
        {
            try { line = open(); }
            catch (Exception error)
            {
                if (!(error is System.ComponentModel.Win32Exception || error is IOException)) throw;
                Lost(now, error.Message);
                return;
            }
            heardAt = now;
            saidAt = 0;
            answered = false;
            pending = 0;
        }

        void Say(double now, Mode mode, double maxMemory)
        {
            saidAt = now;
            saidMode = mode;
            pending++;
            try
            {
                line.Write(Json.Write(new Dictionary<string, object> { { "state", mode.ToString().ToLowerInvariant() }, { "max_memory", Math.Round(maxMemory) } }));
            }
            catch (IOException) { Lost(now, "it ended"); }
        }

        void Hear(double now)
        {
            for (string text; (text = line.Read()) != null;)
            {
                heardAt = now;
                answered = true;
                pending = Math.Max(0, pending - 1);
                object answer = null;
                try { answer = Json.Read(text); }
                catch (FormatException) { }
                if (Json.Number(answer, "waiting") == null)
                {
                    Complain("it says " + Words.Clean(Json.Text(answer, "error") ?? text, 200));
                    continue;
                }
                Jobs = Json.List(answer, "jobs").Cast<object>().Select(ReadJob).Where(j => j.Id != "").ToList();
                Waiting = (int)Math.Min(1e6, Json.Number(answer, "waiting").Value);
                HeardJobsAt = now;
                threads.Enqueue(new KeyValuePair<double, double>(now, Json.Number(answer, "threads") ?? 0));
                wait = 0;
                if (complained) log("Linux: it works again");
                complained = false;
            }
            if (line.Ended) Lost(now, "it ended");
            else if (now - heardAt > (answered ? NextAnswer : FirstAnswer) && pending > 0) Lost(now, "it does not answer");
        }

        static Job ReadJob(object job)
        {
            Dictionary<string, object> end = Json.Map(job, "end");
            string title = Words.Clean(Json.Text(job, "title"), 200);
            return new Job
            {
                Id = Words.Clean(Json.Text(job, "id"), 60), Title = title == "" ? "A team job" : title,
                Person = Words.Clean(Json.Text(job, "person"), 60), EndKind = Json.Text(end, "kind"), EndHigh = Json.Number(end, "high")
            };
        }

        void Lost(double now, string why)
        {
            if (line != null) line.Kill();
            line = null;
            wait = Math.Min(Math.Max(10, 2 * wait), LongestWait);
            retryAt = now + wait;
            Complain(why);
        }

        void Complain(string why)
        {
            if (!complained) log("Linux: " + why + ". The program goes on and tries it again later");
            complained = true;
        }
    }

    /// <summary>The real connection: the command of the config, for example `wsl.exe`.</summary>
    public sealed class ProcessLine : ILine
    {
        const int LongestLine = 1 << 20;

        readonly Process process;
        readonly ConcurrentQueue<string> lines = new ConcurrentQueue<string>();
        volatile bool ended;

        public ProcessLine(string command, Action<string> log)
        {
            // The command comes only from the config on this computer, never from the server or from a job.
            string program = command.Split(' ')[0];
            process = Process.Start(new ProcessStartInfo(program, command.Substring(program.Length).Trim())
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true,
                RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8
            });
            new Thread(ReadAll) { IsBackground = true, Name = "linux" }.Start();
            int errors = 0;
            process.ErrorDataReceived += (sender, text) =>
            {
                // wsl.exe writes its own errors with 2 bytes for each letter.
                string clean = Words.Clean((text.Data ?? "").Replace("\0", ""), 200);
                if (clean != "" && errors++ < 3) log("Linux: " + clean);
            };
            process.BeginErrorReadLine();
        }

        void ReadAll()
        {
            var line = new StringBuilder();
            var part = new char[4096];
            try
            {
                for (int read; (read = process.StandardOutput.Read(part, 0, part.Length)) > 0;)
                    for (int i = 0; i < read; i++)
                    {
                        if (part[i] != '\n') line.Append(part[i]);
                        else
                        {
                            lines.Enqueue(line.ToString());
                            line.Clear();
                        }
                        if (line.Length > LongestLine) return;
                    }
            }
            catch (IOException) { } // the same as the end
            finally { ended = true; }
        }

        public void Write(string line)
        {
            // Not through the writer of .NET, because it takes the letters of the console, which can be any.
            byte[] bytes = Encoding.UTF8.GetBytes(line + "\n");
            process.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
            process.StandardInput.BaseStream.Flush();
        }

        public string Read()
        {
            string line;
            return lines.TryDequeue(out line) ? line : null;
        }

        public bool Ended { get { return ended; } }

        public void Close()
        {
            try { process.StandardInput.Close(); }
            catch (IOException) { } // it ended first
            new Thread(() =>
            {
                if (!process.WaitForExit(10000)) Kill();
                process.Dispose();
            }) { IsBackground = true }.Start();
        }

        public void Kill()
        {
            try { process.Kill(); }
            catch (InvalidOperationException) { } // it ended first
            catch (System.ComponentModel.Win32Exception) { } // it ends now
        }
    }
}
