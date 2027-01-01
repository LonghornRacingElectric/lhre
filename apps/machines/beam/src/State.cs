using System;
using System.Collections.Generic;

namespace Lhre.Beam
{
    public enum Mode { Used, Asking, Free, Hold }

    /// <summary>What somebody declared about the computer: the record `mark` of CONTRACT.md.</summary>
    public sealed class Mark
    {
        public string State = "open", Person, Reason, UntilKind, Job, Via;
        public double FromAt;
        public double? UntilAt;

        public bool Claimed { get { return State == "reserved"; } }

        /// <summary>The mark itself says how long it holds, so nobody is asked before that.</summary>
        public bool Keeps
        {
            get { return State == "closed" || (Claimed && UntilKind == "declared" && UntilAt != null); }
        }
    }

    /// <summary>What the computer saw since the last call of Tick.</summary>
    public struct Seen
    {
        public double Now, LastInput;
        public string Work; // the program that counts as use now, in words (Use.Why), or null
        public bool JobsRun;
        public bool Echo;   // an input now comes from our own notice, not from a person
    }

    /// <summary>Who has the computer. CONTRACT.md, "A computer that people sit at", has the rules.
    /// It knows no window, no clock and no Windows call, so that a test can drive it.</summary>
    public sealed class State
    {
        public const double HoldFor = 5 * 60;
        const double FirstTouch = 30;    // moving the mouse and looking around is still one bump
        const double DoneQuiet = 60;
        const double DoneHolds = 5 * 60; // who is still here after that did not leave
        const double BumpQuiet = 10;     // the hand that clicked "I only bumped the mouse" still moves

        public readonly double QuietFor, AskFor;
        public Mode Mode { get; private set; }
        public Mark Mark { get; private set; }
        public string Why { get; private set; }
        public double Since { get; private set; }
        public double LastInput { get; private set; }

        double load, claimed, done, bumped;
        List<Mark> said = new List<Mark>();

        public State(double quietFor, double askFor, double now, double lastInput)
        {
            QuietFor = quietFor;
            AskFor = askFor;
            Mark = new Mark();
            LastInput = lastInput;
            // Nobody knows what ran before this start, so the start counts as use.
            load = now;
            Go(Mode.Used, now, "the program started");
        }

        /// <summary>Seconds until the countdown or the hold ends.</summary>
        public double Left(double now)
        {
            return Math.Max(0, Since + (Mode == Mode.Asking ? AskFor : HoldFor) - now);
        }

        /// <summary>The marks that changed here since the last call. They go to the server.</summary>
        public List<Mark> TakeSaid()
        {
            List<Mark> taken = said;
            said = new List<Mark>();
            return taken;
        }

        public void Tick(Seen s)
        {
            bool touched = s.LastInput != LastInput && !s.Echo;
            LastInput = s.LastInput;
            bool loaded = s.Work != null;
            if (loaded) load = s.Now;
            if (Mark.UntilKind == "declared" && Mark.UntilAt != null && Mark.UntilAt <= s.Now)
                Mark = new Mark { FromAt = Math.Max(Mark.FromAt, Mark.UntilAt.Value) };
            double use = Math.Max(LastInput, load);

            switch (Mode)
            {
                case Mode.Used:
                    if (Mark.Keeps) break;
                    if (done > 0 && use > done + DoneHolds) done = 0;
                    if (done > 0)
                    {
                        if (s.Now - Math.Max(use, done) >= DoneQuiet) Go(Mode.Free, s.Now, "somebody said that they are done");
                    }
                    else if (s.Now - Math.Max(use, claimed) >= QuietFor)
                        Go(Mode.Asking, s.Now, "no input, no work of other programs and no new claim for " + Words.Minutes(QuietFor));
                    break;
                case Mode.Asking:
                    if (touched) Go(Mode.Used, s.Now, "somebody answered with the mouse or a key");
                    else if (loaded) Go(Mode.Used, s.Now, s.Work);
                    else if (s.Now - Since >= AskFor)
                    {
                        if (Mark.Claimed)
                            Say(s.Now, new Mark { Via = "timeout", Reason = "nobody used it for " + Words.Minutes(QuietFor) + " and nobody answered" });
                        Go(Mode.Free, s.Now, "nobody answered for " + Words.Minutes(AskFor));
                    }
                    break;
                case Mode.Free:
                    if (loaded) Go(Mode.Used, s.Now, s.Work);
                    else if (touched && s.JobsRun) Go(Mode.Hold, s.Now, "somebody touched the mouse or a key during the notice");
                    else if (touched) Go(Mode.Used, s.Now, "somebody touched the mouse or a key");
                    break;
                case Mode.Hold:
                    if (loaded) Go(Mode.Used, s.Now, s.Work);
                    else if (bumped > 0 && s.Now - Math.Max(LastInput, bumped) >= BumpQuiet)
                        Go(Mode.Free, s.Now, "somebody only bumped the mouse");
                    else if (s.Now - Since >= HoldFor && LastInput > Since + FirstTouch)
                        Go(Mode.Used, s.Now, "somebody is still here");
                    else if (s.Now - Since >= HoldFor)
                        Go(Mode.Free, s.Now, "it was a bump: no more input and no name");
                    break;
            }
        }

        /// <summary>Somebody picked a name on the card.</summary>
        public void Claim(string person, double now)
        {
            bool keeps = Mark.Claimed && Mark.Keeps;
            Say(now, new Mark
            {
                State = "reserved", Person = person, Via = "computer",
                UntilAt = keeps ? Mark.UntilAt : null, UntilKind = keeps ? "declared" : "unknown"
            });
            Taken(now, now, "claimed on the computer");
        }

        /// <summary>No jobs until a time. The person is whoever has the computer, or not known.</summary>
        public void Keep(double until, string reason, double now)
        {
            Say(now, new Mark
            {
                State = "reserved", Person = Mark.Claimed ? Mark.Person : null, Via = "computer",
                Reason = reason, UntilAt = until, UntilKind = "declared"
            });
            Taken(now, now, reason);
        }

        /// <summary>"I'm done" on the computer. A mark that somebody else closed stays.</summary>
        public void Done(double now)
        {
            if (Mark.Claimed) Say(now, new Mark { Via = "computer" });
            Released(now);
        }

        public void Bumped(double now)
        {
            if (Mode == Mode.Hold) bumped = now;
        }

        /// <summary>The newest mark that the server knows. It can come from Slack or from the site.</summary>
        public void Know(Mark mark, double now)
        {
            // Half a millisecond, because the numbers went through JSON.
            if (mark.FromAt <= Mark.FromAt + 0.0005) return;
            bool had = Mark.Claimed;
            Mark = mark;
            if (mark.Claimed || mark.Keeps) Taken(mark.FromAt, now, "claimed" + (mark.Via == null ? "" : " through " + mark.Via));
            else if (had && mark.State == "open") Released(now);
        }

        void Taken(double at, double now, string why)
        {
            claimed = at;
            done = 0;
            if (Mode != Mode.Used) Go(Mode.Used, now, why);
        }

        void Released(double now)
        {
            if (Mode == Mode.Free) return;
            done = now;
            if (Mode != Mode.Used) Go(Mode.Used, now, "somebody said that they are done");
        }

        void Say(double now, Mark mark)
        {
            // The newest time wins everywhere, and another clock can be a little ahead of ours.
            mark.FromAt = Math.Ceiling(Math.Max(now, Mark.FromAt + 0.001) * 1000) / 1000;
            Mark = mark;
            said.Add(mark);
        }

        void Go(Mode mode, double now, string why)
        {
            Mode = mode;
            Since = now;
            Why = why;
            bumped = 0;
            if (mode != Mode.Used) done = 0;
        }
    }
}
