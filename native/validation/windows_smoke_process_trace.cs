// Test-only observer. Creates its own debuggee; it cannot attach to another
// process. DEBUG_PROCESS delivers start events before short-lived children run.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using Microsoft.Win32;

public static class WindowsSmokeProcessTrace
{
    const uint DebugProcess = 1, Continue = 0x10002, ExceptionNotHandled = 0x80010001;
    const uint InitialBreakpoint = 0x80000003;

    [StructLayout(LayoutKind.Sequential)]
    struct Startup
    {
        public uint cb;
        public IntPtr reserved, desktop, title;
        public uint x, y, xSize, ySize, xChars, yChars, fill, flags;
        public ushort show, reservedSize;
        public IntPtr reservedBytes, input, output, error;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ProcessInfo
    {
        public IntPtr process, thread;
        public uint pid, tid;
    }

    // Win64 DEBUG_EVENT: three DWORDs, pointer alignment, then its union.
    [StructLayout(LayoutKind.Explicit, Size = 176)]
    struct DebugEvent
    {
        [FieldOffset(0)] public uint kind;
        [FieldOffset(4)] public uint pid;
        [FieldOffset(8)] public uint tid;
        [FieldOffset(16)] public uint code;
        [FieldOffset(16)] public IntPtr imageFile;
        [FieldOffset(24)] public IntPtr process;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct ProcessEntry
    {
        public uint size, usage, pid;
        public IntPtr heap;
        public uint module, threads, parent;
        public int priority;
        public uint flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string image;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateProcessW(string exe, StringBuilder cmd, IntPtr processSecurity,
        IntPtr threadSecurity, bool inherit, uint flags, IntPtr environment, string directory,
        ref Startup startup, out ProcessInfo process);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool DebugSetProcessKillOnExit(bool kill);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool WaitForDebugEvent(out DebugEvent info, uint milliseconds);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool ContinueDebugEvent(uint pid, uint tid, uint status);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetStdHandle(int which);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool QueryFullProcessImageNameW(IntPtr process, uint flags, StringBuilder path, ref uint size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern uint WaitForSingleObject(IntPtr handle, uint timeout);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool Process32FirstW(IntPtr snapshot, ref ProcessEntry process);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool Process32NextW(IntPtr snapshot, ref ProcessEntry process);
    delegate bool WindowVisitor(IntPtr window, IntPtr data);
    [DllImport("user32.dll")]
    static extern bool EnumWindows(WindowVisitor visitor, IntPtr data);
    [DllImport("user32.dll")]
    static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll")]
    static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetWindowTextW(IntPtr window, StringBuilder title, int length);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetClassNameW(IntPtr window, StringBuilder name, int length);
    [DllImport("user32.dll", SetLastError = true)]
    static extern bool PostMessageW(IntPtr window, uint message, IntPtr wparam, IntPtr lparam);
    [DllImport("user32.dll")]
    static extern IntPtr GetProcessWindowStation();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetUserObjectInformationW(IntPtr handle, int kind, StringBuilder value,
        uint bytes, out uint needed);

    static readonly Regex Forbidden = new Regex(
        @"^(python|pypy|uvicorn|mathbank_python|node|pip)|^py(w)?\.exe$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    static readonly Regex Owner = new Regex(
        @"^MathBank startup: WebView2 owner ([1-9][0-9]*) profile-match (true|false)$",
        RegexOptions.CultureInvariant);

    static void Require(bool ok, string operation)
    {
        if (!ok) throw new Win32Exception(Marshal.GetLastWin32Error(), operation);
    }

    // Apply the Windows argv backslash/quote rules even to names with spaces.
    static string Quote(string word)
    {
        return "\"" + Regex.Replace(word, "(\\\\*)(\"|$)", delegate (Match match) {
            return match.Groups[1].Value + match.Groups[1].Value +
                (match.Groups[2].Value.Length == 0 ? "" : "\\\"");
        }) + "\"";
    }

    static IntPtr VisibleMathBankWindow(uint app, bool dialog)
    {
        IntPtr result = IntPtr.Zero;
        EnumWindows(delegate (IntPtr window, IntPtr ignored) {
            uint pid;
            GetWindowThreadProcessId(window, out pid);
            if (pid != app || !IsWindowVisible(window)) return true;
            var title = new StringBuilder(128);
            GetWindowTextW(window, title, title.Capacity);
            if (!String.Equals(title.ToString(), "MathBank", StringComparison.Ordinal)) return true;
            var kind = new StringBuilder(128);
            GetClassNameW(window, kind, kind.Capacity);
            if ((kind.ToString() == "#32770") != dialog) return true;
            result = window;
            return false;
        }, IntPtr.Zero);
        return result;
    }

    static string RuntimeRegistration(string key)
    {
        const string id = @"\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
        var value = Registry.GetValue(key + id, "pv", null) as string;
        Version version;
        return Version.TryParse(value, out version) && version > new Version(0, 0, 0, 0) ?
            version.ToString() : "missing";
    }

    static string ImagePath(IntPtr process)
    {
        var image = new StringBuilder(32768);
        uint n = (uint)image.Capacity;
        Require(QueryFullProcessImageNameW(process, 0, image, ref n), "query test process image");
        return image.ToString();
    }

    static IntPtr ValidateBrowser(uint pid, DateTime started)
    {
        IntPtr handle = OpenProcess(0x101000, false, pid); // SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        Require(handle != IntPtr.Zero, "open reported WebView2 browser");
        try
        {
            string image = ImagePath(handle);
            if (!String.Equals(Path.GetFileName(image), "msedgewebview2.exe", StringComparison.OrdinalIgnoreCase) ||
                image.IndexOf(@"\Microsoft\EdgeWebView\Application\", StringComparison.OrdinalIgnoreCase) < 0)
                throw new InvalidOperationException("Reported browser is not the installed WebView2 image");
            using (var process = Process.GetProcessById((int)pid))
                if (process.StartTime.ToUniversalTime() < started.AddSeconds(-1))
                    throw new InvalidOperationException("Reported browser predates the isolated launch");
            return handle;
        }
        catch
        {
            CloseHandle(handle);
            throw;
        }
    }

    // A system-brokered browser can start outside the inherited debug object.
    // Observe its own descendants without using CIM or logging other processes.
    static void CheckBrowserTree(uint browser)
    {
        IntPtr snapshot = CreateToolhelp32Snapshot(2, 0); // TH32CS_SNAPPROCESS
        Require(snapshot != new IntPtr(-1), "snapshot browser descendants");
        try
        {
            var row = new ProcessEntry();
            row.size = (uint)Marshal.SizeOf(typeof(ProcessEntry));
            var rows = new List<ProcessEntry>();
            Require(Process32FirstW(snapshot, ref row), "first browser snapshot record");
            do { rows.Add(row); } while (Process32NextW(snapshot, ref row));
            if (Marshal.GetLastWin32Error() != 18) Require(false, "read browser snapshot");
            var own = new HashSet<uint> { browser };
            int previous;
            do
            {
                previous = own.Count;
                foreach (var item in rows)
                    if (own.Contains(item.parent)) own.Add(item.pid);
            }
            while (previous != own.Count);
            foreach (var item in rows)
                if (own.Contains(item.pid) && Forbidden.IsMatch(item.image))
                    throw new InvalidOperationException("Forbidden browser descendant: " + item.image);
        }
        finally { CloseHandle(snapshot); }
    }

    static bool StillRunning(IntPtr handle)
    {
        if (handle == IntPtr.Zero) return false;
        var wait = WaitForSingleObject(handle, 0);
        if (wait == 258) return true; // WAIT_TIMEOUT
        if (wait == 0) return false; // WAIT_OBJECT_0
        Require(false, "wait for owned WebView2");
        return false;
    }

    public static int Run(string exe, string directory, string[] args, string events, bool gui)
    {
        if (IntPtr.Size != 8 || !Path.IsPathRooted(exe) || !Path.IsPathRooted(directory))
            throw new InvalidOperationException("Expected the Windows x64 smoke harness");
        var root = new Startup();
        root.cb = (uint)Marshal.SizeOf(typeof(Startup));
        root.flags = 0x100; // STARTF_USESTDHANDLES, also capture GUI startup errors.
        root.input = GetStdHandle(-10);
        root.output = GetStdHandle(-11);
        var cmd = new StringBuilder(Quote(exe));
        foreach (var arg in args) cmd.Append(" ").Append(Quote(arg));
        var active = new HashSet<uint>();
        var initial = new HashSet<uint>();
        var limit = Stopwatch.StartNew();
        bool sawRoot = false, closeRequested = false;
        int? code = null;
        uint browser = 0;
        IntPtr browserHandle = IntPtr.Zero;
        bool brokered = false, sampled = false;
        using (var writer = new StreamWriter(new FileStream(events, FileMode.CreateNew, FileAccess.Write, FileShare.Read),
            new UTF8Encoding(false)))
        using (var stderr = new AnonymousPipeServerStream(PipeDirection.In, HandleInheritability.Inheritable))
        {
            writer.AutoFlush = true;
            if (gui)
            {
                var station = new StringBuilder(128);
                uint needed;
                var haveName = GetUserObjectInformationW(GetProcessWindowStation(), 2,
                    station, (uint)station.Capacity * 2, out needed);
                writer.WriteLine("desktop\t" + (haveName && station.ToString() == "WinSta0" ?
                    "interactive-station" : "noninteractive-or-unknown") + "\tsession-" +
                    Process.GetCurrentProcess().SessionId);
                writer.WriteLine("webview2-runtime\tmachine-" +
                    RuntimeRegistration(@"HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node") +
                    "\tuser-" + RuntimeRegistration(@"HKEY_CURRENT_USER\SOFTWARE"));
            }
            writer.WriteLine("observer\tlaunch");
            root.error = stderr.ClientSafePipeHandle.DangerousGetHandle();
            ProcessInfo child;
            var started = DateTime.UtcNow;
            Require(CreateProcessW(exe, cmd, IntPtr.Zero, IntPtr.Zero, true, DebugProcess,
                IntPtr.Zero, directory, ref root, out child), "CreateProcessW");
            stderr.DisposeLocalCopyOfClientHandle();
            CloseHandle(child.thread);
            CloseHandle(child.process);
            Require(DebugSetProcessKillOnExit(true), "DebugSetProcessKillOnExit");
            try
            {
                using (var reader = new StreamReader(stderr, new UTF8Encoding(false)))
                {
                    Task<string> next = reader.ReadLineAsync();
                    while (active.Count > 0 || !code.HasValue || StillRunning(browserHandle))
                    {
                        while (next != null && next.IsCompleted)
                        {
                            var line = next.GetAwaiter().GetResult();
                            next = line == null ? null : reader.ReadLineAsync();
                            if (line == null) continue;
                            Console.Error.WriteLine(line);
                            var match = Owner.Match(line);
                            if (gui && match.Success)
                            {
                                uint pid = UInt32.Parse(match.Groups[1].Value);
                                if (match.Groups[2].Value != "true" || pid == child.pid || (browser != 0 && browser != pid))
                                    throw new InvalidOperationException("WebView2 browser identity or isolated profile did not match");
                                if (browser == 0)
                                {
                                    browserHandle = ValidateBrowser(pid, started);
                                    browser = pid;
                                    brokered = !active.Contains(browser);
                                    writer.WriteLine("browser\t" + browser + "\t" + (brokered ? "brokered" : "traced"));
                                }
                            }
                        }
                        bool browserAlive = StillRunning(browserHandle);
                        if (brokered && browserAlive)
                        {
                            CheckBrowserTree(browser);
                            if (!sampled)
                            {
                                writer.WriteLine("broker-tree\t" + browser);
                                sampled = true;
                            }
                        }
                        if (gui && !closeRequested && active.Contains(child.pid))
                        {
                            // Inspect the same desktop directly, not a global CIM
                            // process snapshot or another PowerShell per poll.
                            if (VisibleMathBankWindow(child.pid, true) != IntPtr.Zero)
                            {
                                writer.WriteLine("error-dialog\t" + child.pid);
                                throw new InvalidOperationException("MathBank showed a startup error dialog; see application stderr");
                            }
                            var window = browserAlive ? VisibleMathBankWindow(child.pid, false) : IntPtr.Zero;
                            if (window != IntPtr.Zero)
                            {
                                writer.WriteLine("visible\t" + child.pid);
                                uint owner;
                                GetWindowThreadProcessId(window, out owner);
                                if (owner != child.pid) throw new InvalidOperationException("Lost test window ownership");
                                Require(PostMessageW(window, 0x10, IntPtr.Zero, IntPtr.Zero), "close owned MathBank window");
                                writer.WriteLine("close\t" + child.pid);
                                closeRequested = true;
                            }
                        }
                        if (limit.ElapsedMilliseconds >= (gui ? 95000 : 30000))
                            throw new TimeoutException(gui && !closeRequested ?
                                "Did not see a visible MathBank window with live owned WebView2" : "process trace timeout");
                        if (active.Count == 0 && code.HasValue)
                        {
                            System.Threading.Thread.Sleep(100); // Only the brokered browser can remain.
                            continue;
                        }
                        DebugEvent ev;
                        if (!WaitForDebugEvent(out ev, 200))
                        {
                            if (Marshal.GetLastWin32Error() == 121) continue; // ERROR_SEM_TIMEOUT
                            Require(false, "WaitForDebugEvent");
                        }
                        uint status = Continue;
                        if (ev.kind == 3) // CREATE_PROCESS_DEBUG_EVENT
                        {
                            if (ev.imageFile != IntPtr.Zero) CloseHandle(ev.imageFile);
                            string image = ImagePath(ev.process);
                            var name = Path.GetFileName(image);
                            if (!name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) || name.IndexOf('\t') >= 0)
                                throw new InvalidOperationException("Unknown test process image");
                            if (!active.Add(ev.pid)) throw new InvalidOperationException("Duplicate start event");
                            bool isRoot = ev.pid == child.pid;
                            if (isRoot)
                            {
                                if (sawRoot || !String.Equals(image, exe, StringComparison.OrdinalIgnoreCase))
                                    throw new InvalidOperationException("Unexpected test root image");
                                sawRoot = true;
                            }
                            writer.WriteLine((isRoot ? "root" : "child") + "\t" + ev.pid + "\t" + name);
                            if (Forbidden.IsMatch(name)) throw new InvalidOperationException("Forbidden test descendant: " + name);
                        }
                        else if (ev.kind == 5) // EXIT_PROCESS_DEBUG_EVENT
                        {
                            if (!active.Remove(ev.pid)) throw new InvalidOperationException("Unobserved test process exit");
                            initial.Remove(ev.pid);
                            if (ev.pid == child.pid) code = unchecked((int)ev.code);
                        }
                        else if (ev.kind == 6 && ev.imageFile != IntPtr.Zero) CloseHandle(ev.imageFile);
                        else if (ev.kind == 1 && (ev.code != InitialBreakpoint || !initial.Add(ev.pid)))
                            status = ExceptionNotHandled;
                        Require(ContinueDebugEvent(ev.pid, ev.tid, status), "ContinueDebugEvent");
                    }
                    // Capture diagnostics buffered at the instant the last process exited.
                    var drain = Stopwatch.StartNew();
                    while (next != null && drain.ElapsedMilliseconds < 500 && next.Wait(100))
                    {
                          if (next.Result == null) break;
                          Console.Error.WriteLine(next.Result);
                          next = reader.ReadLineAsync();
                    }
                }
            }
            finally
            {
                if (browserHandle != IntPtr.Zero) CloseHandle(browserHandle);
            }
            if (!sawRoot) throw new InvalidOperationException("No test root launch observed");
            if (gui && !closeRequested)
                throw new InvalidOperationException("Desktop exited before an owned WebView2 window was observed");
            writer.WriteLine("complete\t" + code.Value);
            return code.Value;
        }
    }
}
