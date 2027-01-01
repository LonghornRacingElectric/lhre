using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace Lhre.Beam.Test
{
    /// <summary>Starts this program again on a desktop that no monitor shows. So the test never shows a window to the
    /// person at the computer, and never takes the mouse or the keyboard.</summary>
    static class HiddenDesktop
    {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct StartupInfo
        {
            public int Size;
            public string Reserved, Desktop, Title;
            public int X, Y, W, H, Columns, Rows, Fill, Flags;
            public short Show, Reserved2;
            public IntPtr Reserved3, Input, Output, Error;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct ProcessInfo { public IntPtr Process, Thread; public int ProcessId, ThreadId; }

        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateDesktopW(string name, IntPtr device, IntPtr mode, int flags, uint access, IntPtr security);
        [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        static extern bool CreateProcessW(string program, string command, IntPtr a, IntPtr b, bool inherit, uint flags, IntPtr environment, string folder, ref StartupInfo start, out ProcessInfo info);
        [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle, uint ms);
        [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr process, uint code);
        [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr process, out uint code);

        /// <summary>`part` is the word that Main gives to one of the two tests.</summary>
        public static int Run(string folder, string part)
        {
            string name = "lhre-beam-test-" + System.Diagnostics.Process.GetCurrentProcess().Id, self = System.Reflection.Assembly.GetExecutingAssembly().Location;
            IntPtr desktop = CreateDesktopW(name, IntPtr.Zero, IntPtr.Zero, 0, 0x10000000, IntPtr.Zero);
            if (desktop == IntPtr.Zero) throw new InvalidOperationException("Windows makes no desktop");
            folder = Path.GetFullPath(folder);
            Directory.CreateDirectory(folder);
            string report = Path.Combine(folder, "report.txt");
            File.Delete(report);
            var start = new StartupInfo { Size = Marshal.SizeOf(typeof(StartupInfo)), Desktop = name };
            ProcessInfo info;
            if (!CreateProcessW(self, "\"" + self + "\" " + part + " \"" + folder + "\"", IntPtr.Zero, IntPtr.Zero, false, 0x08000000, IntPtr.Zero, folder, ref start, out info))
                throw new InvalidOperationException("the test does not start on its desktop: " + Marshal.GetLastWin32Error());
            uint code;
            if (WaitForSingleObject(info.Process, 120000) != 0) TerminateProcess(info.Process, 9);
            WaitForSingleObject(info.Process, 5000);
            GetExitCodeProcess(info.Process, out code);
            CloseDesktop(desktop);
            Console.WriteLine(File.Exists(report) ? File.ReadAllText(report) : "no report");
            Console.WriteLine("exit " + code);
            return (int)code;
        }
    }

    /// <summary>The real windows, with an invented clock, mouse and Linux side. It makes a picture of each screen.</summary>
    static class ScreenTest
    {
        const uint PostMove = 0x200, LeftDown = 0x201, KeyDown = 0x100;
        [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr window, uint message, IntPtr w, IntPtr l);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextW(IntPtr window, System.Text.StringBuilder text, int size);
        // A desktop that nobody sees has no foreground window. So this is the active window of this program only.
        [DllImport("user32.dll")] static extern IntPtr GetActiveWindow();
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
        [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
        [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint thread);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool GetUserObjectInformationW(IntPtr handle, int index, System.Text.StringBuilder text, int size, out int needed);

        static readonly double T0 = Fakes.At(12, 31, 18, 30);
        static string folder;
        static readonly List<string> report = new List<string>();
        static int failed;

        static FakeComputer computer;
        static FakeLine line;
        static Screens screens;
        static Beam beam;
        static Load load;

        public static int Run(string output, Action test)
        {
            folder = output;
            try
            {
                var name = new System.Text.StringBuilder(200);
                int needed;
                GetUserObjectInformationW(GetThreadDesktop(GetCurrentThreadId()), 2, name, 400, out needed);
                // The one rule that this test must never break.
                if (!name.ToString().StartsWith("lhre-beam-test-")) throw new InvalidOperationException("this is the desktop of a person: " + name);
                test();
            }
            catch (Exception error)
            {
                failed++;
                report.Add("FAIL " + error);
            }
            report.Add(failed == 0 ? "all checks pass" : failed + " checks fail");
            File.WriteAllLines(Path.Combine(folder, "report.txt"), report);
            return failed == 0 ? 0 : 1;
        }

        public static void Everything()
        {
            Look.Prepare();
            Loop();
            foreach (Size at in new[] { new Size(1920, 1080), new Size(2560, 1440) }) Pictures(at);
        }

        /// <summary>The loop of the real program with its own timer, for a few real seconds. Only the icon is missing,
        /// because nobody knows if Windows would show it on the desktop of the person.</summary>
        public static void RealLoop()
        {
            var clock = System.Diagnostics.Stopwatch.StartNew();
            line = new FakeLine { Jobs = { Fakes.Job("a-1", "Sweep", "Ada Park") } };
            computer = new FakeComputer(T0);
            var loop = new Screens(computer, "https://jobs.example.org", report.Add, false);
            var config = new Config { WatchOnly = false, QuietMinutes = 1 / 60.0, AskMinutes = 1 / 60.0 };
            var program = new Beam(config, computer, loop, new Linux(() => line, report.Add), null, null, new Memory(Fakes.Folder()), "start-7", text => { });
            var self = System.Diagnostics.Process.GetCurrentProcess();
            double shown = 0, cpu = 0;
            var watch = new DispatcherTimer { Interval = TimeSpan.FromSeconds(0.1) };
            watch.Tick += delegate
            {
                double now = clock.Elapsed.TotalSeconds;
                computer.Now = T0 + now;
                if (loop.Notices.Count > 0 && shown == 0)
                {
                    shown = now + 1; // the first drawing is over by then
                    return;
                }
                self.Refresh();
                if (shown > 0 && cpu == 0 && now >= shown) cpu = self.TotalProcessorTime.TotalSeconds;
                if (now < 15 && (shown == 0 || now < shown + 5)) return;
                Say(shown > 0, "the real timer shows the question, and then the notice after " + Math.Round(shown - 1, 1) + " s");
                report.Add(string.Format("     with the notice: {0:0.0}% of one thread, {1:0} MB", 20 * (self.TotalProcessorTime.TotalSeconds - cpu), self.PrivateMemorySize64 / 1e6));
                computer.MoveMouse();
                PostMessageW(loop.Catcher.Handle, PostMove, IntPtr.Zero, IntPtr.Zero);
                watch.Stop();
                var end = new DispatcherTimer { Interval = TimeSpan.FromSeconds(0.5) };
                end.Tick += delegate
                {
                    Say(loop.Notices.Count == 0 && loop.CardWindow.IsVisible, "a mouse move takes it away");
                    Application.Current.Shutdown();
                };
                end.Start();
            };
            watch.Start();
            loop.Run(program);
            Say(typeof(System.Windows.Forms.NotifyIcon).GetMethod("ShowContextMenu", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic) != null, "Windows has the call that opens the menu with the left button");
        }

        static void Say(bool yes, string what)
        {
            if (!yes) failed++;
            report.Add((yes ? "ok   " : "FAIL ") + what);
        }

        /// <summary>Lets the windows draw and read their messages.</summary>
        static void Pump()
        {
            for (int i = 0; i < 3; i++)
            {
                var frame = new DispatcherFrame();
                Dispatcher.CurrentDispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(() => frame.Continue = false));
                Dispatcher.PushFrame(frame);
            }
        }

        static void For(double seconds)
        {
            for (double end = computer.Now + seconds; computer.Now < end;) computer.Now += beam.Tick();
            Pump();
        }

        static void Start(string board = "https://jobs.example.org", params Job[] jobs)
        {
            computer = new FakeComputer(T0);
            load = Fakes.Load(Fakes.Program("vmmem", 90, 0, 6e10), Fakes.Program("explorer.exe", 0.5));
            load.Busy = 96;
            computer.Reading = () =>
            {
                // Linux works only for our jobs. Without them, it would be the work of another person.
                load.Programs[0].Threads = line.Heard.Count > 0 && !line.Closed ? 90 : 0;
                return load;
            };
            line = new FakeLine { Jobs = jobs.ToList() };
            string kept = Fakes.Folder();
            var memory = new Memory(kept) { LastPerson = "Dee Ito", LastAt = Fakes.At(12, 30, 18, 10) };
            foreach (string person in new[] { "Ben Ortiz", "Ada Park", "Cam Reyes", "Eli Moss", "Dee Ito" }) memory.Claimed(person);
            memory.KnowPeople(new List<string> { "Ada Park", "Ben Ortiz", "Cam Reyes", "Dee Ito", "Eli Moss", "Fay Lund", "Gus Hale", "Ida Romero", "Ira Roth", "Jo Romano", "Kai Rojas", "Lea Robb", "Max Rowe", "Nia Roy" }, T0);
            screens = new Screens(computer, board, report.Add, false);
            beam = new Beam(new Config { WatchOnly = false, Board = board }, computer, screens, new Linux(() => line, report.Add), null, null, memory, "start-7", text => { });
            screens.Use(beam);
        }

        static IEnumerable<T> Parts<T>(DependencyObject root) where T : DependencyObject
        {
            for (int i = 0; i < VisualTreeHelper.GetChildrenCount(root); i++)
            {
                DependencyObject child = VisualTreeHelper.GetChild(root, i);
                if (child is T) yield return (T)child;
                foreach (T deeper in Parts<T>(child)) yield return deeper;
            }
        }

        /// <summary>All texts that a person can see in a window.</summary>
        static string Seen(Window window)
        {
            return string.Join(" | ", Parts<TextBlock>(window).Where(t => t.IsVisible).Select(t => t.Text != "" ? t.Text : new System.Windows.Documents.TextRange(t.ContentStart, t.ContentEnd).Text));
        }

        static void Click(Window window, string label)
        {
            Button button = Parts<Button>(window).First(b => b.IsVisible && (string)b.Content == label);
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Pump();
        }

        static IntPtr Handle(Window window)
        {
            return new WindowInteropHelper(window).Handle;
        }

        /// <summary>A day: question, no answer, a job, the notice, a mouse, the card, a name, and done.</summary>
        static void Loop()
        {
            Start("https://jobs.example.org", Fakes.Job("beam-machine-1", "Crash cases for the autonomous car", "Ada Park", "estimate", T0 + 9000));
            // The program of a person, with the keyboard.
            var work = new Window { Title = "front_wing_v7", Width = 900, Height = 600, Left = 50, Top = 50, Content = new TextBox() };
            work.Show();
            work.Activate();
            Pump();
            IntPtr person = Handle(work);
            Say(GetActiveWindow() == person, "the program of the person has the keyboard at the start");

            For(1801);
            Say(screens.QuestionWindow.IsVisible, "the question shows after 30 minutes");
            Say(GetActiveWindow() == person, "the question does not take the keyboard");
            Say(Seen(screens.QuestionWindow).Contains("5:00") || Seen(screens.QuestionWindow).Contains("4:59"), "the countdown: " + Seen(screens.QuestionWindow));

            computer.MoveMouse();
            For(1);
            Say(screens.QuestionWindow.IsVisible && Seen(screens.QuestionWindow).Contains("It is still yours"), "the question stays in reach after a mouse move");
            For(5);
            Say(!screens.QuestionWindow.IsVisible, "and leaves after 4 s");

            For(1800 + 300);
            For(5);
            Say(screens.Notices.Count == 1 && screens.Notices[0].IsVisible, "the notice shows when nobody answered and a job runs");
            Say(!screens.QuestionWindow.IsVisible, "the question is gone");
            Win32.Rect place;
            Win32.GetWindowRect(screens.Notices[0].Handle, out place);
            Say(place.Left == 0 && place.Top == 0 && place.Right == 1920 && place.Bottom == 1080, "the notice fills the monitor: " + place.Right + " x " + place.Bottom);
            Say(GetActiveWindow() == screens.Catcher.Handle, "the invisible window below it has the keyboard");

            computer.Monitors = new List<Monitor> { computer.Monitors[0], new Monitor { Left = 1920, Right = 4480, Bottom = 1440, WorkLeft = 1920, WorkRight = 4480, WorkBottom = 1400, Scale = 1.5 } };
            For(1);
            Win32.GetWindowRect(screens.Notices.Last().Handle, out place);
            Say(screens.Notices.Count == 2 && place.Left == 1920 && place.Right == 4480 && place.Bottom == 1440, "a second monitor gets the notice too: " + place.Left + " to " + place.Right);
            computer.Monitors = computer.Monitors.Take(1).ToList();
            For(1);
            Say(screens.Notices.Count == 1, "a monitor that went away has no notice");

            // Windows sends a move also when nobody touched the mouse.
            PostMessageW(screens.Catcher.Handle, PostMove, IntPtr.Zero, IntPtr.Zero);
            Pump();
            Say(screens.Notices.Count == 1, "a mouse message without a move changes nothing");

            int before = line.Heard.Count;
            IntPtr notice = screens.Notices[0].Handle;
            computer.MoveMouse();
            PostMessageW(screens.Catcher.Handle, PostMove, IntPtr.Zero, IntPtr.Zero);
            Pump();
            Say(screens.Notices.Count == 0 && !IsWindowVisible(notice), "a mouse move takes the notice away");
            Say(line.Heard.Count == before + 1 && line.LastState == "hold", "and freezes the jobs in the same moment");
            Say(screens.CardWindow.IsVisible, "the card shows");
            Say(screens.Catcher != null, "the next click still goes to nobody");
            For(0.6);
            Say(screens.Catcher == null, "for half a second");
            string seen = Seen(screens.CardWindow);
            Say(seen.Contains("The computer is yours") && seen.Contains("if you are still here in 5:00"), "the card says: " + seen);
            AtTheCorner("the card");

            Click(screens.CardWindow, "Someone else");
            TextBox box = Parts<TextBox>(screens.CardWindow).Single();
            Say(box.IsKeyboardFocused && GetActiveWindow() == Handle(screens.CardWindow), "a click on `Someone else` gives the keyboard to the search");
            Key(box, System.Windows.Input.Key.Enter);
            Say(beam.State.Mark.Person == null && screens.CardWindow.IsVisible, "Enter without a letter claims it for nobody");
            box.Text = "ro";
            Pump();
            seen = Seen(screens.CardWindow);
            Say(seen.Contains("Ida Romero") && seen.Contains("Use “ro”") && !seen.Contains("Ben Ortiz"), "the search finds: " + seen);
            Key(box, System.Windows.Input.Key.Down);
            Key(box, System.Windows.Input.Key.Enter);
            Say(beam.State.Mark.Person == "Ira Roth" && line.LastState == "used", "two keys pick the second name: " + beam.State.Mark.Person);
            Say(Seen(screens.CardWindow).Contains("It is yours, Ira Roth"), "the card says whose it is: " + Seen(screens.CardWindow));
            AtTheCorner("the card, now smaller,");
            line.Jobs.Clear();
            For(9);
            Say(!screens.CardWindow.IsVisible && !screens.QuestionWindow.IsVisible && !screens.MessageWindow.IsVisible, "then nothing of ours is on the screen");
            Say(screens.Menu.Head == "Ira Roth has this computer", "the icon says: " + screens.Menu.Head);
            Say(line.Closed, "Linux may end");

            screens.Menu.Strip.Items[2].PerformClick();
            line.Jobs.Add(Fakes.Job("beam-machine-2", "Tire stiffness sweep", "Ben Ortiz"));
            For(63);
            Say(screens.Notices.Count == 1, "`I’m done` in the menu brings the notice back after a minute");
            line.Closed = false;

            // A key, and the person holds it down.
            computer.KeysAreDown = true;
            PostMessageW(screens.Catcher.Handle, KeyDown, new IntPtr(0x41), IntPtr.Zero);
            Pump();
            Say(screens.Notices.Count == 0 && beam.State.Mode == Mode.Hold, "a key takes the notice away");
            AtTheCorner("the large card of the next person");
            For(3);
            Say(screens.Catcher != null && GetActiveWindow() == screens.Catcher.Handle, "while the key is down, it goes to nobody");
            computer.KeysAreDown = false;
            For(0.3);
            Say(screens.Catcher == null, "then the next key is for the person");
            Say(((TextBox)work.Content).Text == "", "the key wrote nothing in the program of the person");
            Click(screens.CardWindow, "I only bumped the mouse");
            Say(!screens.CardWindow.IsVisible, "the card leaves after `I only bumped the mouse`");
            For(12);
            Say(screens.Notices.Count == 1, "and the notice comes back");

            PostMessageW(screens.Catcher.Handle, LeftDown, IntPtr.Zero, IntPtr.Zero);
            Pump();
            Say(screens.Notices.Count == 0, "a click takes the notice away");
            Click(screens.CardWindow, "Keep it free until tomorrow");
            Say(Seen(screens.CardWindow).Contains("No team jobs before Jan 1, 8 AM."), "keep it free: " + Seen(screens.CardWindow));
            For(40);
            line.Jobs.Clear();
            Say(!screens.CardWindow.IsVisible, "the card leaves by itself");

            work.Close();
            Pump();
        }

        static void AtTheCorner(string what)
        {
            Win32.Rect place;
            Win32.GetWindowRect(Handle(screens.CardWindow), out place);
            Say(place.Right <= 1920 + 36 && place.Right > 1880 && place.Bottom <= 1040 + 52 && place.Bottom > 1000, what + " is at the bottom right, above the taskbar: " + place.Right + ", " + place.Bottom);
        }

        static void Key(UIElement on, System.Windows.Input.Key key)
        {
            var press = new System.Windows.Input.KeyEventArgs(System.Windows.Input.Keyboard.PrimaryDevice, PresentationSource.FromVisual(on), 0, key) { RoutedEvent = System.Windows.Input.Keyboard.PreviewKeyDownEvent };
            on.RaiseEvent(press);
            Pump();
        }

        // Pictures

        static Size size;
        static double scale;

        static void Pictures(Size at)
        {
            size = at;
            scale = at.Width > 2000 ? 1.5 : 1;
            string name = at.Width + "x" + at.Height;
            const string FortyLetters = "Maximiliana Konstantinopolska-Featherham";
            Job[] normal =
            {
                Fakes.Job("a-1", "Crash cases for the autonomous car", "Ada Park", "estimate", Fakes.At(12, 31, 21, 40)),
                Fakes.Job("a-2", "Tire stiffness sweep", "Ben Ortiz", "estimate", Fakes.At(12, 31, 23, 0))
            };
            string tooLong = "Crash and pause cases with the new repair of the planner, the detector and the controller, second try after the fix of #793, all 22 runs again";
            Job[] worst =
            {
                Fakes.Job("a-1", tooLong, FortyLetters, "approximate", Fakes.At(1, 14, 23, 40, 2027)),
                Fakes.Job("a-2", "Averyveryverylongwordwithoutanyspacethatsomebodytypedasthetitleofajobandthatdoesnotfitinthelineatall", "Ben Ortiz", "indefinite"),
                Fakes.Job("a-3", tooLong, "Cam Reyes", "declared", Fakes.At(1, 2, 18, 0, 2027))
            };
            Job[] many = Enumerable.Range(1, 12).Select(i => Fakes.Job("a-" + i, i % 2 == 0 ? tooLong : "Sweep " + i, "Dee Ito", "estimate", Fakes.At(12, 31, 22, i))).ToArray();

            NoticePicture("notice-" + name, "https://jobs.example.org", normal);
            NoticePicture("notice-3-long-titles-" + name, "https://jobs.example.org", worst);
            NoticePicture("notice-12-jobs-" + name, "https://jobs.example.org", many);
            NoticePicture("notice-no-board-" + name, null, worst);
            CardPictures(name, FortyLetters, normal);
            QuestionPictures(name, FortyLetters);
            MenuPicture(name);
        }

        static void GoNotice(string board, Job[] jobs)
        {
            Start(board, jobs);
            For(2110);
            For(3);
        }

        static void NoticePicture(string name, string board, Job[] jobs)
        {
            GoNotice(board, jobs);
            Notice notice = screens.Notices[0].Notice;
            screens.Notices[0].Content = null;
            Save(name, Draw(notice.Root, size.Width / scale, size.Height / scale));
            Leave();
        }

        /// <summary>Takes all windows of this part of the test away.</summary>
        static void Leave()
        {
            line.Jobs.Clear();
            computer.PressKey();
            For(700);
        }

        static void CardPictures(string name, string longName, Job[] jobs)
        {
            GoNotice("https://jobs.example.org", jobs);
            computer.MoveMouse();
            beam.Touched();
            For(10);
            OnDesk("card-" + name, screens.CardWindow, false);
            Click(screens.CardWindow, "Someone else");
            OnDesk("card-search-empty-" + name, screens.CardWindow, false);
            TextBox box = Parts<TextBox>(screens.CardWindow).Single();
            box.Text = "ro";
            Key(box, System.Windows.Input.Key.Down);
            OnDesk("card-search-" + name, screens.CardWindow, false);
            box.Text = longName;
            Pump();
            OnDesk("card-search-not-in-list-" + name, screens.CardWindow, false);
            beam.PickName(longName);
            Pump();
            OnDesk("card-thanks-long-name-" + name, screens.CardWindow, false);
            For(10);
            beam.OpenCard();
            Pump();
            OnDesk("card-from-icon-long-name-" + name, screens.CardWindow, false);
            Click(screens.CardWindow, "Keep it free until tomorrow");
            OnDesk("card-keep-" + name, screens.CardWindow, false);
            Leave();
        }

        static void QuestionPictures(string name, string longName)
        {
            Start();
            For(1800 + 12);
            OnDesk("question-" + name, screens.QuestionWindow, true);
            Leave();
            beam.PickName(longName);
            For(9);
            For(1800 - 9 + 291.5);
            OnDesk("question-0-09-long-name-" + name, screens.QuestionWindow, true);
            Button done = Parts<Button>(screens.QuestionWindow).First(b => (string)b.Content == "I’m done");
            Point before = done.TranslatePoint(new Point(), screens.QuestionWindow);
            computer.MoveMouse();
            For(0.5);
            Say(done.TranslatePoint(new Point(), screens.QuestionWindow) == before, "`I’m done` stays below the mouse when the text of the question changes");
            OnDesk("question-answered-" + name, screens.QuestionWindow, true);
            Leave();
            GoNotice("https://jobs.example.org", new[] { Fakes.Job("a-1", "x", "y") });
            line.Jobs.Clear();
            For(6);
            OnDesk("message-jobs-done-" + name, screens.MessageWindow, false);
            Leave();
        }

        static void MenuPicture(string name)
        {
            if (scale != 1) return; // Windows draws the menu, with the scale of this computer
            Start();
            beam.Tick();
            beam.PickName("Dee Ito");
            System.Windows.Forms.ContextMenuStrip menu = screens.Menu.Strip;
            menu.Show(100, 100);
            Pump();
            using (var bitmap = new System.Drawing.Bitmap(menu.Width, menu.Height))
            {
                menu.DrawToBitmap(bitmap, new System.Drawing.Rectangle(0, 0, menu.Width, menu.Height));
                bitmap.Save(Path.Combine(folder, "menu.png"));
            }
            menu.Close();
            using (System.Drawing.Icon icon = TrayIcon.Draw(64))
            using (System.Drawing.Bitmap bitmap = icon.ToBitmap()) bitmap.Save(Path.Combine(folder, "icon.png"));
            Leave();
        }

        static DrawingVisual Draw(FrameworkElement root, double width, double height)
        {
            root.Measure(new Size(width, height));
            root.Arrange(new Rect(0, 0, width, height));
            root.UpdateLayout();
            var visual = new DrawingVisual();
            using (DrawingContext draw = visual.RenderOpen()) draw.DrawRectangle(new VisualBrush(root), null, new Rect(0, 0, width, height));
            return visual;
        }

        /// <summary>A card over an invented desktop, at the place where the program puts it.</summary>
        static void OnDesk(string name, Floating window, bool center)
        {
            if (!window.IsVisible) throw new InvalidOperationException(name + ": the window does not show");
            Pump();
            var content = (FrameworkElement)window.Content;
            Size card = window.RenderSize;
            double width = size.Width / scale, height = size.Height / scale, bar = 40;
            double x = center ? (width - card.Width) / 2 : width - card.Width + 36 - 28, y = center ? (height - bar - card.Height) / 2 : height - bar - card.Height + 52 - 28;
            var visual = new DrawingVisual();
            using (DrawingContext draw = visual.RenderOpen())
            {
                draw.DrawRectangle(new LinearGradientBrush(Color.FromRgb(0x39, 0x58, 0x6A), Color.FromRgb(0x1F, 0x36, 0x44), 60), null, new Rect(0, 0, width, height));
                draw.DrawRectangle(new SolidColorBrush(Color.FromRgb(0xEE, 0xF1, 0xF3)), null, new Rect(width * 0.08, height * 0.08, width * 0.62, height * 0.72));
                draw.DrawRectangle(new SolidColorBrush(Color.FromRgb(0x16, 0x26, 0x2F)), null, new Rect(0, height - bar, width, bar));
                draw.DrawRectangle(new VisualBrush(content) { Stretch = Stretch.None, AlignmentX = AlignmentX.Left, AlignmentY = AlignmentY.Top, ViewboxUnits = BrushMappingMode.Absolute, Viewbox = new Rect(0, 0, card.Width, card.Height) },
                    null, new Rect(x, y, card.Width, card.Height));
            }
            Save(name, visual);
        }

        static void Save(string name, Visual visual)
        {
            var bitmap = new RenderTargetBitmap((int)size.Width, (int)size.Height, 96 * scale, 96 * scale, PixelFormats.Pbgra32);
            bitmap.Render(visual);
            var png = new PngBitmapEncoder { Frames = { BitmapFrame.Create(bitmap) } };
            using (FileStream file = File.Create(Path.Combine(folder, name + ".png"))) png.Save(file);
            report.Add("picture " + name);
        }
    }
}
