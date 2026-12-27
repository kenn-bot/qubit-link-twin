using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: System.Reflection.AssemblyProduct("QLTwin")]
[assembly: System.Reflection.AssemblyTitle("QLTwin 量子测控台")]
[assembly: System.Reflection.AssemblyVersion("0.4.1.0")]

sealed class Dashboard : Form {
    const string Title = "QLTwin  ·  量子测控台";
    const string TitleEn = "QLTwin  ·  Qubit control and readout";
    bool english;
    string Local(string zh, string en) { return english ? en : zh; }
    string LanguagePath { get { return Path.Combine(home, "language.txt"); } }
    void SetLanguage(bool en, bool remember) {
        english = en;
        Text = Local(Title, TitleEn);
        status.Text = "QLTwin\r\n\r\n" + Local("正在加载离线仿真引擎…", "Loading offline simulator…");
        if (!remember) return;
        try { File.WriteAllText(LanguagePath, en ? "en" : "zh-CN"); }
        catch (IOException) { /* Keep the selection for this session. */ }
        catch (UnauthorizedAccessException) {}
    }
    readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
    readonly Label status = new Label {
        Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
        ForeColor = Color.FromArgb(72, 225, 204), BackColor = Color.FromArgb(12, 25, 46),
        Font = new Font("Microsoft YaHei UI", 15), Text = "QLTwin\r\n\r\n正在加载离线仿真引擎…"
    };
    readonly bool smoke;
    readonly string home, results;
    Process engine;
    bool closing, busy, stationBusy;
    int exitCode = 1;

    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);

    [STAThread]
    static int Main(string[] args) {
        bool test = Array.IndexOf(args, "--smoke-test") >= 0;
        bool first;
        using (var mutex = new Mutex(true, test ? @"Local\QLTwin.Test" : @"Local\QLTwin.App", out first)) {
            if (!first) {
                foreach (var other in Process.GetProcessesByName("QLTwin")) {
                    var h = other.MainWindowHandle;
                    if (h == IntPtr.Zero || (other.MainWindowTitle != Title && other.MainWindowTitle != TitleEn)) continue;
                    if (IsIconic(h)) ShowWindow(h, 9);
                    SetForegroundWindow(h);
                    break;
                }
                return test ? 2 : 0;
            }
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            try {
                using (var app = new Dashboard(test)) {
                    Application.Run(app);
                    return app.exitCode;
                }
            } catch (Exception ex) {
                if (!test) MessageBox.Show(ex.Message, Title);
                return 1;
            }
        }
    }

    Dashboard(bool test) {
        smoke = test;
        home = test ? Path.Combine(Path.GetTempPath(), "QLTwin-smoke") :
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "QLTwin");
        results = Path.Combine(home, "outputs");
        Directory.CreateDirectory(results);
        bool en = false;
        try { en = File.Exists(LanguagePath) && File.ReadAllText(LanguagePath).Trim() == "en"; }
        catch (IOException) {}
        catch (UnauthorizedAccessException) {}
        SetLanguage(en, false);
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        var work = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(work.Width, 1420), Math.Min(work.Height, 930));
        if (work.Width <= 1440 || work.Height <= 930) WindowState = FormWindowState.Maximized;
        MinimumSize = new Size(800, 540);
        Controls.Add(view);
        Controls.Add(status);
        status.BringToFront();
        Shown += Start;
        FormClosing += (s, e) => {
            if (stationBusy && !closing && !smoke) {
                MessageBox.Show(this, Local("联合测控正在执行。请等待当前操作结束，必要时通过台架硬件停止输出。",
                    "An instrument operation is running. Wait for it to finish. Use the bench hardware to stop output if needed."), Text);
                e.Cancel = true;
                return;
            }
            if (busy && !smoke && !closing && MessageBox.Show(
                Local("仿真还在运行。退出会中断本次计算，可能留下不完整的报告。确定退出吗？",
                    "A simulation is running. Closing now will stop it and may leave an incomplete report. Exit?"), Text,
                MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes) {
                e.Cancel = true;
                return;
            }
            closing = true;
        };
        FormClosed += (s, e) => {
            if (engine == null) return;
            if (!engine.HasExited) {
                engine.StandardInput.Close();
                if (!engine.WaitForExit(3000) && !engine.HasExited) engine.Kill();
            }
            engine.Dispose();
        };
    }

    void Fail(string message) {
        if (closing) return;
        closing = true;
        exitCode = 1;
        File.WriteAllText(Path.Combine(home, "startup.log"), message);
        if (!smoke) MessageBox.Show(this, message + Local("\r\n日志目录  ", "\r\nLog folder  ") + home, Text,
                                     MessageBoxButtons.OK, MessageBoxIcon.Error);
        Close();
    }

    async void Start(object sender, EventArgs e) {
        try {
            var info = new ProcessStartInfo {
                FileName = Path.Combine(Application.StartupPath, @"runtime\python.exe"),
                Arguments = "-I -B -X utf8 -m qltwin.desktop_server \"" + results + "\"",
                WorkingDirectory = home, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true,
                RedirectStandardError = true, StandardErrorEncoding = Encoding.UTF8
            };
            info.EnvironmentVariables["MPLBACKEND"] = "Agg";
            info.EnvironmentVariables["MPLCONFIGDIR"] = Path.Combine(home, "plots");
            engine = Process.Start(info);
            engine.ErrorDataReceived += (p, a) => {
                if (a.Data != null) {
                    try { File.AppendAllText(Path.Combine(home, "engine.log"), a.Data + "\r\n"); }
                    catch (IOException) {}
                }
            };
            engine.BeginErrorReadLine();
            engine.SynchronizingObject = this;
            engine.Exited += (p, a) => Fail(Local("仿真引擎已停止，请检查 engine.log 和 runtime 文件夹。",
                "The simulation engine stopped. Check engine.log and the runtime folder."));
            engine.EnableRaisingEvents = true;
            var ready = engine.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(ready, Task.Delay(60000)) != ready) throw new TimeoutException(Local("引擎启动超时", "The engine timed out during startup."));
            if (closing) return;
            string[] fields = (await ready ?? "").Split(' ');
            if (fields.Length != 2 || fields[1].Length != 64) throw new IOException(Local("引擎启动失败，请检查 engine.log。", "Startup failed. Check engine.log."));
            string origin = "http://127.0.0.1:" + int.Parse(fields[0]) + "/";
            var drain = engine.StandardOutput.BaseStream.CopyToAsync(Stream.Null);
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(home, "WebView"));
            if (closing) return;
            await view.EnsureCoreWebView2Async(env);
            if (closing) return;
            var core = view.CoreWebView2;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.NewWindowRequested += (s, a) => a.Handled = true;
            core.NavigationStarting += (s, a) => {
                if (stationBusy || (a.Uri != origin && !a.Uri.StartsWith(origin + "#", StringComparison.Ordinal)))
                    a.Cancel = true;
            };
            core.AddWebResourceRequestedFilter(origin + "*", CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += (s, a) => {
                if (!a.Request.Uri.StartsWith(origin, StringComparison.Ordinal)) return;
                a.Request.Headers.SetHeader("X-QLTwin-Session", fields[1]);
                if (a.Request.Method != "POST") return;
                string route = a.Request.Uri.Substring(origin.Length);
                if (route == "api/station/save" || route == "api/station/identify" || route == "api/station/snapshot")
                    a.Request.Headers.SetHeader("X-QLTwin-Operation", fields[1]);
                if (route != "api/station/single" || smoke) return;
                var deferral = a.GetDeferral();
                BeginInvoke(new Action(() => {
                    try {
                        if (!closing && MessageBox.Show(this,
                            Local("即将操作真实仪器。万用表 READ? 会覆盖现有读数，网络分析仪可能触发一次射频扫频。\r\n\r\n" +
                                  "请确认仪器身份、接线、功率限制和独立硬件保护均已现场核对。程序不会关闭射频输出。继续吗？",
                                  "This will operate real instruments. DMM READ? replaces existing readings. The network analyzer may trigger one RF sweep.\r\n\r\n" +
                                  "Confirm the device identities, wiring, power limits and independent hardware protection on site. This program will not turn off RF output. Continue?"),
                            Local("确认联合采集", "Confirm acquisition"), MessageBoxButtons.YesNo, MessageBoxIcon.Warning,
                            MessageBoxDefaultButton.Button2) == DialogResult.Yes)
                            a.Request.Headers.SetHeader("X-QLTwin-Operation", fields[1]);
                    } finally { deferral.Complete(); }
                }));
            };
            core.WebMessageReceived += (s, a) => {
                if (!a.Source.StartsWith(origin, StringComparison.Ordinal)) return;
                switch (a.WebMessageAsJson) {
                    case "\"lang-en\"": SetLanguage(true, true); break;
                    case "\"lang-zh-CN\"": SetLanguage(false, true); break;
                    case "\"busy\"": busy = true; break;
                    case "\"idle\"": busy = false; break;
                    case "\"station-busy\"": stationBusy = true; break;
                    case "\"station-idle\"": stationBusy = false; break;
                    case "\"open-lab\"":
                        if (smoke) break;
                        try {
                            var lab = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "QLTwin-Lab.html");
                            if (!File.Exists(lab)) throw new FileNotFoundException();
                            Process.Start(new ProcessStartInfo(lab) { UseShellExecute = true });
                        } catch (Exception) {
                            MessageBox.Show(this, Local("请完整解压软件包，用浏览器打开同目录的 QLTwin-Lab.html。",
                                "Extract the complete package and open QLTwin-Lab.html in your browser."), Local("离线文件诊断", "Offline diagnostics"));
                        }
                        break;
                    case "\"open-results\"": Process.Start("explorer.exe", "\"" + results + "\""); break;
                }
            };
            // Each run has its own loopback port, so browser storage is not stable.
            await core.AddScriptToExecuteOnDocumentCreatedAsync(english ?
                "window.QLTwinLocale='en'" : "window.QLTwinLocale='zh-CN'");
            core.Navigate(origin);
            await WaitFor("document.querySelector('#ov-cards .kpi')", "操作台初始化");
            if (closing) return;
            status.Hide();
            view.Focus();
            if (smoke) {
                await WaitFor(english ? "document.documentElement.lang==='en'" : "document.documentElement.lang==='zh-CN'", "启动语言");
                await view.ExecuteScriptAsync("document.querySelector('[data-lang=en]').click()");
                await WaitFor("document.querySelector('#page-title').textContent==='Overview'", "English");
                await view.ExecuteScriptAsync("location.hash='link'");
                await WaitFor("document.querySelector('#lk-fig-s21').naturalWidth > 0", "链路仿真");
                await view.ExecuteScriptAsync("location.hash='qubit'");
                await WaitFor("document.querySelector('#qb-fig-qk').naturalWidth > 0", "比特仿真");
                await view.ExecuteScriptAsync("location.hash='lab'");
                await WaitFor("document.querySelector('#lab-run').offsetWidth", "打开闭环测试台");
                await view.ExecuteScriptAsync("document.querySelector('#lb-guarded').checked=true; document.querySelector('#lab-run').click()");
                await WaitFor("document.querySelector('#lab-banner.warn') && document.querySelector('#lab-verdict:not(.hidden)') && !document.querySelector('#lab-open-report').disabled", "保护模式与报告");
                await view.ExecuteScriptAsync("document.querySelector('#lab-open-report').click()");
                await WaitFor("document.querySelector('#rp-body h1, #rp-body h2')", "报告查看");
                await view.ExecuteScriptAsync("document.querySelector('#lab-open-audit').click()");
                await WaitFor("document.querySelector('#au-badge.ok')", "审计校验");
                await view.ExecuteScriptAsync("location.hash='station'");
                await WaitFor("document.querySelector('#st-case')?.options.length && !document.querySelector('#st-run').disabled", "双仪器台架");
                await view.ExecuteScriptAsync("document.querySelector('#st-case').value='mixed'; document.querySelector('#st-run').click()");
                await WaitFor("document.querySelector('[data-finding=reflection]') && document.querySelector('[data-finding=detuning]') && document.querySelector('#st-chart svg')", "联合故障诊断");
                await WaitFor("!document.querySelector('#st-replay').disabled", "测控记录");
                await view.ExecuteScriptAsync("document.querySelector('#st-replay').click()");
                await WaitFor("document.querySelector('#st-result[data-replay=yes]')", "联合采集离线回放");
                await WaitFor("document.querySelector('#page-title').textContent==='VNA + DMM'", "Station language");
                await view.ExecuteScriptAsync("document.querySelector('[data-lang=zh-CN]').click()");
                await WaitFor("document.querySelector('#page-title').textContent==='联合测控' && document.querySelector('#st-result[data-replay=yes]')", "切换简体中文");
                File.WriteAllText(Path.Combine(home, "verified.txt"), await view.ExecuteScriptAsync("document.querySelector('#lab-banner').innerText"));
            }
            exitCode = 0;
            if (smoke) Close();
        } catch (WebView2RuntimeNotFoundException) {
            Fail(Local("需要安装 Microsoft Edge WebView2 运行时。", "Install the Microsoft Edge WebView2 Runtime."));
        } catch (Exception ex) { Fail(ex.Message); }
    }

    async Task WaitFor(string condition, string stage) {
        for (int i = 0; i < 300; i++) {
            await Task.Delay(200);
            if (closing) return;
            if (await view.ExecuteScriptAsync("Boolean(" + condition + ")") == "true") return;
        }
        throw new TimeoutException(Local(stage + "超时，请检查 engine.log。", "The operation timed out. Check engine.log."));
    }
}
