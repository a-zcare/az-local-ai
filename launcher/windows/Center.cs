using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("AZ AI Center")]
[assembly: AssemblyVersion("3.0.0.0")]
[assembly: AssemblyFileVersion("3.0.0.0")]

internal static class Center
{
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string shell = Path.Combine(Environment.SystemDirectory,
                @"WindowsPowerShell\v1.0\powershell.exe");
            string script = Path.Combine(root, "launcher.ps1");
            var start = new ProcessStartInfo(shell,
                "-NoProfile -STA -ExecutionPolicy Bypass -File \"" + script + "\"" +
                (Array.IndexOf(args, "--smoke-test") >= 0 ? " -SmokeTest" : ""));
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            using (Process child = Process.Start(start))
            {
                child.WaitForExit();
                return child.ExitCode;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "AZ AI Center", MessageBoxButtons.OK,
                MessageBoxIcon.Error);
            return 1;
        }
    }
}
