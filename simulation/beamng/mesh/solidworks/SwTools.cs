// Small SOLIDWORKS helpers, compiled by PowerShell Add-Type on white-canyon.
// Late-bound PowerShell COM calls fail on the SOLIDWORKS type library, so the
// casts and by-reference arguments live here in C#.
using System;
using System.IO;
using System.Text;
using System.Runtime.InteropServices;
using SolidWorks.Interop.sldworks;

public static class SwLoader
{
    // The interop DLL is not in the GAC. Resolve it from the SOLIDWORKS folder.
    public static void Init(string dll)
    {
        AppDomain.CurrentDomain.AssemblyResolve += (o, a) =>
            a.Name.StartsWith("SolidWorks.Interop.sldworks") ? System.Reflection.Assembly.LoadFrom(dll) : null;
    }
}

public static class SwTools
{
    static SldWorks Attach() { return (SldWorks)Marshal.GetActiveObject("SldWorks.Application"); }

    static ModelDoc2 Open(SldWorks sw, string path, StringBuilder log)
    {
        sw.CloseDoc(Path.GetFileName(path));
        sw.CloseDoc(Path.GetFileNameWithoutExtension(path));
        int type = path.EndsWith(".sldasm", StringComparison.OrdinalIgnoreCase) ? 2 : 1;
        int e = 0, w = 0;
        var m = (ModelDoc2)sw.OpenDoc6(path, type, 3 /* silent + read-only */, "", ref e, ref w);
        log.AppendLine("open errors=" + e + " warnings=" + w);
        if (m == null) throw new Exception("open failed: " + path);
        return m;
    }

    public static string Probe(string inPath, string outDir)
    {
        var log = new StringBuilder();
        var sw = Attach();
        log.AppendLine("SW revision: " + sw.RevisionNumber());
        var model = Open(sw, inPath, log);
        log.AppendLine("length unit: " + model.LengthUnit);
        var asm = model as AssemblyDoc;
        if (asm != null)
        {
            asm.ResolveAllLightWeightComponents(false);
            object[] all = (object[])asm.GetComponents(false);
            int missing = 0, supp = 0;
            foreach (Component2 c in all)
            {
                if (c.GetSuppression2() == 0) supp++;
                if (!File.Exists(c.GetPathName()))
                {
                    missing++;
                    if (missing <= 12) log.AppendLine("  missing: " + c.Name2 + " | " + c.GetPathName());
                }
            }
            log.AppendLine("all components: " + all.Length + "  missing files: " + missing + "  suppressed: " + supp);
            object[] top = (object[])asm.GetComponents(true);
            log.AppendLine("top-level: " + top.Length);
            foreach (Component2 c in top)
            {
                string t = "";
                var x = c.Transform2;
                if (x != null)
                {
                    var a = (double[])x.ArrayData;
                    t = string.Format("{0:F1},{1:F1},{2:F1}", a[9] * 1000, a[10] * 1000, a[11] * 1000);
                }
                log.AppendLine("  [" + c.GetSuppression2() + "] " + c.Name2 + " | t_mm=" + t + " | " + c.GetPathName());
            }
        }
        string bas = Path.Combine(outDir, Path.GetFileNameWithoutExtension(inPath));
        foreach (var ext in new[] { ".glb", ".3mf", ".wrl", ".step", ".stl" })
        {
            int e = 0, w = 0;
            string ok;
            try { ok = model.Extension.SaveAs(bas + ext, 0, 3, null, ref e, ref w).ToString(); }
            catch (Exception ex) { ok = "exception " + ex.Message; }
            long sz = File.Exists(bas + ext) ? new FileInfo(bas + ext).Length : -1;
            log.AppendLine("save " + ext + " ok=" + ok + " errors=" + e + " warnings=" + w + " bytes=" + sz);
        }
        sw.CloseDoc(model.GetTitle());
        log.AppendLine("done");
        return log.ToString();
    }

    // Export one document to each extension. Returns a log of results.
    public static string Export(string inPath, string outDir, string exts)
    {
        var log = new StringBuilder();
        var sw = Attach();
        var model = Open(sw, inPath, log);
        var asm = model as AssemblyDoc;
        if (asm != null) asm.ResolveAllLightWeightComponents(false);
        string bas = Path.Combine(outDir, Path.GetFileNameWithoutExtension(inPath));
        foreach (var ext in exts.Split(','))
        {
            int e = 0, w = 0;
            string ok;
            try { ok = model.Extension.SaveAs(bas + ext, 0, 3, null, ref e, ref w).ToString(); }
            catch (Exception ex) { ok = "exception " + ex.Message; }
            long sz = File.Exists(bas + ext) ? new FileInfo(bas + ext).Length : -1;
            log.AppendLine("  save " + ext + " ok=" + ok + " errors=" + e + " bytes=" + sz);
        }
        sw.CloseDoc(model.GetTitle());
        return log.ToString();
    }
}
