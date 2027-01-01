using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;

namespace Lhre.Beam
{
    /// <summary>A card that floats over the work of a person. It never takes the keyboard by itself.</summary>
    sealed class Floating : Window
    {
        const double Side = 36, Under = 52; // the room for the shadow in look.xaml
        const double Gap = 28;              // from the edge of the screen to the card
        const int Sized = 5; // WM_SIZE
        readonly bool center;
        Monitor monitor;

        public Floating(FrameworkElement content, string title, bool center)
        {
            this.center = center;
            Content = content;
            Title = title;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.NoResize;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            SizeToContent = SizeToContent.WidthAndHeight;
            ShowInTaskbar = false;
            ShowActivated = false;
            Topmost = true;
            // Out of sight until the size is known.
            Left = Top = -20000;
            DpiChanged += delegate { Place(); };
            // Alt+F4 would end the window for good.
            Closing += (sender, closing) => closing.Cancel = true;
        }

        protected override void OnSourceInitialized(EventArgs e)
        {
            base.OnSourceInitialized(e);
            ((HwndSource)PresentationSource.FromVisual(this)).AddHook((IntPtr window, int message, IntPtr w, IntPtr l, ref bool handled) =>
            {
                // Not the event SizeChanged, because that comes while the window still has its old size.
                if (message == Sized) Place();
                return IntPtr.Zero;
            });
        }

        public void ShowOn(Monitor where)
        {
            if (IsVisible) return;
            monitor = where;
            Show();
            Place();
        }

        void Place()
        {
            IntPtr window = new WindowInteropHelper(this).Handle;
            Win32.Rect now;
            if (window == IntPtr.Zero || !Win32.GetWindowRect(window, out now)) return;
            int width = now.Right - now.Left, height = now.Bottom - now.Top;
            double scale = monitor.Scale;
            int x = center ? (monitor.WorkLeft + monitor.WorkRight - width) / 2 : (int)(monitor.WorkRight - width + (Side - Gap) * scale);
            int y = center ? (monitor.WorkTop + monitor.WorkBottom - height) / 2 : (int)(monitor.WorkBottom - height + (Under - Gap) * scale);
            Win32.SetWindowPos(window, Win32.Topmost, x, y, 0, 0, Win32.NoSize | Win32.NoActivate);
        }
    }

    /// <summary>The notice on one monitor.</summary>
    sealed class NoticeWindow : Window
    {
        const int HitTest = 0x84, Transparent = -1;
        public readonly Notice Notice;
        public readonly Monitor Monitor;

        public NoticeWindow(Monitor monitor, string board)
        {
            Monitor = monitor;
            Notice = new Notice(board);
            Content = Notice.Root;
            Title = "Team jobs run on this computer";
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.NoResize;
            ShowInTaskbar = false;
            ShowActivated = false;
            Topmost = true;
            Background = Brushes.Black;
            Left = Top = -20000;
        }

        protected override void OnSourceInitialized(EventArgs e)
        {
            base.OnSourceInitialized(e);
            ((HwndSource)PresentationSource.FromVisual(this)).AddHook(Hook);
        }

        static IntPtr Hook(IntPtr window, int message, IntPtr w, IntPtr l, ref bool handled)
        {
            // The mouse goes to the catcher below. So one window sees all input, also after the notice is gone.
            handled = message == HitTest;
            return handled ? new IntPtr(Transparent) : IntPtr.Zero;
        }

        public IntPtr Handle { get { return new WindowInteropHelper(this).Handle; } }

        /// <summary>Puts the notice over the whole monitor. It runs again and again, because Windows changes the
        /// size of a window when it comes to a monitor with another scale.</summary>
        public void Fill()
        {
            Win32.Rect now;
            if (Win32.GetWindowRect(Handle, out now) && now.Left == Monitor.Left && now.Top == Monitor.Top && now.Right == Monitor.Right && now.Bottom == Monitor.Bottom) return;
            Win32.SetWindowPos(Handle, Win32.Topmost, Monitor.Left, Monitor.Top, Monitor.Right - Monitor.Left, Monitor.Bottom - Monitor.Top, Win32.NoActivate);
        }
    }

    /// <summary>An invisible window below the notice, on all monitors. It gets the key or the click that wakes the
    /// computer, and keeps it until the person lets go. So that key does nothing in a program that was open.</summary>
    sealed class Catcher : System.Windows.Forms.NativeWindow
    {
        const int Popup = unchecked((int)0x80000000), Layered = 0x80000, ToolWindow = 0x80, AlwaysOnTop = 8;
        const int SetCursorMessage = 0x20, MouseMove = 0x200;
        readonly Func<long> mouse;
        readonly Action<string> touched;
        readonly long start;
        readonly IntPtr before;
        bool hideCursor = true;

        public Catcher(List<Monitor> monitors, Func<long> mouse, Action<string> touched)
        {
            this.mouse = mouse;
            this.touched = touched;
            start = mouse();
            before = Win32.GetForegroundWindow();
            int left = monitors.Min(m => m.Left), top = monitors.Min(m => m.Top);
            CreateHandle(new System.Windows.Forms.CreateParams
            {
                Caption = "Team jobs", X = left, Y = top, Width = monitors.Max(m => m.Right) - left, Height = monitors.Max(m => m.Bottom) - top,
                Style = Popup, ExStyle = Layered | ToolWindow | AlwaysOnTop
            });
            // 1 of 255: nobody sees it. With 0, the mouse would go through it.
            Win32.SetLayeredWindowAttributes(Handle, 0, 1, 2);
            Win32.SetWindowPos(Handle, Win32.Topmost, 0, 0, 0, 0, Win32.NoMove | Win32.NoSize | Win32.ShowIt | Win32.NoActivate);
            TakeKeyboard();
        }

        /// <summary>Windows refuses this for 200 s after the last input to another program. So it runs again and again.</summary>
        public void TakeKeyboard()
        {
            if (Win32.GetForegroundWindow() == Handle) return;
            Win32.SetForegroundWindow(Handle);
            Win32.SetFocus(Handle);
        }

        /// <summary>The notice is gone. The mouse shows again.</summary>
        public void Uncover()
        {
            if (!hideCursor) return;
            hideCursor = false;
            Win32.SetCursor(Win32.LoadCursorW(IntPtr.Zero, new IntPtr(32512)));
        }

        public void Release()
        {
            // Back to the program that was open, and before this window goes, because after that Windows may refuse
            // it. If somebody chose another program by now, leave it alone.
            if (Win32.GetForegroundWindow() == Handle) Win32.SetForegroundWindow(before);
            DestroyHandle();
        }

        static string Spot(long at)
        {
            return (int)(at >> 32) + "," + (int)at;
        }

        protected override void WndProc(ref System.Windows.Forms.Message message)
        {
            int kind = message.Msg;
            if (kind == SetCursorMessage && hideCursor)
            {
                Win32.SetCursor(IntPtr.Zero);
                message.Result = new IntPtr(1);
                return;
            }
            // Windows sends a mouse move also when only a window moved.
            bool move = kind == MouseMove && mouse() != start;
            bool click = kind > MouseMove && kind <= 0x20E, key = kind >= 0x100 && kind <= 0x109, finger = kind >= 0x245 && kind <= 0x247;
            if (click) Win32.SetCapture(Handle); // also the button going up comes here
            if (move || click || key || finger)
                touched(move ? "a mouse move from " + Spot(start) + " to " + Spot(mouse()) : (click ? "a click" : key ? "a key" : "a finger") + " (message " + kind.ToString("x") + ")");
            if (!key && !click) base.WndProc(ref message);
        }
    }
}
