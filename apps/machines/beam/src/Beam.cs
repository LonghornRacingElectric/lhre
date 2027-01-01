using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace Lhre.Beam
{
    /// <summary>The computer, as a test can replace it.</summary>
    public interface IComputer
    {
        double Now { get; }
        TimeZoneInfo Zone { get; }
        double LastInput { get; }        // the time of the last mouse move or key
        long Mouse { get; }              // where the mouse is. Only a change says something
        bool KeysAreDown { get; }
        List<Monitor> Monitors { get; }
        Load ReadLoad();
    }

    /// <summary>All that the screens show. The screens decide nothing.</summary>
    public sealed class View
    {
        public double Now;
        public TimeZoneInfo Zone;
        public Mode Mode;
        public bool Notice, Question, Card, JobsDone;
        public bool Answered;    // the question got its answer, and stays a moment for a click on "I'm done"
        public bool Thanks;      // the card says who has it now
        public double Left;      // of the countdown or of the hold, in seconds
        public double LeftPart;  // the part of the hold that is over, 0 to 1
        public double QuietFor;
        public string Person;    // who has the computer, or null
        public double? KeptUntil;
        public List<Job> Jobs;
        public int Threads;
        public double Busy, MemoryTotal, MemoryUsed;
        public double? Gpu;
        public string LastUsed;  // a sentence, or null
        public string Board;     // the address of the jobs board, or null
        public List<string> Recents, People;
    }

    public interface IScreens
    {
        void Show(View view);
    }

    /// <summary>Connects the parts: reads the computer, asks State, and tells the screens, Linux and the server.</summary>
    public sealed class Beam
    {
        const double Sample = 10, WorkEach = 30, NoteEach = 300, PeopleEach = 3600;
        const double ClockOff = 120; // seconds. The server refuses a record that is 300 s ahead
        const double CardStays = 30, ThanksStays = 8, AnswerStays = 4, JobsDoneStays = 60;
        const double Echoes = 2;     // for so long after the notice shows, Windows can count an input that nobody made
        const double KeptFree = 8e9; // bytes that Windows keeps for the programs that somebody left open

        readonly Config config;
        readonly IComputer computer;
        readonly IScreens screens;
        readonly Linux linux;
        readonly Outbox outbox;
        readonly Sender sender;
        readonly Memory memory;
        readonly Action<string> log;
        readonly string boot;
        readonly Use use;

        public readonly State State;
        Load load;
        double loadAt = double.NegativeInfinity, workAt = double.NegativeInfinity, noteAt;
        double cardUntil, thanksUntil, answerUntil, jobsDoneUntil;
        bool cardAsked; // somebody opened the card from the icon
        int jobsBefore;
        string holder;  // who had the computer since it was last free
        double holderLeft = double.PositiveInfinity;
        long mouse, noticeMouse;
        double noticeAt = double.NegativeInfinity;
        bool noticed;
        string heldBy;  // the program that counted as use at the last reading
        bool clockIsOff;

        /// <summary>`outbox` and `sender` are null without a server.</summary>
        public Beam(Config config, IComputer computer, IScreens screens, Linux linux, Outbox outbox, Sender sender, Memory memory, string boot, Action<string> log)
        {
            this.config = config;
            this.computer = computer;
            this.screens = screens;
            this.linux = linux;
            this.outbox = outbox;
            this.sender = sender;
            this.memory = memory;
            this.boot = boot;
            use = new Use(config.NeverCounts);
            this.log = log;
            double now = computer.Now;
            noteAt = now - NoteEach + 60;
            State = new State(config.QuietMinutes * 60, config.AskMinutes * 60, now, computer.LastInput);
            log("start: " + (config.WatchOnly ? "watch only. It shows nothing and starts nothing" : "with screens") + ". Computer " + boot);
            if (memory.BootId != boot) Event("boot", "The computer started");
            Event("collector", "The program on the screens started");
            memory.BootId = boot;
            Write(memory.Save);
        }

        /// <summary>One step. Returns the seconds until the next one.</summary>
        public double Tick()
        {
            double now = computer.Now;
            // The second condition is for a clock that somebody set back.
            if (now - loadAt >= Sample || now < loadAt) ReadLoad(now);
            object answer;
            while (sender != null && sender.Answers.TryDequeue(out answer)) Hear(answer, now);
            Step(now, computer.LastInput);
            if (now - noteAt >= NoteEach || now < noteAt) Note(now);
            if (config.WatchOnly) return 1;
            return ShowsNotice ? 0.2 : State.Mode == Mode.Hold || State.Mode == Mode.Asking || now < answerUntil || now < thanksUntil ? 0.25 : 1;
        }

        /// <summary>The notice got a mouse move, a click or a key. Nothing waits for the next step.</summary>
        public void Touched()
        {
            Step(computer.Now, Math.Max(computer.Now, computer.LastInput), true);
        }

        public void PickName(string typed)
        {
            string person = Words.Clean(typed, 60);
            if (person == "") return;
            State.Claim(person, computer.Now);
            CloseCard();
            thanksUntil = computer.Now + ThanksStays;
            Step(computer.Now, computer.LastInput);
        }

        /// <summary>"Keep it free until tomorrow".</summary>
        public void KeepFree()
        {
            double now = computer.Now, until = Words.Tomorrow(now, computer.Zone);
            State.Keep(until, "kept free until " + Words.Time(until, now, computer.Zone), now);
            cardAsked = true; // it still asks for the name
            CardUsed();
            Step(now, computer.LastInput);
        }

        public void Bumped()
        {
            State.Bumped(computer.Now);
            CloseCard();
        }

        public void Done()
        {
            State.Done(computer.Now);
            answerUntil = 0;
            CloseCard();
        }

        public void StillHere()
        {
            Step(computer.Now, Math.Max(computer.Now, computer.LastInput));
            answerUntil = 0;
            screens.Show(MakeView(computer.Now));
        }

        /// <summary>From the icon.</summary>
        public void OpenCard()
        {
            cardAsked = true;
            thanksUntil = 0;
            CardUsed();
            Step(computer.Now, computer.LastInput);
        }

        /// <summary>The mouse is on the card, or somebody types in it. So it stays.</summary>
        public void CardUsed()
        {
            cardUntil = computer.Now + CardStays;
        }

        public void CloseCard()
        {
            cardUntil = thanksUntil = 0;
            cardAsked = false;
            Step(computer.Now, computer.LastInput);
        }

        /// <summary>The mouse is on the question after an answer. So "I'm done" stays in reach.</summary>
        public void QuestionUsed()
        {
            if (answerUntil > 0) answerUntil = computer.Now + AnswerStays;
        }

        bool ShowsNotice { get { return !config.WatchOnly && State.Mode == Mode.Free && linux.Jobs.Count > 0; } }

        void ReadLoad(double now)
        {
            load = computer.ReadLoad();
            loadAt = now;
            // The first reading after a start covers a moment only, and its load would be any number.
            if (load.Seconds < Sample / 2) return;
            use.Add(load, config.WatchOnly ? (double?)null : linux.Threads(now));
            // By name, because a browser tab or a sync program can hold the computer for no reason.
            if (use.Program != heldBy) log(use.Why == null ? "no program counts as use any more. The last one was " + heldBy : "counts as use: " + use.Why);
            heldBy = use.Program;
            if (outbox == null) return;
            bool oursIsOn = linux.IsOpen;
            Add("sample", now, Records.Sample(config.Name, boot, now, now - computer.LastInput, load, oursIsOn, linux.Jobs));
            if (!config.WatchOnly && (now - workAt >= WorkEach || now < workAt))
            {
                workAt = now;
                Add("work", now, Records.Work(config.Name, now, load, oursIsOn, linux.Jobs));
            }
            sender.WantPeople = !config.WatchOnly && now - memory.PeopleAt >= PeopleEach;
            sender.Wake();
        }

        /// <summary>`sure` is true if a person touched the notice itself.</summary>
        void Step(double now, double lastInput, bool sure = false)
        {
            Mode before = State.Mode;
            // Windows can count an input when the notice takes the keyboard.
            bool echo = !sure && noticed && now - noticeAt < Echoes && computer.Mouse == noticeMouse && !computer.KeysAreDown;
            State.Tick(new Seen { Now = now, LastInput = lastInput, Work = use.Why, JobsRun = config.WatchOnly || linux.Jobs.Count > 0, Echo = echo });
            if (State.Mark.Claimed)
            {
                holder = State.Mark.Person;
                holderLeft = double.PositiveInfinity;
            }
            else if (holderLeft > now) holderLeft = now;
            foreach (Mark mark in State.TakeSaid())
            {
                if (!config.WatchOnly) log("says: " + mark.State + (mark.Person == null ? "" : " for " + mark.Person) + ", through " + mark.Via);
                if (mark.Claimed && mark.Person != null) Write(() => memory.Claimed(mark.Person));
                if (config.WatchOnly) log("  would say: " + Json.Write(Records.MarkRecord(config.Name, mark)));
                else if (outbox != null)
                {
                    Add("mark", now, Records.MarkRecord(config.Name, mark));
                    sender.Wake();
                }
            }
            if (State.Mode != before) Changed(before, now);
            if (!config.WatchOnly) linux.Tick(now, State.Mode, Math.Max(1, Math.Min(config.MaxMemoryGb * (1 << 30), load.MemoryTotal - load.MemoryUsed + load.MemoryLinux - KeptFree)));
            if (jobsBefore > 0 && linux.Jobs.Count == 0 && linux.HeardJobsAt == now && State.Mode == Mode.Free) jobsDoneUntil = now + JobsDoneStays;
            jobsBefore = linux.Jobs.Count;
            mouse = computer.Mouse;
            if (ShowsNotice && !noticed)
            {
                noticeAt = now;
                noticeMouse = mouse;
            }
            noticed = ShowsNotice;
            if (screens != null) screens.Show(MakeView(now));
        }

        void Changed(Mode before, double now)
        {
            log(Name(before) + " -> " + Name(State.Mode) + ": " + State.Why + ". " + Numbers(now));
            if (config.WatchOnly) log("  would " + Would(State.Mode));
            if (State.Mode == Mode.Hold) cardUntil = now + CardStays;
            else if (!cardAsked) cardUntil = 0;
            // Who answers with the mouse may want "I'm done". Who types is back at work.
            if (before == Mode.Asking && State.Mode == Mode.Used && computer.Mouse != mouse) answerUntil = now + AnswerStays;
            if (State.Mode == Mode.Free && before != Mode.Hold)
            {
                // Somebody without a name can go on after the person who had it.
                memory.LastPerson = State.LastInput > holderLeft + 300 ? null : holder;
                memory.LastAt = State.LastInput;
                Write(memory.Save);
                holder = null;
            }
        }

        static string Name(Mode mode)
        {
            return mode.ToString().ToLowerInvariant();
        }

        static string Would(Mode mode)
        {
            switch (mode)
            {
                case Mode.Asking: return "show the question with the countdown";
                case Mode.Free: return "start Linux for the jobs, and show the notice on all screens while a job runs";
                case Mode.Hold: return "take the notice away, freeze the jobs and show the card with the names (it assumes that a job ran)";
                default: return "stop the jobs, and show only the icon";
            }
        }

        string Numbers(double now)
        {
            return string.Format("Last input {0} s ago. Programs in the last minute: {1:0.0} threads, most {2}. Counts as use: {3}",
                Math.Round(now - State.LastInput), use.Threads, use.Most, use.Why ?? "none");
        }

        /// <summary>A line each 5 minutes, so that a day of watching shows what the program saw and not only what it did.</summary>
        void Note(double now)
        {
            noteAt = now;
            Program self = load.Programs.FirstOrDefault(Load.IsOurs);
            log(string.Format("{0}. {1}. Linux {2:0.0} threads, {3:0.0} of them for our jobs, {4:0} GB. All {5:0.0} of {6} threads, {7:0} of {8:0} GB. {9}This program used {10:0.0} s of CPU and {11:0} MB",
                Name(State.Mode), Numbers(now), load.Linux, linux.Threads(now), load.MemoryLinux / (1 << 30), load.Busy, load.Threads, load.MemoryUsed / (1 << 30), load.MemoryTotal / (1 << 30),
                State.Mark.Claimed ? "Claimed by " + (State.Mark.Person ?? "somebody") + ". " : "", self == null ? 0 : self.Total, self == null ? 0 : self.Memory / 1e6));
        }

        void Hear(object answer, double now)
        {
            CheckClock(Json.Number(Json.Map(answer, "status"), "at"), now);
            List<string> people = Records.PeopleFrom(answer);
            if (people != null) Write(() => memory.KnowPeople(people, now));
            Mark mark = Records.MarkFrom(answer, config.Name);
            if (mark == null) return;
            double known = State.Mark.FromAt;
            Mode before = State.Mode;
            State.Know(mark, now);
            if (State.Mark.FromAt == known) return;
            log("the server says: " + mark.State + (mark.Person == null ? "" : " for " + mark.Person) + (mark.Via == null ? "" : ", through " + mark.Via));
            if (mark.Claimed && mark.Person != null) Write(() => memory.Claimed(mark.Person));
            if (State.Mode != before) Changed(before, now);
        }

        /// <summary>The newest mark wins everywhere. With a wrong clock, a claim here can lose or be refused.</summary>
        void CheckClock(double? server, double now)
        {
            bool off = server != null && Math.Abs(now - server.Value) > ClockOff;
            if (off && !clockIsOff)
            {
                string text = string.Format("The clock of this computer is {0:0} s {1} the server", Math.Abs(now - server.Value), now > server ? "ahead of" : "behind");
                log(text + ". Claims from here can get lost");
                // With the time of the server, because it would refuse the event too.
                Event("service", text, server.Value);
            }
            else if (clockIsOff && !off) log("the clock of this computer is right again");
            clockIsOff = off;
        }

        void Event(string kind, string text, double? at = null)
        {
            if (!config.WatchOnly && outbox != null) Add("event", computer.Now, Records.Event(config.Name, at ?? computer.Now, kind, text));
        }

        void Add(string kind, double now, Dictionary<string, object> record)
        {
            Write(() => outbox.Add(kind, now, record));
        }

        /// <summary>A full disk, or a file that another program holds, must not end the program during a notice.</summary>
        void Write(Action write)
        {
            try { write(); }
            catch (Exception error)
            {
                if (!(error is IOException || error is UnauthorizedAccessException)) throw;
                log("cannot write a file: " + error.Message);
            }
        }

        View MakeView(double now)
        {
            bool hold = State.Mode == Mode.Hold, thanks = now < thanksUntil;
            return new View
            {
                Now = now, Zone = computer.Zone, Mode = State.Mode, Notice = ShowsNotice,
                Question = State.Mode == Mode.Asking || (State.Mode == Mode.Used && now < answerUntil), Answered = State.Mode == Mode.Used,
                Card = thanks || ((hold || cardAsked) && now < cardUntil), Thanks = thanks,
                JobsDone = State.Mode == Mode.Free && linux.Jobs.Count == 0 && now < jobsDoneUntil,
                Left = State.Left(now), LeftPart = 1 - State.Left(now) / State.HoldFor, QuietFor = State.QuietFor,
                Person = State.Mark.Claimed ? State.Mark.Person : null,
                KeptUntil = State.Mark.Claimed && State.Mark.Keeps ? State.Mark.UntilAt : null,
                Jobs = linux.Jobs, Threads = load.Threads, Busy = load.Busy, MemoryTotal = load.MemoryTotal, MemoryUsed = load.MemoryUsed,
                Gpu = load.Cards.Max(c => c.Util),
                LastUsed = memory.LastAt == null ? null : Words.LastUsed(memory.LastPerson, memory.LastAt.Value, now, computer.Zone),
                Board = config.Board, Recents = memory.Recents, People = memory.People
            };
        }
    }
}
