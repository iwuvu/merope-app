// Merope.exe: the Windows launcher and first-run setup window.
//  - Set up: starts Merope with the venv's pythonw (no console), logging to data\merope.log; does nothing but show
//    her window if she is already running.
//  - Not set up yet (no .venv or no voice model): a setup window (WinForms, no console anywhere) runs
//    scripts\setup_win.ps1 hidden and shows its @@STEP/@@PCT/@@INFO lines as steps and a progress bar, then
//    offers the Claude sign-in (claude auth login: only the browser opens) and starts Merope.
// Build: launcher\build.ps1. The exe must sit in Merope's folder (next to .venv and merope\).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Management;
using System.Text;
using System.Windows.Forms;
using Microsoft.Win32;

static class MeropeLauncher
{
    public static string Root;

    [STAThread]
    static int Main(string[] args)
    {
        Root = Path.GetDirectoryName(Application.ExecutablePath);
        if (!EnsureCodeFolder()) return 1;
        bool setUp = File.Exists(Path.Combine(Root, @".venv\Scripts\pythonw.exe")) &&
                     File.Exists(Path.Combine(Root, @"models\kokoro-v1.0.onnx"));
        bool forceSetup = Array.IndexOf(args, "--setup") >= 0;
        if (!setUp || forceSetup)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var form = new SetupForm();
            Application.Run(form);
            if (form.StartWhenClosed) StartMerope();
            return 0;
        }
        StartMerope();
        return 0;
    }

    public static string WithLocalBin(string path)
    {
        // Claude Code's installer puts claude.exe in %USERPROFILE%\.local\bin and adds it to the user PATH,
        // which a process started before the install doesn't see yet.
        string bin = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), @".local\bin");
        return path.IndexOf(bin, StringComparison.OrdinalIgnoreCase) >= 0 ? path : bin + ";" + path;
    }

    // Python imports `merope` case-sensitively even on Windows, but copying into an existing "Merope" folder keeps
    // the old capital M. Repair the name (two renames: Windows won't rename to a case-only change in one step).
    static bool EnsureCodeFolder()
    {
        string found = null;
        try
        {
            foreach (string d in Directory.GetDirectories(Root))
            {
                string name = Path.GetFileName(d);
                if (name == "merope") return true;
                if (string.Equals(name, "merope", StringComparison.OrdinalIgnoreCase)) found = d;
            }
        }
        catch { }
        if (found == null)
        {
            MessageBox.Show("Merope's program files are missing: there's no \"merope\" folder next to Merope.exe.\n\n" +
                            "Looked in: " + Root + "\n\nRun Merope_Setup.exe again to repair it.",
                            "Merope", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return false;
        }
        try
        {
            string tmp = Path.Combine(Root, "merope_tmp_" + Guid.NewGuid().ToString("N").Substring(0, 6));
            Directory.Move(found, tmp);
            Directory.Move(tmp, Path.Combine(Root, "merope"));
            return true;
        }
        catch (Exception e)
        {
            MessageBox.Show("Merope's program folder is named \"" + Path.GetFileName(found) + "\" but must be \"merope\" " +
                            "(lowercase), and I couldn't rename it: " + e.Message + "\n\nClose Merope everywhere and open it " +
                            "again, or rename the folder by hand:\n" + found, "Merope", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return false;
        }
    }

    public static void StartMerope()
    {
        var copies = RunningCopies();
        var others = copies.FindAll(c => !IsOurs(c));
        if (others.Count > 0)
        {
            var answer = MessageBox.Show(
                "Another Merope is already running from:\n" + FolderOf(others[0]) + "\n\n" +
                "Two copies fight over the push-to-talk key, the microphone and the overlay.\n\n" +
                "Close it and start this one (" + Root + ")?", "Merope",
                MessageBoxButtons.YesNo, MessageBoxIcon.Question);
            if (answer != DialogResult.Yes) return;
            foreach (var c in others)
            {
                try { Process.GetProcessById(c.Pid).Kill(); } catch { }
            }
            System.Threading.Thread.Sleep(1500);
            copies = copies.FindAll(c => IsOurs(c));
        }
        if (copies.Count > 0)
        {
            try
            {
                Directory.CreateDirectory(Path.Combine(Root, "data"));
                File.WriteAllText(Path.Combine(Root, @"data\open.request"), "chat");
            }
            catch { }
            return;
        }
        string pythonw = Path.Combine(Root, @".venv\Scripts\pythonw.exe");
        string code = "import os,sys;os.chdir(r'" + Root + "');sys.path.insert(0,r'" + Root + "');" +
                      "os.makedirs('data',exist_ok=True);" +
                      "f=open('data/merope.log','a',buffering=1,encoding='utf-8');sys.stdout=sys.stderr=f;" +
                      "import runpy;runpy.run_module('merope.main',run_name='__main__',alter_sys=True)";
        var psi = new ProcessStartInfo(pythonw, "-c \"" + code + "\"")
        {
            WorkingDirectory = Root,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        psi.EnvironmentVariables["PATH"] = WithLocalBin(psi.EnvironmentVariables["PATH"] ?? "");
        long logStart = 0;
        string log = Path.Combine(Root, @"data\merope.log");
        try { if (File.Exists(log)) logStart = new FileInfo(log).Length; } catch { }
        var proc = Process.Start(psi);
        // Never fail silently: a Merope that quits within seconds shows why.
        if (proc != null && proc.WaitForExit(9000))
        {
            string tail = "";
            try
            {
                using (var fs = new FileStream(log, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    fs.Seek(Math.Max(logStart, fs.Length - 3000), SeekOrigin.Begin);
                    tail = new StreamReader(fs).ReadToEnd().Trim();
                }
            }
            catch { }
            if (tail.Length > 1200) tail = "..." + tail.Substring(tail.Length - 1200);
            MessageBox.Show("Merope couldn't start.\n\n" + (tail.Length > 0 ? tail : "(no log output)") +
                            "\n\nFull log: " + log + "\nRunning Merope_Setup.exe again repairs most problems.",
                            "Merope", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    public class Copy { public int Pid; public string Exe; public string Cmd; }

    // Every running Merope process (main or overlay), from any folder. A venv start shows two pythonw.exe per copy
    // (the .venv launcher stub and the real Python): that's normal, not a second copy.
    public static List<Copy> RunningCopies()
    {
        var list = new List<Copy>();
        try
        {
            using (var s = new ManagementObjectSearcher(
                "SELECT ProcessId, ExecutablePath, CommandLine FROM Win32_Process WHERE Name='python.exe' OR Name='pythonw.exe'"))
            {
                foreach (ManagementObject p in s.Get())
                {
                    string cl = p["CommandLine"] as string;
                    if (cl == null || (cl.IndexOf("merope.main") < 0 && cl.IndexOf("merope.fx") < 0)) continue;
                    list.Add(new Copy { Pid = Convert.ToInt32(p["ProcessId"]), Exe = p["ExecutablePath"] as string ?? "", Cmd = cl });
                }
            }
        }
        catch { }
        return list;
    }

    static bool IsOurs(Copy c)
    {
        return c.Cmd.IndexOf(Root, StringComparison.OrdinalIgnoreCase) >= 0 ||
               c.Exe.IndexOf(Root, StringComparison.OrdinalIgnoreCase) >= 0;
    }

    static string FolderOf(Copy c)
    {
        var m = System.Text.RegularExpressions.Regex.Match(c.Cmd, @"chdir\(r'([^']+)'\)");
        if (m.Success) return m.Groups[1].Value;
        int v = c.Exe.IndexOf(@"\.venv\", StringComparison.OrdinalIgnoreCase);
        if (v > 0) return c.Exe.Substring(0, v);
        v = c.Cmd.IndexOf(@"\.venv\", StringComparison.OrdinalIgnoreCase);
        if (v > 0) return c.Cmd.Substring(0, v).Trim('"', ' ');
        return c.Exe;
    }
}

class SetupForm : Form
{
    public bool StartWhenClosed;

    static readonly Color Ink = Color.FromArgb(32, 30, 40);
    static readonly Color Soft = Color.FromArgb(110, 106, 120);
    static readonly Color Accent = Color.FromArgb(255, 201, 92);
    static readonly Color Good = Color.FromArgb(46, 160, 90);
    static readonly Color Bad = Color.FromArgb(200, 60, 60);

    readonly string[][] steps = {
        new[] { "python", "Python" },
        new[] { "packages", "Merope's building blocks" },
        new[] { "voice", "Her voice" },
        new[] { "ears", "Speech recognition" },
        new[] { "claude", "Claude Code" },
    };
    readonly Dictionary<string, Label> marks = new Dictionary<string, Label>();
    readonly Dictionary<string, Label> names = new Dictionary<string, Label>();

    Panel welcome, install, signin;
    Label title, subtitle, status;
    ProgressBar bar;
    TextBox log, keyBox;
    CheckBox atLogin;
    Button primary, secondary, details;
    Process proc;
    string phase = "welcome";
    string current;
    bool failed;
    readonly StringBuilder warnings = new StringBuilder();
    Timer poll;

    public SetupForm()
    {
        Text = "Set up Merope";
        Font = new Font("Segoe UI", 10f);
        BackColor = Color.White;
        ForeColor = Ink;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(600, 500);
        AutoScaleMode = AutoScaleMode.Dpi;
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

        var pic = new PictureBox { Location = new Point(28, 26), Size = new Size(56, 56), SizeMode = PictureBoxSizeMode.Zoom };
        try
        {
            string png = Path.Combine(MeropeLauncher.Root, @"merope\assets\merope.png");
            if (File.Exists(png)) pic.Image = Image.FromFile(png);
            else if (Icon != null) pic.Image = Icon.ToBitmap();
        }
        catch { }
        Controls.Add(pic);
        title = new Label { Text = "Welcome to Merope", Font = new Font("Segoe UI Semibold", 17f), AutoSize = true, Location = new Point(98, 26) };
        subtitle = new Label { Text = "Let's get her ready. This happens once.", ForeColor = Soft, AutoSize = true, Location = new Point(100, 62) };
        Controls.Add(title);
        Controls.Add(subtitle);

        BuildWelcome();
        BuildInstall();
        BuildSignin();

        primary = new Button { Text = "Install", Size = new Size(150, 38), Location = new Point(422, 444), FlatStyle = FlatStyle.Flat, BackColor = Accent, Font = new Font("Segoe UI Semibold", 10f) };
        primary.FlatAppearance.BorderSize = 0;
        primary.Click += (s, e) => OnPrimary();
        secondary = new Button { Text = "Cancel", Size = new Size(110, 38), Location = new Point(302, 444), FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(240, 239, 244) };
        secondary.FlatAppearance.BorderSize = 0;
        secondary.Click += (s, e) => OnSecondary();
        details = new Button { Text = "Show details", Size = new Size(120, 38), Location = new Point(28, 444), FlatStyle = FlatStyle.Flat, BackColor = Color.White, ForeColor = Soft, Visible = false };
        details.FlatAppearance.BorderSize = 0;
        details.Click += (s, e) => { log.Visible = !log.Visible; details.Text = log.Visible ? "Hide details" : "Show details"; };
        Controls.Add(primary);
        Controls.Add(secondary);
        Controls.Add(details);
        AcceptButton = primary;
        Show("welcome");
        FormClosing += (s, e) =>
        {
            if (phase == "install" && proc != null && !proc.HasExited)
            {
                if (MessageBox.Show(this, "Stop the setup? You can start it again by opening Merope.", "Merope",
                                    MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) { e.Cancel = true; return; }
                KillTree(proc.Id);
            }
        };
    }

    Panel NewPage()
    {
        var p = new Panel { Location = new Point(28, 104), Size = new Size(544, 326), Visible = false };
        Controls.Add(p);
        return p;
    }

    void BuildWelcome()
    {
        welcome = NewPage();
        var intro = new Label
        {
            Text = "Merope installs her own Python, her voice and speech recognition into this folder. " +
                   "It takes about 10-20 minutes and 3 GB, and needs no admin rights. You can keep using your PC meanwhile.",
            Location = new Point(0, 0), Size = new Size(544, 70), ForeColor = Ink,
        };
        welcome.Controls.Add(intro);
        var keyLabel = new Label { Text = "GitHub key for automatic updates (optional)", Location = new Point(0, 92), AutoSize = true, Font = new Font("Segoe UI Semibold", 10f) };
        keyBox = new TextBox { Location = new Point(0, 118), Size = new Size(544, 28), UseSystemPasswordChar = true };
        var keyHelp = new LinkLabel
        {
            Text = "Get a key: GitHub > Settings > Developer settings > Fine-grained tokens, repository iwuvu/Merope, Contents: read-only.",
            Location = new Point(0, 150), Size = new Size(544, 40), LinkColor = Color.FromArgb(70, 90, 200), ForeColor = Soft,
        };
        keyHelp.LinkArea = new LinkArea(0, 10);
        keyHelp.LinkClicked += (s, e) => OpenUrl("https://github.com/settings/personal-access-tokens/new");
        atLogin = new CheckBox { Text = "Start Merope when I sign in to Windows", Location = new Point(0, 206), AutoSize = true, Checked = true };
        welcome.Controls.Add(keyLabel);
        welcome.Controls.Add(keyBox);
        welcome.Controls.Add(keyHelp);
        welcome.Controls.Add(atLogin);
        bool git = Directory.Exists(Path.Combine(MeropeLauncher.Root, @"..\.git"));
        if (git)
        {   // a git checkout updates with git's own sign-in: no key needed
            keyLabel.Visible = keyBox.Visible = keyHelp.Visible = false;
            atLogin.Location = new Point(0, 92);
        }
    }

    void BuildInstall()
    {
        install = NewPage();
        int y = 0;
        foreach (var st in steps)
        {
            var m = new Label { Text = "○", Location = new Point(0, y), Size = new Size(28, 26), ForeColor = Soft, Font = new Font("Segoe UI Symbol", 12f) };
            var n = new Label { Text = st[1], Location = new Point(30, y + 2), AutoSize = true, ForeColor = Soft };
            marks[st[0]] = m;
            names[st[0]] = n;
            install.Controls.Add(m);
            install.Controls.Add(n);
            y += 32;
        }
        bar = new ProgressBar { Location = new Point(0, y + 12), Size = new Size(544, 10), Style = ProgressBarStyle.Marquee, MarqueeAnimationSpeed = 30 };
        status = new Label { Location = new Point(0, y + 30), Size = new Size(544, 40), ForeColor = Soft, AutoEllipsis = true };
        log = new TextBox
        {
            Location = new Point(0, 0), Size = new Size(544, 320), Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
            Font = new Font("Consolas", 8.5f), Visible = false, BackColor = Color.FromArgb(248, 247, 250),
        };
        install.Controls.Add(bar);
        install.Controls.Add(status);
        install.Controls.Add(log);
        log.BringToFront();
    }

    Label signinText;

    void BuildSignin()
    {
        signin = NewPage();
        signinText = new Label
        {
            Text = "Merope answers with your Claude plan. Click \"Sign in to Claude\": your browser opens, you sign in there, " +
                   "and this window moves on by itself.\n\nYou can also do it later in Merope's Settings > Models.",
            Location = new Point(0, 0), Size = new Size(544, 120),
        };
        signin.Controls.Add(signinText);
    }

    void Show(string p)
    {
        phase = p;
        welcome.Visible = p == "welcome";
        install.Visible = p == "install";
        signin.Visible = p == "signin";
        details.Visible = p == "install";
        if (p == "welcome") { primary.Text = "Install"; secondary.Text = "Cancel"; }
        if (p == "install")
        {
            title.Text = "Setting up Merope";
            subtitle.Text = "About 10-20 minutes. She starts by herself at the end.";
            primary.Text = "Please wait"; primary.Enabled = false; secondary.Text = "Cancel";
        }
        if (p == "signin")
        {
            title.Text = "Sign in to Claude";
            subtitle.Text = "Almost done.";
            primary.Text = "Sign in to Claude"; primary.Enabled = true; secondary.Text = "Skip for now";
        }
        if (p == "done")
        {
            signin.Visible = true;
            title.Text = "Merope is ready";
            subtitle.Text = warnings.Length > 0 ? "Ready, with a note below." : "Hold Right Ctrl and talk to her.";
            signinText.Text = "She'll say hi and walk you through 3 quick things: your sound, your voice, and how she shows you things on screen.\n\n" +
                              "Windows may ask once to let her use the microphone: allow it.\n\n" +
                              "She keeps herself up to date: new versions arrive by themselves." +
                              (warnings.Length > 0 ? "\n\n" + warnings.ToString().Trim() : "");
            primary.Text = "Start Merope"; primary.Enabled = true; secondary.Text = "Close";
        }
    }

    void OnPrimary()
    {
        if (phase == "welcome") { SaveChoices(); Show("install"); RunSetup(); }
        else if (phase == "install" && failed) { Show("install"); RunSetup(); }
        else if (phase == "signin") SignIn();
        else if (phase == "done") { StartWhenClosed = true; Close(); }
    }

    void OnSecondary()
    {
        if (phase == "signin") { StopPoll(); Show("done"); return; }
        Close();
    }

    void SaveChoices()
    {
        try
        {
            Directory.CreateDirectory(Path.Combine(MeropeLauncher.Root, "data"));
            string key = keyBox.Text.Trim();
            if (key.Length > 0) File.WriteAllText(Path.Combine(MeropeLauncher.Root, @"data\github-token"), key);
            using (var k = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", true))
            {
                if (atLogin.Checked) k.SetValue("Merope", "\"" + Application.ExecutablePath + "\"");
                else if (k.GetValue("Merope") != null) k.DeleteValue("Merope");
            }
        }
        catch (Exception e) { warnings.AppendLine("Couldn't save a setting: " + e.Message); }
    }

    // ------------------------------------------------------------------------------------------ the setup script
    void RunSetup()
    {
        failed = false;
        foreach (var st in steps) Mark(st[0], "○", Soft);
        string script = Path.Combine(MeropeLauncher.Root, @"scripts\setup_win.ps1");
        var psi = new ProcessStartInfo("powershell.exe", "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + script + "\"")
        {
            WorkingDirectory = MeropeLauncher.Root,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };
        psi.EnvironmentVariables["PATH"] = MeropeLauncher.WithLocalBin(psi.EnvironmentVariables["PATH"] ?? "");
        proc = new Process { StartInfo = psi, EnableRaisingEvents = true };
        proc.OutputDataReceived += (s, e) => { if (e.Data != null) BeginInvoke(new Action(() => OnLine(e.Data))); };
        proc.ErrorDataReceived += (s, e) => { if (e.Data != null) BeginInvoke(new Action(() => AddLog(e.Data))); };
        proc.Exited += (s, e) => BeginInvoke(new Action(OnExit));
        proc.Start();
        proc.BeginOutputReadLine();
        proc.BeginErrorReadLine();
    }

    void AddLog(string line)
    {
        if (log.TextLength > 200000) log.Text = log.Text.Substring(100000);
        log.AppendText(line + Environment.NewLine);
    }

    void Mark(string id, string glyph, Color c)
    {
        Label m, n;
        if (marks.TryGetValue(id, out m)) { m.Text = glyph; m.ForeColor = c; }
        if (names.TryGetValue(id, out n)) n.ForeColor = c == Soft ? Soft : Ink;
    }

    void OnLine(string line)
    {
        if (!line.StartsWith("@@")) { AddLog(line); return; }
        int sp = line.IndexOf(' ');
        string tag = sp < 0 ? line : line.Substring(0, sp);
        string rest = sp < 0 ? "" : line.Substring(sp + 1);
        switch (tag)
        {
            case "@@STEP":
                current = rest; Mark(rest, "●", Accent);
                bar.Style = ProgressBarStyle.Marquee; status.Text = ""; break;
            case "@@DONE":
                Mark(rest, "✓", Good); break;
            case "@@PCT":
                int pct;
                if (int.TryParse(rest, out pct)) { bar.Style = ProgressBarStyle.Continuous; bar.Value = Math.Max(0, Math.Min(100, pct)); }
                break;
            case "@@INFO":
                AddLog(rest);
                if (rest.Trim().Length > 0) status.Text = rest.Trim(); break;
            case "@@WARN":
                AddLog("! " + rest); warnings.AppendLine(rest); break;
            case "@@FAIL":
                failed = true; AddLog("FAILED: " + rest);
                if (current != null) Mark(current, "✕", Bad);
                status.ForeColor = Bad; status.Text = rest; break;
            case "@@OK":
                break;
        }
    }

    void OnExit()
    {
        bar.Style = ProgressBarStyle.Continuous;
        if (failed || proc.ExitCode != 0)
        {
            failed = true;
            title.Text = "Setup stopped";
            subtitle.Text = "Check your internet connection, then try again. Pieces already done are kept.";
            if (status.Text.Length == 0) { status.ForeColor = Bad; status.Text = "The setup stopped (code " + proc.ExitCode + ")."; }
            primary.Text = "Try again"; primary.Enabled = true; secondary.Text = "Close";
            return;
        }
        bar.Value = 100;
        status.ForeColor = Soft;
        if (ClaudeSignedIn() == false) Show("signin"); else Show("done");
    }

    // ------------------------------------------------------------------------------------------ Claude sign-in
    static string ClaudeExe()
    {
        string local = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), @".local\bin\claude.exe");
        if (File.Exists(local)) return local;
        foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
        {
            try
            {
                foreach (string n in new[] { "claude.exe", "claude.cmd" })
                {
                    string p = Path.Combine(dir.Trim(), n);
                    if (File.Exists(p)) return p;
                }
            }
            catch { }
        }
        return null;
    }

    static ProcessStartInfo Hidden(string exe, string args)
    {
        var psi = new ProcessStartInfo(exe, args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true };
        foreach (var k in new[] { "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE" })
            if (psi.EnvironmentVariables.ContainsKey(k)) psi.EnvironmentVariables.Remove(k);
        if (exe.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase))
        {
            psi.FileName = Environment.GetEnvironmentVariable("COMSPEC") ?? "cmd.exe";
            psi.Arguments = "/c \"\"" + exe + "\" " + args + "\"";
        }
        return psi;
    }

    // null: Claude Code isn't installed (nothing to sign in to here)
    static bool? ClaudeSignedIn()
    {
        string exe = ClaudeExe();
        if (exe == null) return null;
        try
        {
            using (var p = Process.Start(Hidden(exe, "auth status")))
            {
                string o = p.StandardOutput.ReadToEnd();
                p.WaitForExit(20000);
                return o.Replace(" ", "").Contains("\"loggedIn\":true");
            }
        }
        catch { return null; }
    }

    void SignIn()
    {
        string exe = ClaudeExe();
        if (exe == null) { Show("done"); return; }
        try { Process.Start(Hidden(exe, "auth login")); }
        catch (Exception e) { signinText.Text = "Couldn't start the sign-in: " + e.Message; return; }
        primary.Enabled = false;
        primary.Text = "Waiting for the browser...";
        signinText.Text = "Finish signing in in your browser. This window moves on by itself.";
        poll = new Timer { Interval = 2500 };
        int ticks = 0;
        poll.Tick += (s, e) =>
        {
            ticks++;
            if (ClaudeSignedIn() == true) { StopPoll(); Show("done"); }
            else if (ticks > 120) { StopPoll(); primary.Enabled = true; primary.Text = "Sign in to Claude"; signinText.Text = "No sign-in yet. Try again, or skip and sign in later in Settings > Models."; }
        };
        poll.Start();
    }

    void StopPoll() { if (poll != null) { poll.Stop(); poll.Dispose(); poll = null; } }

    static void OpenUrl(string url)
    {
        try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); } catch { }
    }

    static void KillTree(int pid)
    {
        try
        {
            using (var s = new ManagementObjectSearcher("SELECT ProcessId FROM Win32_Process WHERE ParentProcessId=" + pid))
                foreach (ManagementObject c in s.Get()) KillTree(Convert.ToInt32(c["ProcessId"]));
            Process.GetProcessById(pid).Kill();
        }
        catch { }
    }
}
