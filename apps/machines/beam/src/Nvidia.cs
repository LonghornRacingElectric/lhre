using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;

namespace Lhre.Beam
{
    /// <summary>The calls of the NVIDIA driver. Each one returns 0, or the number of an error.</summary>
    public interface INvidia : IDisposable
    {
        int Count(out uint count);
        int Name(uint card, out string name);
        int Util(uint card, out uint percent);
        int Memory(uint card, out ulong total, out ulong used);
        int Temperature(uint card, out uint degrees);
        string Words(int error);
    }

    /// <summary>The graphics cards, as `nvidia-smi` shows them. Windows does not give the temperature, and it counts
    /// the memory without the part that the driver keeps.</summary>
    public sealed class Nvidia
    {
        const int Again = 30; // readings, 5 minutes

        readonly Func<INvidia> open;
        INvidia driver;
        string why;
        int wait;

        /// <summary>`open` throws DllNotFoundException if this computer has no such driver.</summary>
        public Nvidia(Func<INvidia> open)
        {
            this.open = open;
        }

        /// <summary>The cards of Windows with the better values of the driver. It changes the given cards.</summary>
        public List<GraphicsCard> Read(List<GraphicsCard> windows)
        {
            List<GraphicsCard> ours = ReadDriver();
            var left = new List<GraphicsCard>(windows);
            // The two lists have no number in common, so the name says which cards are the same. What is left over
            // belongs together too, because each card of the driver is in Windows at most once.
            List<GraphicsCard> named = ours.Select(card => Take(left, c => c.Name == card.Name)).ToList();
            // These cards first, because the site shows the first one, and a card inside the processor is not it.
            List<GraphicsCard> all = ours.Select((card, i) => Join(card, named[i] ?? Take(left, c => true))).ToList();
            foreach (GraphicsCard card in left.Where(c => c.Nvidia && why != null)) card.Missing["temp"] = why;
            all.AddRange(left.OrderBy(c => !c.Nvidia));
            return all;
        }

        static GraphicsCard Take(List<GraphicsCard> left, Func<GraphicsCard, bool> which)
        {
            GraphicsCard found = left.FirstOrDefault(c => c.Nvidia && which(c));
            left.Remove(found);
            return found;
        }

        static GraphicsCard Join(GraphicsCard card, GraphicsCard windows)
        {
            if (windows == null) return card;
            card.Name = card.Name ?? windows.Name;
            card.Util = card.Util ?? windows.Util;
            card.Used = card.Used ?? windows.Used;
            card.Total = card.Total ?? windows.Total;
            if (card.Util != null) card.Missing.Remove("util");
            if (card.Used != null) card.Missing.Remove("mem_used");
            return card;
        }

        List<GraphicsCard> ReadDriver()
        {
            var cards = new List<GraphicsCard>();
            if (driver == null && wait-- > 0) return cards;
            uint count = 0;
            try
            {
                driver = driver ?? open();
                int error = driver.Count(out count);
                if (error != 0) throw new DllNotFoundException(Says(error));
            }
            catch (DllNotFoundException error)
            {
                // After an update of the driver, each call fails until the program loads the new one.
                why = error.Message;
                if (driver != null) driver.Dispose();
                driver = null;
                wait = Again - 1;
                return cards;
            }
            why = null;
            for (uint i = 0; i < count; i++) cards.Add(ReadCard(i));
            return cards;
        }

        GraphicsCard ReadCard(uint i)
        {
            var card = new GraphicsCard { Nvidia = true };
            string name;
            uint percent, degrees;
            ulong total, used;
            if (driver.Name(i, out name) == 0) card.Name = name;
            if (Good(card, "util", driver.Util(i, out percent))) card.Util = percent;
            if (Good(card, "temp", driver.Temperature(i, out degrees))) card.Temp = degrees;
            if (Good(card, "mem_used", driver.Memory(i, out total, out used)))
            {
                card.Total = total;
                // The largest number is the sign of the driver for a value that it does not have.
                if (used <= total) card.Used = used;
                else card.Missing["mem_used"] = "the NVIDIA driver does not give it";
            }
            return card;
        }

        bool Good(GraphicsCard card, string value, int error)
        {
            if (error != 0) card.Missing[value] = Says(error);
            return error == 0;
        }

        string Says(int error)
        {
            return "the NVIDIA driver says: " + driver.Words(error);
        }
    }

    /// <summary>nvml.dll, the library behind `nvidia-smi`. It comes with the driver.</summary>
    public sealed class NvidiaDriver : INvidia
    {
        const uint OnlySystem32 = 0x800; // where Windows looks for the files that nvml.dll needs
        const int NoFunction = 13;       // the number of the driver for a call that it does not know

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern IntPtr LoadLibraryExW(string file, IntPtr zero, uint flags);
        [DllImport("kernel32.dll")] static extern bool FreeLibrary(IntPtr library);
        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, BestFitMapping = false)] static extern IntPtr GetProcAddress(IntPtr library, string name);

        [StructLayout(LayoutKind.Sequential)]
        struct MemoryInfo { public uint Version; public ulong Total, Reserved, Free, Used; }

        [StructLayout(LayoutKind.Sequential)]
        struct Busy { public uint Percent, Memory; }

        delegate int Plain();
        delegate int ForCount(out uint count);
        delegate int ForCard(uint i, out IntPtr card);
        delegate int ForName(IntPtr card, byte[] name, uint length);
        delegate int ForBusy(IntPtr card, out Busy busy);
        delegate int ForMemory(IntPtr card, ref MemoryInfo memory);
        delegate int ForTemperature(IntPtr card, int sensor, out uint degrees);
        delegate IntPtr ForWords(int error);

        readonly IntPtr library;
        readonly Plain stop;
        readonly ForCount count;
        readonly ForCard cardAt;
        readonly ForName name;
        readonly ForBusy busy;
        readonly ForMemory memory;
        readonly ForTemperature temperature;
        readonly ForWords words;

        /// <summary>`file` is a full path. Not DllImport, because that looks first in the folder of this program,
        /// where everybody at the computer can put a file.</summary>
        public NvidiaDriver(string file)
        {
            library = LoadLibraryExW(file, IntPtr.Zero, OnlySystem32);
            if (library == IntPtr.Zero)
                throw new DllNotFoundException(Path.GetFileName(file) + " of the NVIDIA driver does not load: " + new Win32Exception(Marshal.GetLastWin32Error()).Message);
            var start = Find<Plain>("nvmlInit_v2");
            stop = Find<Plain>("nvmlShutdown");
            count = Find<ForCount>("nvmlDeviceGetCount_v2");
            cardAt = Find<ForCard>("nvmlDeviceGetHandleByIndex_v2");
            name = Find<ForName>("nvmlDeviceGetName");
            busy = Find<ForBusy>("nvmlDeviceGetUtilizationRates");
            memory = Find<ForMemory>("nvmlDeviceGetMemoryInfo_v2");
            temperature = Find<ForTemperature>("nvmlDeviceGetTemperature");
            words = Find<ForWords>("nvmlErrorString");
            int error = start == null || stop == null || count == null || cardAt == null ? NoFunction : start();
            if (error == 0) return;
            string says = Path.GetFileName(file) + " of the NVIDIA driver does not start: " + Words(error);
            FreeLibrary(library);
            throw new DllNotFoundException(says);
        }

        /// <summary>A call of the library, or null if this driver does not have it.</summary>
        T Find<T>(string call) where T : class
        {
            IntPtr at = GetProcAddress(library, call);
            return at == IntPtr.Zero ? null : Marshal.GetDelegateForFunctionPointer(at, typeof(T)) as T;
        }

        public int Count(out uint cards)
        {
            return count(out cards);
        }

        /// <summary>One call for one card.</summary>
        int On(uint i, object call, Func<IntPtr, int> run)
        {
            IntPtr card;
            if (call == null) return NoFunction;
            int error = cardAt(i, out card);
            return error != 0 ? error : run(card);
        }

        public int Name(uint i, out string text)
        {
            var bytes = new byte[96];
            int error = On(i, name, card => name(card, bytes, (uint)bytes.Length));
            text = Encoding.ASCII.GetString(bytes).TrimEnd('\0');
            return error;
        }

        public int Util(uint i, out uint percent)
        {
            var now = new Busy();
            int error = On(i, busy, card => busy(card, out now));
            percent = now.Percent;
            return error;
        }

        public int Memory(uint i, out ulong total, out ulong used)
        {
            var now = new MemoryInfo();
            now.Version = (uint)Marshal.SizeOf(now) | 2u << 24; // the library refuses another size or version
            int error = On(i, memory, card => memory(card, ref now));
            total = now.Total;
            used = now.Used;
            return error;
        }

        public int Temperature(uint i, out uint degrees)
        {
            uint now = 0;
            int error = On(i, temperature, card => temperature(card, 0, out now));
            degrees = now;
            return error;
        }

        public string Words(int error)
        {
            string text = words == null ? null : Marshal.PtrToStringAnsi(words(error));
            return text ?? "error " + error;
        }

        public void Dispose()
        {
            stop();
            FreeLibrary(library);
        }
    }
}
