using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Reflection;
using System.Windows.Forms;

namespace Lhre.Beam
{
    /// <summary>The menu of the icon near the clock.</summary>
    sealed class IconMenu
    {
        public readonly ContextMenuStrip Strip = new ContextMenuStrip();
        public string Head { get; private set; }
        readonly ToolStripMenuItem head, done, who;

        /// <summary>`open` shows a page of the jobs board. It is null without one.</summary>
        public IconMenu(Beam beam, Action<string> open)
        {
            head = Add(null);
            head.Enabled = false;
            Strip.Items.Add(new ToolStripSeparator());
            done = Add(beam.Done);
            done.Text = "I’m done";
            who = Add(beam.OpenCard);
            if (open == null) return;
            Strip.Items.Add(new ToolStripSeparator());
            Add(() => open("")).Text = "Jobs board";
            Add(() => open("/how")).Text = "How this works";
        }

        ToolStripMenuItem Add(Action click)
        {
            var item = new ToolStripMenuItem();
            if (click != null) item.Click += delegate { click(); };
            Strip.Items.Add(item);
            return item;
        }

        public void Show(View view)
        {
            Head = view.Person != null ? view.Person + " has this computer"
                : view.KeptUntil != null ? "No team jobs before " + Words.Time(view.KeptUntil.Value, view.Now, view.Zone)
                : view.Mode == Mode.Free ? "Nobody uses this computer" : "Nobody has claimed this computer";
            // In a menu, one & would underline the next letter.
            head.Text = Head.Replace("&", "&&");
            done.Enabled = view.Mode != Mode.Free;
            who.Text = view.Person == null ? "Pick your name..." : "Someone else has it now...";
        }
    }

    /// <summary>The icon itself.</summary>
    sealed class TrayIcon
    {
        const int LongestTip = 63; // Windows throws above it
        readonly NotifyIcon icon;

        public TrayIcon(IconMenu menu)
        {
            icon = new NotifyIcon { Icon = Draw(SystemInformation.SmallIconSize.Width), ContextMenuStrip = menu.Strip, Visible = true };
            // Windows opens the menu only for the right button, and most people try the left one first.
            MethodInfo open = typeof(NotifyIcon).GetMethod("ShowContextMenu", BindingFlags.Instance | BindingFlags.NonPublic);
            icon.MouseUp += (sender, mouse) =>
            {
                if (mouse.Button == MouseButtons.Left) open.Invoke(icon, null);
            };
        }

        public void Show(string head)
        {
            string tip = head.Length > LongestTip ? head.Substring(0, LongestTip) : head;
            if (icon.Text != tip) icon.Text = tip;
        }

        /// <summary>A white L on a blue square, as in the drawings.</summary>
        internal static Icon Draw(int size)
        {
            using (var bitmap = new Bitmap(size, size))
            {
                using (Graphics draw = Graphics.FromImage(bitmap))
                using (var blue = new SolidBrush(Color.FromArgb(0, 0x5F, 0x86)))
                using (var shape = new GraphicsPath())
                {
                    draw.SmoothingMode = SmoothingMode.AntiAlias;
                    float s = size / 16f, r = 6 * s;
                    shape.AddArc(0, 0, r, r, 180, 90);
                    shape.AddArc(size - r, 0, r, r, 270, 90);
                    shape.AddArc(size - r, size - r, r, r, 0, 90);
                    shape.AddArc(0, size - r, r, r, 90, 90);
                    shape.CloseFigure();
                    draw.FillPath(blue, shape);
                    draw.FillRectangle(Brushes.White, 5 * s, 3 * s, 2.2f * s, 10 * s);
                    draw.FillRectangle(Brushes.White, 5 * s, 10.8f * s, 6.5f * s, 2.2f * s);
                }
                return Icon.FromHandle(bitmap.GetHicon()); // it lives as long as the program
            }
        }
    }
}
