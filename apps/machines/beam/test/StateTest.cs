using System.Linq;

namespace Lhre.Beam.Test
{
    /// <summary>The rules of CONTRACT.md, "A computer that people sit at", with invented times.
    /// The program starts at 10000 s. All expected times come from the page, in seconds.</summary>
    public sealed class StateTests
    {
        const double T0 = 10000;
        readonly State state = new State(30 * 60, 5 * 60, T0, T0 - 5000);
        double now = T0, input = T0 - 5000;
        string work;
        bool jobs;

        void Tick()
        {
            state.Tick(new Seen { Now = now, LastInput = input, Work = work, JobsRun = jobs });
        }

        void Until(double time)
        {
            while (now < time)
            {
                now++;
                Tick();
            }
        }

        void Touch()
        {
            input = now;
            Tick();
        }

        void Is(Mode mode, string when = "")
        {
            Check.Same(mode, state.Mode, when + " at " + (now - T0) + " s, because " + state.Why + ":");
        }

        /// <summary>Nobody uses the computer, and the question got no answer.</summary>
        void GoFree()
        {
            Until(T0 + 1800 + 300);
            Is(Mode.Free);
        }

        static Mark Slack(double at, string person)
        {
            return new Mark { State = "reserved", Person = person, FromAt = at, UntilKind = "unknown", Via = "slack" };
        }

        public void TheStartCountsAsUse()
        {
            // The last input was long ago, but nobody knows which programs ran before.
            Until(T0 + 1799);
            Is(Mode.Used);
            Until(T0 + 1800);
            Is(Mode.Asking);
        }

        public void ItAsks30MinutesAfterTheLastInput()
        {
            Until(T0 + 1000);
            Touch();
            Until(T0 + 2799);
            Is(Mode.Used);
            Until(T0 + 2800);
            Is(Mode.Asking);
        }

        public void TheCountdownEndsAfter5Minutes()
        {
            Until(T0 + 1800);
            Check.Same(300.0, state.Left(now));
            Until(T0 + 2099);
            Is(Mode.Asking);
            Check.Same(1.0, state.Left(now));
            Until(T0 + 2100);
            Is(Mode.Free);
        }

        public void AnInputAnswersTheQuestion()
        {
            Until(T0 + 2099);
            Touch();
            Is(Mode.Used);
            Until(T0 + 2099 + 1799);
            Is(Mode.Used);
            Until(T0 + 2099 + 1800);
            Is(Mode.Asking);
        }

        public void WorkOfAProgramCountsAsUse()
        {
            work = "solver.exe kept a thread busy";
            Until(T0 + 50000);
            Is(Mode.Used, "an overnight simulation");
            work = null;
            Until(T0 + 50000 + 1799);
            Is(Mode.Used);
            Until(T0 + 50000 + 1800);
            Is(Mode.Asking);
        }

        public void WorkOfAProgramAnswersTheQuestion()
        {
            Until(T0 + 1900);
            Is(Mode.Asking);
            work = "solver.exe";
            Until(T0 + 1901);
            Is(Mode.Used);
            Check.Same("solver.exe", state.Why);
        }

        public void WorkOfAProgramTakesAFreeComputer()
        {
            GoFree();
            jobs = true;
            work = "solver.exe";
            Until(now + 1);
            Is(Mode.Used);
        }

        public void AClaimCountsFor30MinutesFromItsTime()
        {
            Until(T0 + 1000);
            state.Know(Slack(T0 + 900, "Dee Ito"), now);
            Until(T0 + 900 + 1799);
            Is(Mode.Used);
            Until(T0 + 900 + 1800);
            Is(Mode.Asking);
        }

        public void TheTimeoutEndsAClaim()
        {
            state.Know(Slack(T0 + 1, "Dee Ito"), now);
            Until(T0 + 1 + 2099);
            Is(Mode.Asking);
            Check.Same(0, state.TakeSaid().Count);
            Until(T0 + 1 + 2100);
            Is(Mode.Free);
            Mark mark = state.TakeSaid().Single();
            Check.Same("open", mark.State);
            Check.Same("timeout", mark.Via);
            Check.Same(T0 + 2101, mark.FromAt);
            Until(now + 5000);
            Check.Same(0, state.TakeSaid().Count, "marks after the timeout");
        }

        public void ATimeoutWithoutAClaimSaysNothing()
        {
            GoFree();
            Check.Same(0, state.TakeSaid().Count);
        }

        public void AnInputWithoutJobsIsUse()
        {
            GoFree();
            Until(now + 100);
            Touch();
            Is(Mode.Used);
        }

        public void AnInputDuringTheNoticeHolds()
        {
            GoFree();
            jobs = true;
            Until(now + 1000);
            Is(Mode.Free);
            Touch();
            Is(Mode.Hold);
            Check.Same(300.0, state.Left(now));
        }

        /// <summary>The notice is there, and somebody moves the mouse. Gives the time of that.</summary>
        double GoHold()
        {
            GoFree();
            jobs = true;
            Until(now + 1000);
            Touch();
            Is(Mode.Hold);
            return now;
        }

        public void ABumpGivesTheComputerBackAfter5Minutes()
        {
            double start = GoHold();
            Until(start + 30);
            Touch(); // still the same bump
            Until(start + 299);
            Is(Mode.Hold);
            Until(start + 300);
            Is(Mode.Free);
        }

        public void WhoIsStillHereAfter5MinutesUsesIt()
        {
            double start = GoHold();
            Until(start + 31);
            Touch();
            Until(start + 299);
            Is(Mode.Hold, "the card says that they have until the end");
            Until(start + 300);
            Is(Mode.Used);
        }

        public void ANameEndsTheHold()
        {
            GoHold();
            Until(now + 12);
            state.Claim("Dee Ito", now);
            Is(Mode.Used);
            Mark mark = state.TakeSaid().Single();
            Check.Same("reserved", mark.State);
            Check.Same("Dee Ito", mark.Person);
            Check.Same("computer", mark.Via);
            Check.Same("unknown", mark.UntilKind);
            Check.Same(now, mark.FromAt);
        }

        public void WorkDuringTheHoldIsUse()
        {
            GoHold();
            work = "solver.exe";
            Until(now + 1);
            Is(Mode.Used);
        }

        public void WhoOnlyBumpedTheMouseGivesItBack10SecondsAfterTheLastMove()
        {
            double start = GoHold();
            Until(start + 20);
            Touch();
            state.Bumped(now);
            Until(start + 25);
            Touch(); // the hand leaves the button
            Until(start + 34);
            Is(Mode.Hold);
            Until(start + 35);
            Is(Mode.Free);
        }

        public void WhoSaysBumpedAndStaysUsesIt()
        {
            double start = GoHold();
            state.Bumped(now);
            while (now < start + 300)
            {
                now += 5;
                Touch();
            }
            Is(Mode.Used);
        }

        public void TheNextHoldDoesNotRememberABump()
        {
            GoHold();
            state.Bumped(now);
            Until(now + 10);
            Is(Mode.Free);
            Until(now + 100);
            Touch();
            Is(Mode.Hold);
            Until(now + 60);
            Is(Mode.Hold);
        }

        public void DoneFreesItAfter1MinuteWithoutInput()
        {
            state.Claim("Dee Ito", now);
            Until(T0 + 500);
            Touch();
            state.Done(now);
            Mark mark = state.TakeSaid().Last();
            Check.Same("open", mark.State);
            Check.Same("computer", mark.Via);
            Until(T0 + 530);
            Touch(); // the walk to the door
            Until(T0 + 589);
            Is(Mode.Used);
            Until(T0 + 590);
            Is(Mode.Free);
        }

        public void WhoIsStillHere5MinutesAfterDoneIsNotDone()
        {
            state.Claim("Dee Ito", now);
            state.Done(now);
            while (now < T0 + 310)
            {
                now += 10;
                Touch();
            }
            Until(T0 + 310 + 1799);
            Is(Mode.Used);
            Until(T0 + 310 + 1800);
            Is(Mode.Asking);
        }

        public void DoneDoesNotStopASimulation()
        {
            work = "solver.exe";
            Until(T0 + 100);
            state.Done(now);
            Until(T0 + 20000);
            Is(Mode.Used);
        }

        public void DoneAnswersTheQuestion()
        {
            Until(T0 + 1900);
            Is(Mode.Asking);
            state.Done(now);
            Until(T0 + 1959);
            Is(Mode.Used);
            Until(T0 + 1960);
            Is(Mode.Free);
        }

        public void OffInSlackOrOnTheSiteIsTheSameAsDone()
        {
            Until(T0 + 400);
            state.Know(Slack(T0 + 400, "Dee Ito"), now);
            Until(T0 + 600);
            state.Know(new Mark { FromAt = T0 + 595, Via = "site" }, now);
            Until(T0 + 659);
            Is(Mode.Used);
            Until(T0 + 660);
            Is(Mode.Free);
            Check.Same(0, state.TakeSaid().Count, "the server knows it already");
        }

        public void AnOpenMarkWithoutAClaimChangesNothing()
        {
            Until(T0 + 400);
            state.Know(new Mark { FromAt = T0 + 400, Via = "lhre" }, now);
            Until(T0 + 1799);
            Is(Mode.Used);
        }

        public void AClaimFromAfarTakesTheComputerInEachState()
        {
            GoHold();
            state.Know(Slack(now, "Dee Ito"), now);
            Is(Mode.Used);
            state.Know(new Mark { FromAt = now + 1 }, now + 1);
            Until(now + 400);
            Is(Mode.Free);
            state.Know(Slack(now, "Ben Ortiz"), now);
            Is(Mode.Used);
            Check.Same("Ben Ortiz", state.Mark.Person);
            Until(now + 1800);
            Is(Mode.Asking);
            state.Know(Slack(now, "Cam Reyes"), now);
            Is(Mode.Used);
        }

        public void AnOldMarkLoses()
        {
            state.Know(Slack(T0 + 5, "Dee Ito"), now);
            state.Know(Slack(T0 + 4, "Ben Ortiz"), now);
            Check.Same("Dee Ito", state.Mark.Person);
            state.Know(new Mark { FromAt = T0 + 5 }, now); // the same time again, with a rounded number
            Check.Same("Dee Ito", state.Mark.Person);
        }

        public void AMarkFromHereWinsAgainstAClockThatIsAhead()
        {
            // The server has a mark from 200.0003 s in our future, and the person here clicks "I'm done".
            state.Know(Slack(T0 + 200.0003, "Dee Ito"), now);
            state.Done(now);
            double at = state.TakeSaid().Single().FromAt;
            Check.True(at >= T0 + 200.0013 - 1e-6, "from_at " + at + " is not 0.001 s after the last one");
            Check.True(at < T0 + 200.01, "from_at " + at + " is too far in the future");
        }

        public void AReservationWithAnEndIsNotAsked()
        {
            state.Know(new Mark { State = "reserved", Person = "Dee Ito", FromAt = T0 + 1, UntilAt = T0 + 20000, UntilKind = "declared" }, now);
            Until(T0 + 19999);
            Is(Mode.Used);
            Until(T0 + 20000);
            Is(Mode.Asking, "the end is over, and nobody was there for hours");
            Check.Same("open", state.Mark.State);
            Check.Same(0, state.TakeSaid().Count, "the mark ended by itself");
        }

        public void KeepItFreeUntilTomorrow()
        {
            GoHold();
            state.Keep(now + 40000, "kept free until tomorrow", now);
            Mark keep = state.TakeSaid().Single();
            Check.Same("reserved", keep.State);
            Check.Same(null, keep.Person);
            Check.Same("declared", keep.UntilKind);
            state.Claim("Dee Ito", now + 1);
            Mark named = state.TakeSaid().Single();
            Check.Same("Dee Ito", named.Person);
            Check.Same(keep.UntilAt, named.UntilAt, "the name keeps the end");
            Check.Same("declared", named.UntilKind);
            Until(now + 39999);
            Is(Mode.Used);
        }

        public void AClosedComputerStaysClosed()
        {
            state.Know(new Mark { State = "closed", Person = "Cam Reyes", FromAt = T0 + 1, UntilKind = "indefinite" }, now);
            Until(T0 + 50000);
            Is(Mode.Used);
            state.Done(now);
            Check.Same(0, state.TakeSaid().Count, "marks of somebody who did not close it");
            Until(now + 1000);
            Is(Mode.Used);
        }

        public void AMarkOfTheQueueIsNobodyAtTheComputer()
        {
            GoFree();
            foreach (string queue in new[] { "exclusive", "paused" })
            {
                state.Know(new Mark { State = queue, FromAt = now, Job = "beam-machine-3" }, now);
                Until(now + 10);
                Is(Mode.Free, queue);
            }
        }
    }
}
