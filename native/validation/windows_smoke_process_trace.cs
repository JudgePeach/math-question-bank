// Test-only observer. Creates its own debuggee; it cannot attach to another
// process. DEBUG_PROCESS delivers start events before short-lived children run.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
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

    public static int Run(string exe, string directory, string[] args, string events, bool gui)
    {
        if (IntPtr.Size != 8 || !Path.IsPathRooted(exe) || !Path.IsPathRooted(directory))
            throw new InvalidOperationException("Expected the Windows x64 smoke harness");
        var root = new Startup();
        root.cb = (uint)Marshal.SizeOf(typeof(Startup));
        root.flags = 0x100; // STARTF_USESTDHANDLES, also capture GUI startup errors.
        root.input = GetStdHandle(-10);
        root.output = GetStdHandle(-11);
        root.error = GetStdHandle(-12);
        var cmd = new StringBuilder(Quote(exe));
        foreach (var arg in args) cmd.Append(" ").Append(Quote(arg));
        var active = new HashSet<uint>();
        var initial = new HashSet<uint>();
        var webview = new HashSet<uint>();
        var image = new StringBuilder(32768);
        var limit = Stopwatch.StartNew();
        bool sawRoot = false, closeRequested = false;
        int? code = null;
        using (var writer = new StreamWriter(new FileStream(events, FileMode.CreateNew, FileAccess.Write, FileShare.Read),
            new UTF8Encoding(false)))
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
            ProcessInfo child;
            Require(CreateProcessW(exe, cmd, IntPtr.Zero, IntPtr.Zero, true, DebugProcess,
                IntPtr.Zero, directory, ref root, out child), "CreateProcessW");
            CloseHandle(child.thread);
            CloseHandle(child.process);
            Require(DebugSetProcessKillOnExit(true), "DebugSetProcessKillOnExit");
            while (active.Count > 0 || !code.HasValue)
            {
                if (gui && !closeRequested && active.Contains(child.pid))
                {
                    // Inspect the same desktop directly, not a global CIM
                    // process snapshot or another PowerShell per poll.
                    if (VisibleMathBankWindow(child.pid, true) != IntPtr.Zero)
                    {
                        writer.WriteLine("error-dialog\t" + child.pid);
                        throw new InvalidOperationException("MathBank showed a startup error dialog; see application stderr");
                    }
                    var window = webview.Count > 0 ? VisibleMathBankWindow(child.pid, false) : IntPtr.Zero;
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
                    uint n = (uint)image.Capacity;
                    image.Length = 0;
                    Require(QueryFullProcessImageNameW(ev.process, 0, image, ref n), "query test child image");
                    var name = Path.GetFileName(image.ToString());
                    if (!name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) || name.IndexOf('\t') >= 0)
                        throw new InvalidOperationException("Unknown test process image");
                    if (!active.Add(ev.pid)) throw new InvalidOperationException("Duplicate start event");
                    bool isRoot = ev.pid == child.pid;
                    if (isRoot)
                    {
                        if (sawRoot || !String.Equals(image.ToString(), exe, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidOperationException("Unexpected test root image");
                        sawRoot = true;
                    }
                    writer.WriteLine((isRoot ? "root" : "child") + "\t" + ev.pid + "\t" + name);
                    if (!isRoot && String.Equals(name, "msedgewebview2.exe", StringComparison.OrdinalIgnoreCase))
                        webview.Add(ev.pid);
                    if (Forbidden.IsMatch(name)) throw new InvalidOperationException("Forbidden test descendant: " + name);
                }
                else if (ev.kind == 5) // EXIT_PROCESS_DEBUG_EVENT
                {
                    if (!active.Remove(ev.pid)) throw new InvalidOperationException("Unobserved test process exit");
                    initial.Remove(ev.pid);
                    webview.Remove(ev.pid);
                    if (ev.pid == child.pid) code = unchecked((int)ev.code);
                }
                else if (ev.kind == 6 && ev.imageFile != IntPtr.Zero) CloseHandle(ev.imageFile);
                else if (ev.kind == 1 && (ev.code != InitialBreakpoint || !initial.Add(ev.pid)))
                    status = ExceptionNotHandled;
                Require(ContinueDebugEvent(ev.pid, ev.tid, status), "ContinueDebugEvent");
            }
            if (!sawRoot) throw new InvalidOperationException("No test root launch observed");
            if (gui && !closeRequested)
                throw new InvalidOperationException("Desktop exited before an owned WebView2 window was observed");
            writer.WriteLine("complete\t" + code.Value);
            return code.Value;
        }
    }
}
