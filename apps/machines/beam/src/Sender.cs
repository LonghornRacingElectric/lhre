using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Text;
using System.Threading;

namespace Lhre.Beam
{
    /// <summary>Sends the outbox to the server, in a thread of its own, because a server that does not answer
    /// must never stop the screens. The answers wait in `Answers`.</summary>
    public sealed class Sender
    {
        const int LongestWait = 60; // seconds. A claim in Slack comes with an answer, so it must not wait longer
        const int LargestAnswer = 16 << 20;

        public readonly ConcurrentQueue<object> Answers = new ConcurrentQueue<object>();
        public volatile bool WantPeople;

        readonly Uri server;
        readonly string token, machine, about;
        readonly Outbox outbox;
        readonly Action<string> log;
        readonly AutoResetEvent wake = new AutoResetEvent(false);
        DateTime refusedAt;

        public Sender(string server, string token, string machine, Dictionary<string, object> about, Outbox outbox, Action<string> log)
        {
            this.server = new Uri(new Uri(server), "/ingest");
            this.token = token;
            this.machine = machine;
            this.about = Json.Write(about);
            this.outbox = outbox;
            this.log = log;
        }

        public void Start()
        {
            new Thread(Run) { IsBackground = true, Name = "sender" }.Start();
        }

        /// <summary>A new record waits. Send it now.</summary>
        public void Wake()
        {
            wake.Set();
        }

        void Run()
        {
            int wait = 0;
            while (true)
            {
                try
                {
                    while (SendOne()) { }
                    if (wait > 0) log("the server answers again");
                    wait = 0;
                }
                catch (Exception error)
                {
                    if (!(error is WebException || error is IOException || error is FormatException || error is UnauthorizedAccessException)) throw;
                    if (wait == 0) log("cannot send, and keep all records until it works: " + Reason(error));
                    wait = Math.Min(Math.Max(2 * wait, 10), LongestWait);
                }
                wake.WaitOne(wait > 0 ? wait * 1000 : Timeout.Infinite);
            }
        }

        static string Reason(Exception error)
        {
            var web = error as WebException;
            if (web == null || web.Response == null) return error.Message;
            using (var reader = new StreamReader(web.Response.GetResponseStream()))
            {
                var text = new char[300];
                return error.Message + " " + Words.Clean(new string(text, 0, reader.Read(text, 0, text.Length)), 300);
            }
        }

        /// <summary>Send one batch. False when nothing waits.</summary>
        public bool SendOne()
        {
            List<string> entries;
            List<FileInfo> files = outbox.Next(out entries);
            if (files.Count == 0) return false;
            string body = "{\"machine\":" + Json.Write(machine) + ",\"about\":" + about + (WantPeople ? ",\"want\":[\"people\"]" : "") +
                ",\"records\":[" + string.Join(",", entries) + "]}";
            object answer = Json.Read(Post(body));
            foreach (object reason in Json.List(answer, "refused"))
            {
                // With a wrong clock it refuses each record, and that would fill the log.
                if (DateTime.UtcNow - refusedAt < TimeSpan.FromMinutes(5)) break;
                log("the server refused a record: " + Words.Clean(reason as string, 300));
                refusedAt = DateTime.UtcNow;
            }
            foreach (FileInfo file in files) file.Delete(); // also the refused ones, because it would refuse them again
            Answers.Enqueue(answer);
            return true;
        }

        string Post(string body)
        {
            var packed = new MemoryStream();
            using (var zip = new GZipStream(packed, CompressionLevel.Fastest, true))
            {
                byte[] bytes = Encoding.UTF8.GetBytes(body);
                zip.Write(bytes, 0, bytes.Length);
            }
            var request = (HttpWebRequest)WebRequest.Create(server);
            request.Method = "POST";
            request.ContentType = "application/json";
            request.Headers["Content-Encoding"] = "gzip";
            request.Headers["Authorization"] = "Bearer " + token;
            request.AllowAutoRedirect = false; // it would give the token to another server
            request.Proxy = null;
            request.ServicePoint.Expect100Continue = false;
            request.Timeout = request.ReadWriteTimeout = 30000;
            request.ContentLength = packed.Length;
            using (Stream stream = request.GetRequestStream()) packed.WriteTo(stream);
            using (var answer = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(answer.GetResponseStream(), Encoding.UTF8))
            {
                if (answer.StatusCode != HttpStatusCode.OK) throw new WebException("the server answers " + (int)answer.StatusCode);
                var text = new StringBuilder();
                var part = new char[1 << 15];
                for (int read; (read = reader.Read(part, 0, part.Length)) > 0;)
                {
                    text.Append(part, 0, read);
                    if (text.Length > LargestAnswer) throw new IOException("the answer of the server is too long");
                }
                return text.ToString();
            }
        }
    }
}
