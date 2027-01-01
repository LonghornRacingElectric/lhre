using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace Lhre.Beam
{
    public struct Monitor
    {
        public int Left, Top, Right, Bottom;                 // in real pixels
        public int WorkLeft, WorkTop, WorkRight, WorkBottom; // without the taskbar
        public double Scale;                                 // 1.5 means 150%
    }

    static class Win32
    {
        [StructLayout(LayoutKind.Sequential)]
        public struct Rect { public int Left, Top, Right, Bottom; }

        [StructLayout(LayoutKind.Sequential)]
        public struct Point { public int X, Y; }

        [StructLayout(LayoutKind.Sequential)]
        struct InputInfo { public int Size; public uint Time; }

        [StructLayout(LayoutKind.Sequential)]
        public struct Memory
        {
            public int Size, Load;
            public ulong Total, Free, PageTotal, PageFree, VirtualTotal, VirtualFree, Extended;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct MonitorInfo { public int Size; public Rect All, Work; public int Flags; }

        delegate bool OnMonitor(IntPtr monitor, IntPtr dc, IntPtr rect, IntPtr data);

        [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref InputInfo info);
        [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr dc, IntPtr clip, OnMonitor call, IntPtr data);
        [DllImport("user32.dll")] static extern bool GetMonitorInfoW(IntPtr monitor, ref MonitorInfo info);
        [DllImport("shcore.dll")] static extern int GetDpiForMonitor(IntPtr monitor, int kind, out uint x, out uint y);
        [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
        [DllImport("user32.dll")] public static extern bool GetCursorPos(out Point point);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect rect);
        [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int w, int h, uint flags);
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr window, int how);
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr window);
        [DllImport("user32.dll")] public static extern bool SetLayeredWindowAttributes(IntPtr window, uint color, byte alpha, uint flags);
        [DllImport("user32.dll")] public static extern IntPtr SetCapture(IntPtr window);
        [DllImport("user32.dll")] public static extern IntPtr SetCursor(IntPtr cursor);
        [DllImport("user32.dll")] public static extern IntPtr LoadCursorW(IntPtr module, IntPtr name);
        [DllImport("user32.dll")] public static extern bool DestroyIcon(IntPtr icon);
        [DllImport("kernel32.dll")] public static extern uint GetActiveProcessorCount(ushort group);
        [DllImport("kernel32.dll")] public static extern bool GlobalMemoryStatusEx(ref Memory memory);
        [DllImport("ntdll.dll")] public static extern int NtQuerySystemInformation(int kind, IntPtr buffer, int size, out int needed);
        [DllImport("pdh.dll", CharSet = CharSet.Unicode)] public static extern int PdhOpenQueryW(string source, IntPtr user, out IntPtr query);
        [DllImport("pdh.dll", CharSet = CharSet.Unicode)] public static extern int PdhAddEnglishCounterW(IntPtr query, string path, IntPtr user, out IntPtr counter);
        [DllImport("pdh.dll")] public static extern int PdhCollectQueryData(IntPtr query);
        [DllImport("pdh.dll")] public static extern int PdhGetFormattedCounterArrayW(IntPtr counter, uint format, ref int size, ref int count, IntPtr items);

        public const uint NoSize = 1, NoMove = 2, NoActivate = 0x10, ShowIt = 0x40;
        public static readonly IntPtr Topmost = new IntPtr(-1);

        /// <summary>The tick count (ms, 32 bits) of the last mouse move or key in this session.</summary>
        public static uint LastInputTick()
        {
            var info = new InputInfo { Size = Marshal.SizeOf(typeof(InputInfo)) };
            if (!GetLastInputInfo(ref info)) throw new InvalidOperationException("Windows does not say when the last input was");
            return info.Time;
        }

        /// <summary>True while a mouse button or any key is down.</summary>
        public static bool AnyKeyDown()
        {
            for (int key = 1; key < 255; key++)
                if (GetAsyncKeyState(key) < 0) return true;
            return false;
        }

        public static List<Monitor> Monitors()
        {
            var found = new List<Monitor>();
            EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (handle, dc, rect, data) =>
            {
                var info = new MonitorInfo { Size = Marshal.SizeOf(typeof(MonitorInfo)) };
                uint x = 96, y;
                // A monitor can go away between the two calls.
                if (!GetMonitorInfoW(handle, ref info) || GetDpiForMonitor(handle, 0, out x, out y) != 0) return true;
                var monitor = new Monitor
                {
                    Left = info.All.Left, Top = info.All.Top, Right = info.All.Right, Bottom = info.All.Bottom,
                    WorkLeft = info.Work.Left, WorkTop = info.Work.Top, WorkRight = info.Work.Right, WorkBottom = info.Work.Bottom,
                    Scale = x / 96.0
                };
                // The main monitor comes first.
                found.Insert((info.Flags & 1) != 0 ? 0 : found.Count, monitor);
                return true;
            }, IntPtr.Zero);
            return found;
        }
    }
}
