using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;

namespace Lhre.Beam
{
    /// <summary>Times, ends and names as an office reads them. No clock and no window.</summary>
    public static class Words
    {
        static readonly CultureInfo US = CultureInfo.GetCultureInfo("en-US");
        static readonly DateTime Epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        public static double Seconds(DateTime utc)
        {
            return (utc - Epoch).TotalSeconds;
        }

        public static DateTime Local(double at, TimeZoneInfo zone)
        {
            return TimeZoneInfo.ConvertTimeFromUtc(Epoch.AddSeconds(at), zone);
        }

        public static string Minutes(double seconds)
        {
            int minutes = (int)Math.Round(seconds / 60);
            return minutes == 1 ? "1 minute" : minutes + " minutes";
        }

        /// <summary>A countdown: 4:50.</summary>
        public static string Countdown(double left)
        {
            int seconds = (int)Math.Ceiling(Math.Max(0, left));
            return seconds / 60 + ":" + (seconds % 60).ToString("00");
        }

        /// <summary>"9:40 PM" today, "Jan 4, 6 PM" on another day.</summary>
        public static string Time(double at, double now, TimeZoneInfo zone)
        {
            DateTime time = Local(at, zone);
            string hour = time.ToString(time.Minute == 0 ? "h tt" : "h:mm tt", US);
            return time.Date == Local(now, zone).Date ? hour : time.ToString("MMM d", US) + ", " + hour;
        }

        /// <summary>When a job ends, from the `end` of its record. Empty if nobody knows.</summary>
        public static string End(string kind, double? high, double now, TimeZoneInfo zone)
        {
            if (kind == "indefinite") return "no end";
            // 1e11 is the year 5138. A time beyond what DateTime can hold must not stop the program.
            if (high == null || !(Math.Abs(high.Value) < 1e11)) return "";
            if (kind != "declared" && high <= now) return "about done";
            return (kind == "declared" ? "until " : "until about ") + Time(high.Value, now, zone);
        }

        /// <summary>"Last used by Dee Ito, yesterday until 6:10 PM".</summary>
        public static string LastUsed(string person, double at, double now, TimeZoneInfo zone)
        {
            DateTime time = Local(at, zone), today = Local(now, zone).Date;
            string day = time.Date == today ? "today" : time.Date == today.AddDays(-1) ? "yesterday" : "on " + time.ToString("MMM d", US);
            return "Last used " + (person == null ? "" : "by " + person + ", ") + day + " until " + time.ToString("h:mm tt", US);
        }

        /// <summary>8 AM of the next day. At 2 AM, people still call it the day before.</summary>
        public static double Tomorrow(double now, TimeZoneInfo zone)
        {
            DateTime morning = Local(now, zone).AddHours(-4).Date.AddDays(1).AddHours(8);
            return Seconds(TimeZoneInfo.ConvertTimeToUtc(morning, zone));
        }

        /// <summary>One line of plain text. Titles and names come from other people: a line break, a control
        /// sign or a mark that turns the direction of writing could change what a screen says.</summary>
        public static string Clean(string text, int longest)
        {
            var clean = new StringBuilder();
            text = text ?? "";
            for (int i = 0; i < text.Length && clean.Length < longest; i++)
            {
                char c = text[i];
                UnicodeCategory kind = char.GetUnicodeCategory(c);
                if (char.IsWhiteSpace(c) || kind == UnicodeCategory.Control)
                {
                    if (clean.Length > 0 && clean[clean.Length - 1] != ' ') clean.Append(' ');
                }
                // Half of a pair is not text, and Windows throws on it.
                else if (char.IsSurrogatePair(text, i) && i + 1 < text.Length) clean.Append(c).Append(text[++i]);
                else if (kind != UnicodeCategory.Format && kind != UnicodeCategory.Surrogate) clean.Append(c);
            }
            return clean.ToString().Trim();
        }

        static string Plain(string text)
        {
            var plain = new StringBuilder();
            foreach (char c in text.Normalize(NormalizationForm.FormD))
                if (char.GetUnicodeCategory(c) != UnicodeCategory.NonSpacingMark) plain.Append(char.ToLowerInvariant(c));
            return plain.ToString();
        }

        /// <summary>The names that fit what somebody typed. First those where a word starts with it.</summary>
        public static List<string> Find(IEnumerable<string> names, string typed, int most)
        {
            string[] words = Plain(Clean(typed, 60)).Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
            var found = new List<KeyValuePair<int, string>>();
            foreach (string name in names)
            {
                string plain = Plain(name);
                if (!words.All(plain.Contains)) continue;
                int rank = words.Length > 0 && plain.StartsWith(words[0]) ? 0 : words.All(w => (" " + plain).Contains(" " + w)) ? 1 : 2;
                found.Add(new KeyValuePair<int, string>(rank, name));
            }
            return found.OrderBy(f => f.Key).ThenBy(f => f.Value, StringComparer.CurrentCultureIgnoreCase)
                .Select(f => f.Value).Distinct().Take(most).ToList();
        }
    }
}
