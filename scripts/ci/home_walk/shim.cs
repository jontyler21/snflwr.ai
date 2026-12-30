// Makes ollama.exe and nvidia-smi.exe on Windows: each calls stand_in.py with its own
// name. A .cmd file would not do, because Python starts programs without a shell.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;

static class Shim
{
    static string Quote(string text)
    {
        return "\"" + text.Replace("\"", "\\\"") + "\"";
    }

    static int Main(string[] args)
    {
        string self = Process.GetCurrentProcess().MainModule.FileName;
        string[] command = File.ReadAllLines(Path.ChangeExtension(self, ".txt"));
        string[] words = { "-I", command[1], Path.GetFileNameWithoutExtension(self) };
        var start = new ProcessStartInfo(command[0]);
        start.UseShellExecute = false;
        start.Arguments = string.Join(" ", words.Concat(args).Select(Quote));
        using (Process child = Process.Start(start))
        {
            child.WaitForExit();
            return child.ExitCode;
        }
    }
}
