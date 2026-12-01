// Install Toolkit.exe - a small Windows installer. It downloads the newest Toolkit release from GitHub, checks it
// against the SHA-256 in latest.json, and installs it (just for this user, no admin rights needed).
// Nothing is built on this PC. To build from the code instead, use Install Toolkit.bat.
// Built by the "Install Toolkit launcher" GitHub Action:
//   csc /target:winexe /win32icon:app\assets\icon.ico /r:System.IO.Compression.dll
//       /r:System.IO.Compression.FileSystem.dll /out:"Install Toolkit.exe" app\setup\InstallToolkit.cs
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Install Toolkit")]
[assembly: AssemblyDescription("Installs Toolkit")]
[assembly: AssemblyProduct("Toolkit")]
[assembly: AssemblyVersion("2.0.0.0")]
[assembly: AssemblyFileVersion("2.0.0.0")]

static class Program
{
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

    [STAThread]
    static void Main()
    {
        try { SetProcessDPIAware(); } catch { }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new InstallerForm());
    }
}

class InstallerForm : Form
{
    const string Repo = "JemIsaac/Tool-Kit";
    const string AppId = "{9F06DF32-7E05-443B-AE90-9988E4680DEE}_is1";   // the Inno Setup AppId
    static readonly string ReleasesUrl = "https://github.com/" + Repo + "/releases/latest";
    static readonly string LatestJson = "https://github.com/" + Repo + "/releases/latest/download/latest.json";
    static readonly string InstalledExe = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Toolkit\Toolkit.exe");

    static readonly Color Accent = Color.FromArgb(37, 99, 235);
    static readonly Color Ink = Color.FromArgb(17, 24, 39);
    static readonly Color Muted = Color.FromArgb(100, 110, 125);
    static readonly Color Bad = Color.FromArgb(185, 28, 28);

    readonly float s;   // DPI scale
    readonly Label title, subtitle, status, detail;
    readonly ProgressBar bar;
    readonly Button primary, secondary;
    readonly LinkLabel link;

    string version, zipName, sha256, workDir, linkUrl = "https://github.com/" + Repo;
    WebClient web;
    string phase = "";          // "", "find", "download", "check", "install"
    bool done, cancelled;

    public InstallerForm()
    {
        using (Graphics g = CreateGraphics()) s = g.DpiX / 96f;
        Text = "Install Toolkit";
        Font = new Font("Segoe UI", 9.75f);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.White;
        ClientSize = new Size(S(540), S(330));
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

        // header
        Panel header = new Panel { Bounds = new Rectangle(0, 0, S(540), S(104)), BackColor = Color.FromArgb(246, 248, 251) };
        Controls.Add(header);
        PictureBox logo = new PictureBox { Bounds = new Rectangle(S(28), S(26), S(52), S(52)), SizeMode = PictureBoxSizeMode.Zoom };
        try { logo.Image = new Icon(Icon, S(64), S(64)).ToBitmap(); } catch { }
        header.Controls.Add(logo);
        title = new Label { Text = "Toolkit", AutoSize = true, Location = new Point(S(94), S(24)),
                            Font = new Font("Segoe UI Semibold", 17f), ForeColor = Ink, BackColor = Color.Transparent };
        header.Controls.Add(title);
        subtitle = new Label { Text = "Free media tools for Windows", AutoSize = true, Location = new Point(S(96), S(62)),
                               ForeColor = Muted, BackColor = Color.Transparent };
        header.Controls.Add(subtitle);
        Controls.Add(new Label { Bounds = new Rectangle(0, S(104), S(540), 1), BackColor = Color.FromArgb(229, 231, 235) });

        // body
        status = new Label { Bounds = new Rectangle(S(28), S(128), S(484), S(48)), ForeColor = Ink,
                             Font = new Font("Segoe UI", 11f), Text = "Looking for the latest version..." };
        Controls.Add(status);
        bar = new ProgressBar { Bounds = new Rectangle(S(28), S(184), S(484), S(10)), Style = ProgressBarStyle.Marquee,
                                MarqueeAnimationSpeed = 30 };
        Controls.Add(bar);
        detail = new Label { Bounds = new Rectangle(S(28), S(202), S(484), S(40)), ForeColor = Muted,
                             Text = "Installs just for you. No admin rights needed." };
        Controls.Add(detail);

        // footer
        Controls.Add(new Label { Bounds = new Rectangle(0, S(264), S(540), 1), BackColor = Color.FromArgb(229, 231, 235) });
        link = new LinkLabel { Text = "github.com/" + Repo, AutoSize = true, Location = new Point(S(28), S(290)),
                               LinkColor = Muted, ActiveLinkColor = Accent, LinkBehavior = LinkBehavior.HoverUnderline };
        link.LinkClicked += delegate { Open(linkUrl); };
        Controls.Add(link);
        secondary = MakeButton("Cancel", false);
        secondary.Location = new Point(S(304), S(280));
        secondary.Click += delegate { Close(); };
        Controls.Add(secondary);
        primary = MakeButton("Install", true);
        primary.Location = new Point(S(412), S(280));
        primary.Enabled = false;
        primary.Click += OnPrimary;
        Controls.Add(primary);
        AcceptButton = primary;

        Shown += async delegate { await FindLatest(); };
        FormClosing += OnClosing;
    }

    int S(int v) { return (int)Math.Round(v * s); }

    Button MakeButton(string text, bool main)
    {
        Button b = new Button { Text = text, Size = new Size(S(100), S(34)), FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand };
        b.FlatAppearance.BorderSize = main ? 0 : 1;
        b.FlatAppearance.BorderColor = Color.FromArgb(209, 213, 219);
        b.BackColor = main ? Accent : Color.White;
        b.ForeColor = main ? Color.White : Ink;
        if (main) b.Font = new Font("Segoe UI Semibold", 9.75f);
        b.EnabledChanged += delegate { b.BackColor = !main ? Color.White : (b.Enabled ? Accent : Color.FromArgb(147, 176, 240)); };
        return b;
    }

    // ------------------------------------------------------------------ steps
    async Task FindLatest()
    {
        SetBusy("find", "Looking for the latest version...", null);
        try
        {
            string json;
            using (WebClient w = NewClient()) json = await w.DownloadStringTaskAsync(LatestJson);
            version = Field(json, "version");
            zipName = Field(json, "zip");
            sha256 = Field(json, "sha256");
            if (version == null || zipName == null || sha256 == null) throw new Exception("The release information is incomplete.");
        }
        catch (Exception e)
        {
            Fail("Couldn't reach GitHub to get Toolkit.", Reason(e) + " Check the internet connection and try again.");
            return;
        }
        title.Text = "Toolkit " + version;
        string installed = InstalledVersion();
        phase = "";
        bar.Style = ProgressBarStyle.Continuous;
        bar.Value = 0;
        if (installed == null)
        {
            status.Text = "Ready to install Toolkit " + version + ".";
            primary.Text = "Install";
        }
        else if (installed == version)
        {
            status.Text = "Toolkit " + version + " is already installed.";
            primary.Text = "Reinstall";
        }
        else
        {
            status.Text = (installed == "" ? "Toolkit is installed." : "Toolkit " + installed + " is installed.")
                          + " Version " + version + " is ready.";
            primary.Text = "Update";
        }
        detail.Text = "Installs just for you. No admin rights needed.";
        primary.Enabled = true;
        primary.Focus();
    }

    async void OnPrimary(object sender, EventArgs e)
    {
        if (done) { Open(InstalledExe); Close(); return; }
        if (version == null) { await FindLatest(); return; }
        await Install();
    }

    async Task Install()
    {
        primary.Enabled = false;
        cancelled = false;
        workDir = Path.Combine(Path.GetTempPath(), "ToolkitInstall-" + Guid.NewGuid().ToString("N").Substring(0, 8));
        Directory.CreateDirectory(workDir);
        string zipPath = Path.Combine(workDir, Path.GetFileName(zipName));
        string setupPath = Path.Combine(workDir, "Toolkit-Setup.exe");

        // 1. download
        SetBusy("download", "Downloading Toolkit " + version + "...", "Starting download...");
        bar.Style = ProgressBarStyle.Continuous;
        Stopwatch clock = Stopwatch.StartNew();
        try
        {
            using (web = NewClient())
            {
                web.DownloadProgressChanged += (o, a) =>
                {
                    long total = a.TotalBytesToReceive;
                    if (total > 0) bar.Value = (int)Math.Min(100, a.BytesReceived * 100 / total);
                    double secs = Math.Max(0.5, clock.Elapsed.TotalSeconds);
                    double rate = a.BytesReceived / secs;
                    string left = (total > 0 && rate > 0) ? " - about " + Eta((total - a.BytesReceived) / rate) + " left" : "";
                    detail.Text = Mb(a.BytesReceived) + (total > 0 ? " of " + Mb(total) : "") + "  (" + Mb((long)rate) + "/s)" + left;
                };
                await web.DownloadFileTaskAsync(new Uri("https://github.com/" + Repo + "/releases/latest/download/" + zipName), zipPath);
            }
        }
        catch (Exception e)
        {
            web = null;
            if (cancelled) return;
            Fail("The download didn't finish.", Reason(e) + " Try again in a moment.");
            return;
        }
        web = null;

        // 2. check it and unpack the installer
        SetBusy("check", "Checking the download...", "Making sure it arrived complete and unchanged.");
        string problem = await Task.Run(() => Unpack(zipPath, setupPath));
        if (problem != null) { Fail("The download couldn't be used.", problem); return; }

        // 3. install
        SetBusy("install", "Installing Toolkit " + version + "...", "This takes about a minute. Toolkit closes first if it's open.");
        int code;
        try
        {
            code = await Task.Run(() =>
            {
                ProcessStartInfo psi = new ProcessStartInfo(setupPath,
                    "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /TASKS=\"desktopicon\"");
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                using (Process p = Process.Start(psi)) { p.WaitForExit(); return p.ExitCode; }
            });
        }
        catch (Exception e) { Fail("Toolkit couldn't be installed.", Reason(e)); return; }
        Cleanup();
        if (code != 0) { Fail("Toolkit couldn't be installed (code " + code + ").", "Close Toolkit if it's open, then try again."); return; }

        // 4. done
        done = true;
        phase = "";
        bar.Style = ProgressBarStyle.Continuous;
        bar.Value = 100;
        status.ForeColor = Ink;
        status.Text = "Toolkit " + version + " is installed.";
        detail.Text = "Find it on your Desktop and in the Start menu. It keeps itself up to date.";
        secondary.Text = "Close";
        secondary.Enabled = true;
        primary.Text = "Open Toolkit";
        primary.Enabled = File.Exists(InstalledExe);
        primary.Focus();
    }

    string Unpack(string zipPath, string setupPath)
    {
        try
        {
            string actual;
            using (FileStream f = File.OpenRead(zipPath))
            using (SHA256 h = SHA256.Create())
                actual = BitConverter.ToString(h.ComputeHash(f)).Replace("-", "").ToLowerInvariant();
            if (actual != sha256.ToLowerInvariant())
                return "Its checksum doesn't match the release, so it wasn't used. Try again.";
            using (ZipArchive z = ZipFile.OpenRead(zipPath))
            {
                foreach (ZipArchiveEntry entry in z.Entries)
                {
                    string n = entry.Name.ToLowerInvariant();
                    if (n.EndsWith(".exe") && (n.Contains("install") || n.Contains("setup")))
                    {
                        entry.ExtractToFile(setupPath, true);
                        return null;          // the zip is still open here; Cleanup() removes it afterwards
                    }
                }
            }
            return "The release doesn't contain an installer.";
        }
        catch (Exception e) { return Reason(e); }
    }

    // ------------------------------------------------------------------ helpers
    void SetBusy(string step, string text, string sub)
    {
        phase = step;
        status.ForeColor = Ink;
        status.Text = text;
        if (sub != null) detail.Text = sub;
        detail.ForeColor = Muted;
        bar.Style = ProgressBarStyle.Marquee;
        secondary.Text = "Cancel";
        secondary.Enabled = step == "find" || step == "download";
    }

    void Fail(string text, string sub)
    {
        phase = "";
        Cleanup();
        bar.Style = ProgressBarStyle.Continuous;
        bar.Value = 0;
        status.ForeColor = Bad;
        status.Text = text;
        detail.Text = sub;
        primary.Text = "Try again";
        primary.Enabled = true;
        secondary.Text = "Close";
        link.Text = "Download it from GitHub instead";
        link.LinkColor = Accent;
        linkUrl = ReleasesUrl;
    }

    void OnClosing(object sender, FormClosingEventArgs e)
    {
        if (phase == "" || phase == "find") { Cleanup(); return; }
        if (phase != "download" || web == null)     // checking or installing: let it finish
        {
            e.Cancel = true;
            return;
        }
        if (MessageBox.Show(this, "Stop downloading Toolkit?", "Install Toolkit", MessageBoxButtons.YesNo,
                            MessageBoxIcon.Question) != DialogResult.Yes)
        {
            e.Cancel = true;
            return;
        }
        cancelled = true;
        try { web.CancelAsync(); } catch { }
        Cleanup();
    }

    void Cleanup()
    {
        if (workDir == null) return;
        try { Directory.Delete(workDir, true); } catch { }
    }

    static WebClient NewClient()
    {
        try { ServicePointManager.SecurityProtocol = (SecurityProtocolType)(3072 | 12288); }   // TLS 1.2 + 1.3
        catch { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072; }
        WebClient w = new WebClient();
        w.Headers[HttpRequestHeader.UserAgent] = "Toolkit-Installer";
        if (w.Proxy != null) w.Proxy.Credentials = CredentialCache.DefaultCredentials;   // school/work proxies
        return w;
    }

    static string InstalledVersion()
    {
        try
        {
            using (RegistryKey k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\" + AppId))
            {
                object v = k == null ? null : k.GetValue("DisplayVersion");
                if (v != null) return v.ToString();
            }
        }
        catch { }
        return File.Exists(InstalledExe) ? "" : null;
    }

    static string Field(string json, string name)
    {
        Match m = Regex.Match(json, "\"" + name + "\"\\s*:\\s*\"([^\"]*)\"");
        return m.Success ? m.Groups[1].Value : null;
    }

    static string Reason(Exception e)
    {
        while (e.InnerException != null) e = e.InnerException;
        string msg = e.Message.Trim();
        return msg.EndsWith(".") ? msg : msg + ".";
    }

    static string Mb(long bytes) { return (bytes / 1048576.0).ToString(bytes < 10485760 ? "0.0" : "0") + " MB"; }

    static string Eta(double secs)
    {
        if (secs < 60) return Math.Max(1, (int)secs) + " sec";
        return (int)Math.Ceiling(secs / 60) + " min";
    }

    static void Open(string target)
    {
        try { Process.Start(new ProcessStartInfo(target) { UseShellExecute = true }); } catch { }
    }
}
