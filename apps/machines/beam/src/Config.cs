using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;

namespace Lhre.Beam
{
    /// <summary>`beam.conf`: lines of `name = value`. beam.conf.example says what each one means.</summary>
    public sealed class Config
    {
        public string Name = "beam-machine", Role, Server, Token, Board, Link;
        public bool WatchOnly = true;
        public double MaxMemoryGb = 220, QuietMinutes = 30, AskMinutes = 5;
        public List<string> NeverCounts = new List<string>();

        /// <summary>Throws FormatException with the line that is wrong.</summary>
        public static Config Read(IEnumerable<string> lines)
        {
            var config = new Config();
            foreach (string line in lines)
            {
                string text = line.Trim();
                if (text == "" || text[0] == '#') continue;
                int sign = text.IndexOf('=');
                if (sign < 0) throw new FormatException("beam.conf: this line has no `=`: " + text);
                string key = text.Substring(0, sign).Trim(), value = text.Substring(sign + 1).Trim();
                if (value == "") continue;
                switch (key)
                {
                    case "name": config.Name = value; break;
                    case "role": config.Role = value; break;
                    case "server": config.Server = Address(key, value); break;
                    case "token": config.Token = value; break;
                    case "board": config.Board = Address(key, value).TrimEnd('/'); break;
                    case "link": config.Link = value; break;
                    case "watch_only":
                        if (value != "true" && value != "false") throw new FormatException("beam.conf: watch_only is true or false, not " + value);
                        config.WatchOnly = value == "true";
                        break;
                    case "never_counts": config.NeverCounts = value.Split(',').Select(n => n.Trim()).Where(n => n != "").ToList(); break;
                    case "max_memory_gb": config.MaxMemoryGb = Number(key, value); break;
                    case "quiet_minutes": config.QuietMinutes = Number(key, value); break;
                    case "ask_minutes": config.AskMinutes = Number(key, value); break;
                    default: throw new FormatException("beam.conf: unknown name " + key);
                }
            }
            if (config.Server != null && config.Token == null) throw new FormatException("beam.conf: a server needs a token");
            return config;
        }

        // The board opens in the browser with one click. So it must be an address, and never a program.
        static string Address(string key, string value)
        {
            Uri address;
            if (!Uri.TryCreate(value, UriKind.Absolute, out address) || (address.Scheme != "http" && address.Scheme != "https"))
                throw new FormatException("beam.conf: " + key + " is not a web address: " + value);
            return value;
        }

        static double Number(string key, string value)
        {
            double number;
            if (!double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out number) || !(number > 0) || number > 1e6)
                throw new FormatException("beam.conf: " + key + " is not a number above 0: " + value);
            return number;
        }
    }

    /// <summary>A text file with times. It keeps one old file, so that it never fills the disk.</summary>
    public sealed class Log
    {
        const long Longest = 5000000;
        readonly string file;
        readonly object one = new object();

        public Log(string file)
        {
            this.file = file;
        }

        public void Write(string text)
        {
            lock (one)
                try
                {
                    var info = new FileInfo(file);
                    if (info.Exists && info.Length > Longest)
                    {
                        File.Delete(file + ".old");
                        File.Move(file, file + ".old");
                    }
                    File.AppendAllText(file, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  " + text + "\r\n");
                }
                catch (IOException) { } // Somebody holds the file open, or the disk is full. There is no other place to say it.
        }
    }
}
