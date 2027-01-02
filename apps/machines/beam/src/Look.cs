using System;
using System.IO;
using System.Windows;
using System.Windows.Markup;
using System.Windows.Media;

namespace Lhre.Beam
{
    /// <summary>Reads the layouts (*.xaml) and the fonts that are inside the program.</summary>
    static class Look
    {
        public static void Prepare()
        {
            if (Application.Current == null) new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
            // The screens change a few times an hour. Without this, the graphics driver holds memory all day.
            RenderOptions.ProcessRenderMode = System.Windows.Interop.RenderMode.SoftwareOnly;
            ResourceDictionary all = Application.Current.Resources;
            all["Head"] = Font("LHR Head", "Segoe UI");
            all["Body"] = Font("LHR Body", "Segoe UI");
            all["Strong"] = Font("LHR Strong", "Segoe UI");
            all["Number"] = Font("LHR Number", "Consolas");
            all.MergedDictionaries.Add((ResourceDictionary)Load("look.xaml"));
        }

        // Our fonts have only Latin letters. Windows draws the others with the second one.
        static FontFamily Font(string name, string second)
        {
            return new FontFamily(new Uri("pack://application:,,,/"), "./fonts/#" + name + ", " + second);
        }

        static object Load(string name)
        {
            using (Stream stream = typeof(Look).Assembly.GetManifestResourceStream(name)) return XamlReader.Load(stream);
        }

        public static FrameworkElement Layout(string name)
        {
            return (FrameworkElement)Load(name);
        }

        public static T Part<T>(FrameworkElement root, string name) where T : class
        {
            var part = root.FindName(name) as T;
            if (part == null) throw new InvalidOperationException("the layout has no " + typeof(T).Name + " with the name " + name);
            return part;
        }

        public static void Visible(UIElement part, bool yes)
        {
            part.Visibility = yes ? Visibility.Visible : Visibility.Collapsed;
        }
    }
}
