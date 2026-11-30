// Install Toolkit.exe - double-click to build Toolkit from the "app" folder next to it and install it on this PC
// (no admin rights needed). It runs app\setup\install.ps1, which does the actual work.
// Built by the "Install Toolkit launcher" GitHub Action:
//   csc /target:exe /win32icon:app\assets\icon.ico /out:"Install Toolkit.exe" app\setup\InstallToolkit.cs
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;

[assembly: AssemblyTitle("Install Toolkit")]
[assembly: AssemblyDescription("Builds and installs Toolkit on this PC")]
[assembly: AssemblyProduct("Toolkit")]
[assembly: AssemblyVersion("1.0.0.0")]

static class InstallToolkit
{
    static int Main()
    {
        try { Console.Title = "Installing Toolkit"; } catch { }
        string top = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string setup = Path.Combine(top, @"app\setup");
        string script = Path.Combine(setup, "install.ps1");
        if (!File.Exists(script))
        {
            Console.WriteLine();
            Console.WriteLine("  Can't find app\\setup\\install.ps1.");
            Console.WriteLine("  Keep Install Toolkit in the Toolkit folder, next to the \"app\" folder.");
            Pause();
            return 1;
        }

        // install.ps1 works out its folder from this when it's run as a script block
        Environment.SetEnvironmentVariable("TK_SETUP", setup);
        Console.WriteLine();
        Console.WriteLine("  Starting the Toolkit installer...");

        // Same two ways as Install Toolkit.bat: as a script block first (gets round school script policies),
        // then as a file. install.ps1 exits 0 when it worked and 2 when it has already shown its own error.
        int code = Run("-NoProfile -ExecutionPolicy Bypass -Command \"& ([scriptblock]::Create([IO.File]::ReadAllText($env:TK_SETUP + '\\install.ps1')))\"");
        if (code == 0 || code == 2) return 0;

        Console.WriteLine();
        Console.WriteLine("  First method didn't work - trying another way...");
        code = Run("-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\"");
        if (code == 0 || code == 2) return 0;

        Console.WriteLine();
        Console.WriteLine("  ------------------------------------------------------------");
        Console.WriteLine("  The installer could not finish (code " + code + ").");
        Console.WriteLine("  The messages above say why, and a log is in app\\setup\\install-log.txt");
        Console.WriteLine("  ------------------------------------------------------------");
        Pause();
        return 1;
    }

    static int Run(string args)
    {
        string ps = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),
                                 @"WindowsPowerShell\v1.0\powershell.exe");
        if (!File.Exists(ps)) ps = "powershell.exe";
        ProcessStartInfo psi = new ProcessStartInfo(ps, args);
        psi.UseShellExecute = false;          // runs in this window, so its progress shows here
        try
        {
            using (Process p = Process.Start(psi))
            {
                p.WaitForExit();
                return p.ExitCode;
            }
        }
        catch (Exception e)
        {
            Console.WriteLine("  " + e.Message);
            return 1;
        }
    }

    static void Pause()
    {
        Console.WriteLine();
        Console.Write("  Press Enter to close");
        try { Console.ReadLine(); } catch { }
    }
}
