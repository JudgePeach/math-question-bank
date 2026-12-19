"""Windows no-Python execution check from an audited internal portable tree.

Runs only a copied validation candidate against empty, temporary Chinese/space
paths. Does not run installers, use the original DB, call external services,
or touch the original package. The process snapshot is observational, not ETW.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from native.packaging import candidate as pkg


def proc_snapshot() -> list[tuple[int,int,str]]:
    class ProcessEntry(ctypes.Structure):
        _fields_=[
            ("dwSize",wintypes.DWORD),("cntUsage",wintypes.DWORD),
            ("pid",wintypes.DWORD),("heap",ctypes.c_size_t),("module",wintypes.DWORD),
            ("threads",wintypes.DWORD),("parent",wintypes.DWORD),("priority",wintypes.LONG),
            ("flags",wintypes.DWORD),("exe",wintypes.WCHAR*260),
        ]

    api=ctypes.WinDLL("kernel32",use_last_error=True)
    api.CreateToolhelp32Snapshot.argtypes=[wintypes.DWORD,wintypes.DWORD]
    api.CreateToolhelp32Snapshot.restype=wintypes.HANDLE
    api.Process32FirstW.argtypes=[wintypes.HANDLE,ctypes.POINTER(ProcessEntry)]
    api.Process32FirstW.restype=wintypes.BOOL
    api.Process32NextW.argtypes=api.Process32FirstW.argtypes
    api.Process32NextW.restype=wintypes.BOOL
    api.CloseHandle.argtypes=[wintypes.HANDLE]
    api.CloseHandle.restype=wintypes.BOOL
    handle=api.CreateToolhelp32Snapshot(2,0)
    if handle==ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    out=[]
    try:
        row=ProcessEntry()
        row.dwSize=ctypes.sizeof(row)
        ok=api.Process32FirstW(handle,ctypes.byref(row))
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        while ok:
            out.append((row.pid,row.parent,row.exe))
            ok=api.Process32NextW(handle,ctypes.byref(row))
        if ctypes.get_last_error()!=18:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        api.CloseHandle(handle)
    return out



def descendants(rows, owned, observed):
    while True:
        before=len(owned)
        for pid,owner,name in rows:
            if owner in owned and pid not in owned:
                owned.add(pid)
                observed.add(name.lower())
        if len(owned)==before:
            return


def find_window(pid: int) -> tuple[int, str] | None:
    user=ctypes.WinDLL("user32",use_last_error=True)
    user.IsWindowVisible.argtypes=[wintypes.HWND]
    user.IsWindowVisible.restype=wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype=wintypes.DWORD
    user.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
    user.GetWindowTextW.restype=ctypes.c_int
    callback=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    user.EnumWindows.argtypes=[callback,wintypes.LPARAM]
    user.EnumWindows.restype=wintypes.BOOL
    found=[]
    @callback
    def each(hwnd,_):
        owner=wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd,ctypes.byref(owner))
        if owner.value!=pid or not user.IsWindowVisible(hwnd):
            return True
        label=ctypes.create_unicode_buffer(256)
        if user.GetWindowTextW(hwnd,label,len(label)) and label.value.startswith("MathBank") and "候选版" in label.value:
            found.append((hwnd,label.value))
        return True
    if not user.EnumWindows(each,0):
        raise ctypes.WinError(ctypes.get_last_error())
    if len(found)>1:
        raise RuntimeError("同一测试进程出现多个候选主窗口，不发送关闭事件。")
    return next(iter(found),None)


def close_window(handle: int, pid: int) -> None:
    user=ctypes.WinDLL("user32",use_last_error=True)
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype=wintypes.DWORD
    user.PostMessageW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
    user.PostMessageW.restype=wintypes.BOOL
    owner=wintypes.DWORD()
    user.GetWindowThreadProcessId(handle,ctypes.byref(owner))
    if owner.value!=pid:
        raise RuntimeError("测试窗口所有权已变化，不发送关闭事件。")
    if not user.PostMessageW(handle,0x0010,0,0):  # WM_CLOSE
        raise ctypes.WinError(ctypes.get_last_error())


def quiet_start():
    startup=subprocess.STARTUPINFO()
    startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow=subprocess.SW_HIDE
    return startup


def gui_run(exe: Path, env: dict[str,str], work: Path) -> dict:
    # The candidate shows its own window on HTML readiness; do not use Explorer,
    # keystrokes, SetForegroundWindow, or a window from another process.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        child=subprocess.Popen([str(exe)],cwd=work,env=env,stdin=subprocess.DEVNULL,
                               stdout=stdout,stderr=stderr,startupinfo=quiet_start())
        owned={child.pid}; observed=set()
        started=time.monotonic()
        label=None
        closed=None
        live_owned=[]
        try:
            while time.monotonic()-started<65:
                rows=proc_snapshot()
                descendants(rows,owned,observed)
                if child.poll() is not None:
                    break
                found=find_window(child.pid)
                if closed is None and found and "msedgewebview2.exe" in observed:
                    win,label=found
                    # Allow initial UI events to settle without taking focus.
                    if time.monotonic()-started>2:
                        close_window(win,child.pid)
                        closed=time.monotonic()
                if closed is not None and time.monotonic()-closed>20:
                    break
                time.sleep(0.02)
            if label is None or closed is None or child.poll()!=0:
                raise RuntimeError("隔离 GUI 未显示、未观察到 WebView2 或未干净关闭")
            until=time.monotonic()+5
            while True:
                live_owned=[name for pid,_,name in proc_snapshot() if pid in owned and pid!=child.pid]
                if not live_owned or time.monotonic()>until:
                    break
                time.sleep(0.05)
            if live_owned:
                raise RuntimeError(f"测试窗口关闭后仍存在已观察的子进程：{live_owned}")
        finally:
            if child.poll() is None:
                child.kill()  # only the process this function started
            child.wait()
    forbid_python(observed)
    return {"title":label,"webview_seen":True,"descendants":sorted(observed),"closed_cleanly":True}


def forbid_python(observed):
    forbidden=[x for x in observed if x.startswith(("python","pypy","uvicorn","mathbank_python"))
               or x in {"py.exe","pythonw.exe"}]
    if forbidden:
        raise RuntimeError(f"启动了 Python 或 Python 服务子进程：{forbidden}")


def ambient(root: Path) -> dict[str,str]:
    # Retain only operating-system fields that native system DLLs need. No .env
    # lookup, inherited relay URLs, Python launcher PATH, or user app data.
    env={k:os.environ[k] for k in ("SYSTEMROOT","WINDIR","COMSPEC","SYSTEMDRIVE","PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS","PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMDATA") if k in os.environ}
    windows=Path(env["SYSTEMROOT"])
    env["PATH"]=os.pathsep.join([str(windows/"System32"),str(windows)])
    for key in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","TMP","TEMP"):
        where=root/("profile" if key=="USERPROFILE" else key.lower())
        where.mkdir(exist_ok=True)
        env[key]=str(where)
    env["PATHEXT"]=".COM;.EXE;.BAT;.CMD"
    if any(shutil.which(x,path=env["PATH"]) for x in
           ("python.exe","python3.exe","py.exe","pypy.exe","uvicorn.exe","node.exe")):
        raise RuntimeError("限制后的 PATH 意外仍可找到应用运行时，测试未执行。")
    return env


def run(exe: Path, args: list[str], env: dict[str,str], work: Path, allow_failure=False):
    started=time.monotonic()
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        child=subprocess.Popen([str(exe),*args],cwd=work,env=env,
            stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
            creationflags=subprocess.CREATE_NO_WINDOW,startupinfo=quiet_start())
        observed=set()
        owned={child.pid}
        try:
            while True:
                rows=proc_snapshot()
                descendants(rows,owned,observed)
                if child.poll() is not None:
                    break
                if time.monotonic()-started>40:
                    raise RuntimeError("隔离自检超过 40 秒")
                time.sleep(0.01)
            stdout.seek(0)
            stderr.seek(0)
            data=stdout.read(128*1024+1)
            err=stderr.read(128*1024+1)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()
    forbid_python(observed)
    if allow_failure:
        if child.returncode==0:
            raise RuntimeError("安全拒绝用例错误地返回成功")
        return None,observed
    if child.returncode or not data or len(data)>128*1024 or len(err)>128*1024:
        raise RuntimeError(f"自检返回 {child.returncode}，stdout={len(data)} 字节，stderr={len(err)} 字节")
    return json.loads(data.decode("utf8")),observed


def smoke(source: Path | None, *, gui: bool = False):
    if os.name!="nt":
        raise RuntimeError("此验证必须在 Windows 上运行；不模拟 macOS。")
    if source is None:
        # Separate from packaging: execute a provisional artifact from the
        # dedicated, known compile location without claiming stable build inputs.
        version=pkg.candidate_config()
        target=pkg.ROOT/"native/target/p10-package-release"/pkg.WIN/"release"
        for at in (target,target.parent,target.parent.parent,target.parent.parent.parent):
            pkg.directory(at)
        blob=pkg.file(target/"mathbank-desktop.exe")
        pkg.validate_identity(pkg.inspect_binary(blob,pkg.WIN),pkg.WIN,version)
        expected=hashlib.sha256(blob).hexdigest()
    else:
        verified=pkg.verify(source)
        if verified["target"]!=pkg.WIN:
            raise RuntimeError("仅可执行已审核的 Windows PE 候选。")
        version=verified["official_app_version"]
        relative=pkg.allowed_paths(pkg.WIN)[0]
        blob=pkg.file(source/relative)
        expected=verified["files"][0]["sha256"]
    with tempfile.TemporaryDirectory(prefix="MathBank 原生 验证 ") as name:
        root=Path(name)
        exe=root/"MathBank.exe"
        exe.write_bytes(blob)
        if hashlib.sha256(exe.read_bytes()).hexdigest()!=expected:
            raise RuntimeError("运行前候选程序哈希变更")
        env=ambient(root)
        # Check-only without a path must not create the portable default.
        lab=root/"MathBank-data"
        _,p0=run(exe,["--check"],env,root,allow_failure=True)
        if lab.exists():
            raise RuntimeError("只读默认自检错误地创建了题库")
        first,p1=run(exe,["--check","--new-library",str(lab)],env,root)
        reopened,p2=run(exe,["--check","--library",str(lab)],env,root)
        default,p_default=run(exe,["--check"],env,root)
        for check in (first,reopened,default):
            if (check["version"]["current_version"] != version or check["health"]["ready"] is not True
                    or check["health"]["checks"]["schema_version"] != 16):
                raise RuntimeError("原生自检状态或版本回读不同")
        path=lab/"math_question_bank.db"
        if not path.is_file() or path.is_symlink():
            raise RuntimeError("题库未出现在明确给定的新验收目录")
        # Refuse silently interpreting an unrelated folder as a portable root.
        unrelated=root/"已有 非题库"
        unrelated.mkdir()
        witness=unrelated/"sentinel.txt"
        witness.write_bytes(b"unchanged")
        _,p3=run(exe,["--check","--library",str(unrelated)],env,root,allow_failure=True)
        if witness.read_bytes()!=b"unchanged" or list(unrelated.iterdir())!=[witness]:
            raise RuntimeError("安全拒绝用例写入了已有无关目录")
        gui_results=[]
        if gui:
            portable=root/"双击 隔离目录"; portable.mkdir()
            desktop=portable/exe.name
            desktop.write_bytes(blob)
            if (portable/"MathBank-data").exists():
                raise RuntimeError("GUI 首开目录不为空")
            gui_results=[gui_run(desktop,env,portable),gui_run(desktop,env,portable)]
            data=portable/"MathBank-data/math_question_bank.db"
            if not data.is_file() or data.is_symlink():
                raise RuntimeError("只在隔离便携目录的默认数据未生成")
            gui_check,_=run(desktop,["--check"],env,portable)
            if gui_check["health"]["ready"] is not True:
                raise RuntimeError("GUI 关闭后默认题库不健康")
        return {
            "version":version,"target":pkg.WIN,"source_binary_sha256":expected,
            "stable_staging_verified":source is not None,
            "new_library_ok":True,"reopen_ok":True,"default_portable_path_ok":True,"unrelated_library_refused":True,
            "path_python_available":False,"observed_child_processes":sorted(p0|p1|p2|p3|p_default),
            "process_snapshots_not_a_complete_audit":True,
            "snapshot_interval_ms":{"headless":10,"gui":20},
            "gui_runs":gui_results,"installer_not_run":True,
        }


if __name__=="__main__":
    options=argparse.ArgumentParser(description=__doc__)
    options.add_argument("candidate",type=Path,nargs="?")
    options.add_argument("--built-binary",action="store_true",
                         help="只验加固过的独立目标目录内已编译 EXE；不声称包装稳定")
    options.add_argument("--gui",action="store_true",
                         help="另外短暂打开两个真正的隔离 WebView2 窗口并仅关闭自己的窗口")
    args=options.parse_args()
    if args.built_binary == (args.candidate is not None):
        options.error("选择一个隔离候选目录，或单独 --built-binary")
    print(json.dumps(smoke(args.candidate,gui=args.gui),ensure_ascii=False,indent=2))
