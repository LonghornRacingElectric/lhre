using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;

namespace Lhre.Beam
{
    /// <summary>What the full screen says while our jobs run (notice.xaml).</summary>
    sealed class Notice
    {
        const int MostCells = 128;
        const double Width = 600; // of the right column in notice.xaml
        static readonly Brush Busy = new SolidColorBrush(Color.FromRgb(0x3A, 0x9F, 0xD0)), Empty = new SolidColorBrush(Color.FromArgb(0x1C, 0xFF, 0xFF, 0xFF));

        public readonly FrameworkElement Root = Look.Layout("notice.xaml");
        readonly UniformGrid cells;
        readonly StackPanel jobs;
        readonly TextBlock cpu, memory, gpu, gpuName, lastUsed;
        string jobsShown;

        public Notice(string board)
        {
            cells = Look.Part<UniformGrid>(Root, "Cells");
            jobs = Look.Part<StackPanel>(Root, "Jobs");
            cpu = Look.Part<TextBlock>(Root, "Cpu");
            memory = Look.Part<TextBlock>(Root, "Memory");
            gpu = Look.Part<TextBlock>(Root, "Gpu");
            gpuName = Look.Part<TextBlock>(Root, "GpuName");
            lastUsed = Look.Part<TextBlock>(Root, "LastUsed");
            Look.Visible(Look.Part<StackPanel>(Root, "How"), board != null);
            if (board == null) return;
            // The address as people type it.
            Look.Part<TextBlock>(Root, "Address").Text = board.Substring(board.IndexOf("://") + 3) + "/how";
            Look.Part<System.Windows.Shapes.Path>(Root, "Code").Data = Code(board + "/how", 185);
        }

        /// <summary>The QR code in a square, with the white edge of 4 modules that a reader needs.</summary>
        static Geometry Code(string text, double side)
        {
            bool[,] code = Qr.Make(text);
            int size = code.GetLength(0);
            double module = Math.Floor(side / (size + 8)), edge = (side - module * size) / 2;
            var group = new GeometryGroup();
            for (int y = 0; y < size; y++)
                for (int x = 0; x < size; x++)
                    if (code[y, x]) group.Children.Add(new RectangleGeometry(new Rect(edge + x * module, edge + y * module, module, module)));
            group.Freeze();
            return group;
        }

        public void Show(View view)
        {
            int count = Math.Max(1, Math.Min(MostCells, view.Threads));
            while (cells.Children.Count < count)
                cells.Children.Add(new Border { Height = 36.5, Margin = new Thickness(3.5), CornerRadius = new CornerRadius(3) });
            int busy = (int)Math.Round(view.Busy / view.Threads * count);
            for (int i = 0; i < count; i++) ((Border)cells.Children[i]).Background = i < busy ? Busy : Empty;

            cpu.Text = Math.Round(view.Busy) + " of " + view.Threads + " threads";
            // People know the computer by the number on its memory: 256 GB are 256 x 1024 x 1024 x 1024 bytes.
            memory.Text = Math.Round(view.MemoryUsed / (1 << 30)) + " of " + Math.Round(view.MemoryTotal / (1 << 30)) + " GB";
            Look.Visible(gpu, view.Gpu != null);
            Look.Visible(gpuName, view.Gpu != null);
            gpu.Text = Math.Round(view.Gpu ?? 0) + "%";
            lastUsed.Text = view.LastUsed ?? "";
            ShowJobs(view);
        }

        void ShowJobs(View view)
        {
            // Three jobs fit with two lines for each title, and four with one line. Of more, it names three.
            bool many = view.Jobs.Count > 3;
            var lines = view.Jobs.Take(view.Jobs.Count == 4 ? 4 : 3).Select(j => new[] { j.Title, j.Person, Words.End(j.EndKind, j.EndHigh, view.Now, view.Zone) }).ToList();
            string key = string.Join("\n", lines.Select(l => string.Join("\t", l))) + "\n" + view.Jobs.Count;
            if (key == jobsShown) return;
            jobsShown = key;
            jobs.Children.Clear();
            foreach (string[] line in lines)
            {
                jobs.Children.Add(Line(line[0], 25, 34, Brushes.White, many ? 1 : 2, jobs.Children.Count == 0 ? 0 : 14));
                jobs.Children.Add(Who(line[1], line[2]));
            }
            if (view.Jobs.Count > lines.Count)
                jobs.Children.Add(Line("and " + (view.Jobs.Count - lines.Count) + " more", 25, 34, Brushes.White, 1, 14));
        }

        /// <summary>The person and the end. A very long name gets shorter, and the end never does.</summary>
        static UIElement Who(string person, string end)
        {
            var quiet = (Brush)Application.Current.Resources["Quiet"];
            TextBlock who = Line(person, 22, 30, quiet, 1, 0), until = Line((person != "" && end != "" ? ", " : "") + end, 22, 30, quiet, 1, 0);
            until.Measure(new Size(double.PositiveInfinity, double.PositiveInfinity));
            who.MaxWidth = Math.Max(0, Width - until.DesiredSize.Width);
            return new StackPanel { Orientation = Orientation.Horizontal, Children = { who, until } };
        }

        static TextBlock Line(string text, double size, double height, Brush color, int lines, double above)
        {
            var line = new TextBlock
            {
                Text = text, FontSize = size, LineHeight = height, LineStackingStrategy = LineStackingStrategy.BlockLineHeight, Foreground = color,
                TextWrapping = lines > 1 ? TextWrapping.Wrap : TextWrapping.NoWrap, TextTrimming = TextTrimming.CharacterEllipsis,
                MaxHeight = lines * height, Margin = new Thickness(0, above, 0, 0)
            };
            line.SetResourceReference(TextBlock.FontFamilyProperty, "Body");
            return line;
        }
    }
}
