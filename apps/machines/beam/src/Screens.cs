using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace Lhre.Beam
{
    /// <summary>All windows and the icon. It shows what the View says, and hands each click to Beam.</summary>
    public sealed class Screens : IScreens
    {
        const double Swallow = 0.5, SwallowMost = 5; // seconds

        readonly IComputer computer;
        readonly string board;
        readonly Action<string> log;
        readonly bool withIcon;
        internal readonly List<NoticeWindow> Notices = new List<NoticeWindow>();
        internal Catcher Catcher;
        internal Floating CardWindow, QuestionWindow, MessageWindow;
        internal IconMenu Menu;
        NameCard card;
        Question question;
        Beam beam;
        TrayIcon icon;
        double touchedAt;

        public Screens(IComputer computer, string board, Action<string> log, bool withIcon)
        {
            this.computer = computer;
            this.board = board;
            this.log = log;
            this.withIcon = withIcon;
        }

        /// <summary>Makes the windows. They stay out of sight until a View wants them.</summary>
        public void Use(Beam with)
        {
            beam = with;
            Look.Prepare();
            card = new NameCard(beam, () => CardWindow.Activate(), () => Open(""), board != null);
            CardWindow = new Floating(card.Root, "Claim this computer", false);
            question = new Question(beam);
            QuestionWindow = new Floating(question.Root, "Are you still using this computer?", true);
            FrameworkElement message = Look.Layout("message.xaml");
            Look.Part<TextBlock>(message, "Title").Text = "The team jobs are done";
            Look.Part<TextBlock>(message, "Text").Text = "Nothing of ours runs now. Anybody can use the computer.";
            MessageWindow = new Floating(message, "The team jobs are done", false);
            Menu = new IconMenu(beam, board == null ? (Action<string>)null : Open);
            if (withIcon) icon = new TrayIcon(Menu);
        }

        public void Run(Beam with)
        {
            // Else Windows Forms hides an error, or asks the person about it. We want it in the log, and a new start.
            System.Windows.Forms.Application.SetUnhandledExceptionMode(System.Windows.Forms.UnhandledExceptionMode.ThrowException);
            // Without this, the arrow keys do nothing in the menu of the icon.
            System.Windows.Forms.Integration.WindowsFormsHost.EnableWindowsFormsInterop();
            Use(with);
            var timer = new DispatcherTimer(DispatcherPriority.Send);
            timer.Tick += delegate { timer.Interval = TimeSpan.FromSeconds(beam.Tick()); };
            timer.Start();
            Application.Current.Run();
        }

        /// <summary>Opens the jobs board in the browser. The address comes only from the config.</summary>
        void Open(string page)
        {
            try
            {
                // Null means that a browser was open already.
                Process browser = Process.Start(new ProcessStartInfo(board + page) { UseShellExecute = true });
                if (browser != null) browser.Dispose();
            }
            catch (Win32Exception error) { log("cannot open the jobs board: " + error.Message); }
        }

        public void Show(View view)
        {
            ShowNotice(view);
            if (view.Card && !CardWindow.IsVisible) card.Reset();
            if (view.Card) card.Show(view);
            Toggle(CardWindow, view.Card);
            if (view.Question) question.Show(view);
            Toggle(QuestionWindow, view.Question);
            Toggle(MessageWindow, view.JobsDone);
            Menu.Show(view);
            if (icon != null) icon.Show(Menu.Head);
        }

        void Toggle(Floating window, bool show)
        {
            if (show) window.ShowOn(MonitorOfMouse());
            else if (window.IsVisible) window.Hide();
        }

        Monitor MonitorOfMouse()
        {
            long mouse = computer.Mouse;
            int x = (int)(mouse >> 32), y = (int)mouse;
            List<Monitor> all = computer.Monitors;
            return all.Where(m => x >= m.Left && x < m.Right && y >= m.Top && y < m.Bottom).Concat(all).FirstOrDefault();
        }

        void ShowNotice(View view)
        {
            if (view.Notice)
            {
                List<Monitor> monitors = computer.Monitors;
                // Somebody can switch a monitor on or off while the notice is there.
                if (monitors.Count > 0 && !monitors.SequenceEqual(Notices.Select(n => n.Monitor)))
                {
                    CloseNotices();
                    if (Catcher != null) Catcher.Release();
                    Catcher = new Catcher(monitors, () => computer.Mouse, Touched);
                    foreach (Monitor monitor in monitors)
                    {
                        var window = new NoticeWindow(monitor, board);
                        Notices.Add(window);
                        window.Notice.Show(view);
                        window.Show();
                    }
                }
                foreach (NoticeWindow window in Notices)
                {
                    window.Notice.Show(view);
                    window.Fill();
                }
                if (Catcher != null) Catcher.TakeKeyboard();
                touchedAt = view.Now;
                return;
            }
            CloseNotices();
            if (Catcher == null) return;
            Catcher.Uncover();
            // Keep the first key or click until the hand lets go, and a little longer: nobody aims at
            // something that appeared half a second ago.
            double since = view.Now - touchedAt;
            if (view.Mode == Mode.Hold && since < SwallowMost && (since < Swallow || computer.KeysAreDown)) return;
            Catcher.Release();
            Catcher = null;
        }

        void CloseNotices()
        {
            foreach (NoticeWindow window in Notices) window.Close();
            Notices.Clear();
        }

        void Touched(string how)
        {
            if (Notices.Count == 0) return;
            // First the screen, then all else.
            foreach (NoticeWindow window in Notices) Win32.ShowWindow(window.Handle, 0);
            touchedAt = computer.Now;
            log("the notice got " + how);
            beam.Touched();
        }
    }
}
