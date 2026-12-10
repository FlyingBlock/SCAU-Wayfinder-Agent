"""Windows 系统托盘运行器（纯标准库 ctypes，无第三方依赖）。

用于以无控制台窗口方式托管 Web 服务：
  · 在系统托盘显示扁平风图标（assets/tray-icon.ico，源自 assets/tray-icon.svg）；
  · 双击托盘图标或右键菜单「打开页面」打开默认浏览器；
  · 右键菜单「退出服务」优雅停止 HTTP 服务器并清理托盘图标。

遵循传输层边界：不 import ``wayfinder.api``。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import webbrowser

from ..core.config import ROOT

DEFAULT_ICON_PATH = ROOT / "assets" / "tray-icon.ico"

# Win32 常量
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_CONTEXTMENU = 0x007B
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512
SM_CXSMICON = 49
SM_CYSMICON = 50

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800

TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002

MENU_OPEN = 1001
MENU_EXIT = 1002

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t


def ensure_windowless_stdio(log_path: Path | None = None) -> None:
    """在 pythonw.exe 无控制台环境下接管 None 的 stdout/stderr，避免 print 崩溃。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    target = log_path or (ROOT / "data" / "wayfinder.log")
    stream = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        stream = open(target, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        try:
            stream = open(os.devnull, "w", encoding="utf-8", errors="replace")
        except OSError:
            stream = None
    if stream is not None:
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream


def find_pythonw(python_exe: str | Path | None = None) -> Path | None:
    """查找与当前 Python 同目录的 pythonw.exe。"""
    exe = Path(python_exe or sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.is_file():
        return exe
    cand = exe.with_name("pythonw.exe")
    return cand if cand.is_file() else None


def is_windowless_python() -> bool:
    """当前进程是否已由 pythonw.exe 无控制台启动。"""
    if sys.platform != "win32":
        return False
    return Path(sys.executable).name.lower() == "pythonw.exe" or sys.stdout is None


def spawn_tray_background(
    host: str,
    port: int,
    *,
    open_browser: bool = True,
    wait_ready: float = 4.0,
) -> tuple[bool, str]:
    """在 Windows 控制台模式下以无窗口 pythonw.exe 拉起托盘服务。

    返回 ``(ok, message)``。
    """
    if sys.platform != "win32":
        return False, "当前系统不是 Windows"
    pythonw = find_pythonw()
    if pythonw is None:
        return False, "找不到 pythonw.exe"

    cmd = [
        str(pythonw), "-m", "wayfinder", "web",
        "--tray", "--host", host, "--port", str(port),
    ]
    if not open_browser:
        cmd.append("--no-open")

    flags = (
        getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    )
    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags,
    )

    # 等待端口就绪或子进程提前退出
    from .http import port_free

    deadline = time.monotonic() + max(0.5, wait_ready)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False, f"后台托盘进程提前退出（退出码 {proc.returncode}），请查看 data/wayfinder.log"
        if not port_free(host, port):
            return True, f"http://{host}:{port}/"
        time.sleep(0.1)
    return True, f"http://{host}:{port}/"


@lru_cache(maxsize=1)
def _setup_win32():
    """配置 64 位安全的 Win32 API 签名与结构体（进程内只初始化一次）。"""
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wintypes.ATOM

    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.UnregisterClassW.restype = wintypes.BOOL

    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND

    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LRESULT

    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT

    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE

    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadIconW.restype = wintypes.HICON

    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL

    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU

    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.AppendMenuW.restype = wintypes.BOOL

    user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    user32.SetMenuDefaultItem.restype = wintypes.BOOL

    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.DestroyMenu.restype = wintypes.BOOL

    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL

    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = wintypes.UINT

    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL

    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None

    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL

    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL

    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = LRESULT

    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    return kernel32, user32, shell32, WNDPROC, WNDCLASSEXW, NOTIFYICONDATAW


class WindowsTray:
    """Windows 系统托盘图标与右键菜单。"""

    def __init__(
        self,
        *,
        tooltip: str,
        on_open,
        on_exit,
        icon_path: Path | None = None,
    ) -> None:
        self.tooltip = tooltip[:127]
        self.on_open = on_open
        self.on_exit = on_exit
        self.icon_path = Path(icon_path) if icon_path else DEFAULT_ICON_PATH

        self._kernel32, self._user32, self._shell32, WNDPROC, self._WNDCLASSEXW, self._NOTIFYICONDATAW = _setup_win32()
        self._wndproc = WNDPROC(self._handle_message)
        self._class_name = f"SCAUWayfinderTray_{os.getpid()}"
        self._hinstance = self._kernel32.GetModuleHandleW(None)
        self._hwnd = None
        self._hicon = None
        self._custom_icon = False
        self._icon_added = False
        self._exiting = False
        self._wm_taskbar_created = self._user32.RegisterWindowMessageW("TaskbarCreated")

    def _load_icon(self):
        if self.icon_path.is_file():
            cx = self._user32.GetSystemMetrics(SM_CXSMICON) or 16
            cy = self._user32.GetSystemMetrics(SM_CYSMICON) or 16
            hicon = self._user32.LoadImageW(
                None,
                str(self.icon_path),
                IMAGE_ICON,
                cx,
                cy,
                LR_LOADFROMFILE,
            )
            if not hicon:
                hicon = self._user32.LoadImageW(
                    None,
                    str(self.icon_path),
                    IMAGE_ICON,
                    0,
                    0,
                    LR_LOADFROMFILE | LR_DEFAULTSIZE,
                )
            if hicon:
                self._custom_icon = True
                return hicon
        return self._user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR))

    def _make_nid(self):
        nid = self._NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(self._NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = self.tooltip
        return nid

    def _add_icon(self) -> None:
        if not self._hwnd:
            return
        nid = self._make_nid()
        base_size = ctypes.sizeof(self._NOTIFYICONDATAW)
        # 优先使用完整结构大小，必要时降级兼容旧版 Shell 结构大小
        sizes = [base_size]
        for fallback in (952, 936):
            if fallback < base_size:
                sizes.append(fallback)
        for sz in sizes:
            nid.cbSize = sz
            if self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                self._icon_added = True
                self._nid_size = sz
                return
        err = ctypes.get_last_error()
        print(f"[tray] Shell_NotifyIconW(NIM_ADD) 失败 (err={err})", file=sys.stderr)

    def _remove_icon(self) -> None:
        if not self._hwnd or not self._icon_added:
            return
        nid = self._make_nid()
        nid.cbSize = getattr(self, "_nid_size", ctypes.sizeof(self._NOTIFYICONDATAW))
        self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self._icon_added = False

    def _show_menu(self) -> None:
        hmenu = self._user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            self._user32.AppendMenuW(hmenu, MF_STRING, MENU_OPEN, "打开页面")
            self._user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            self._user32.AppendMenuW(hmenu, MF_STRING, MENU_EXIT, "退出服务")
            self._user32.SetMenuDefaultItem(hmenu, MENU_OPEN, 0)

            pt = wintypes.POINT()
            self._user32.GetCursorPos(ctypes.byref(pt))
            self._user32.SetForegroundWindow(self._hwnd)
            cmd = self._user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                0,
                self._hwnd,
                None,
            )
            self._user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        finally:
            self._user32.DestroyMenu(hmenu)

        if cmd == MENU_OPEN:
            self._trigger_open()
        elif cmd == MENU_EXIT:
            self.stop()

    def _trigger_open(self) -> None:
        try:
            self.on_open()
        except Exception as e:  # noqa: BLE001
            print(f"[tray] 打开页面失败: {e}", file=sys.stderr)

    def stop(self) -> None:
        """触发退出：通知业务回调并关闭消息窗口。"""
        if self._exiting:
            return
        self._exiting = True
        try:
            self.on_exit()
        except Exception as e:  # noqa: BLE001
            print(f"[tray] 退出回调异常: {e}", file=sys.stderr)
        if self._hwnd:
            self._user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    def _handle_message(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON:
            event = lparam & 0xFFFF
            if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_menu()
                return 0
            if event == WM_LBUTTONDBLCLK:
                self._trigger_open()
                return 0
        elif msg == self._wm_taskbar_created and self._wm_taskbar_created:
            self._add_icon()
            return 0
        elif msg == WM_CLOSE:
            self._remove_icon()
            self._user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            self._remove_icon()
            self._user32.PostQuitMessage(0)
            return 0
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> int:
        try:
            # 高分屏下让托盘图标与右键菜单保持清晰
            self._user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass

        wc = self._WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(self._WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = self._hinstance
        wc.lpszClassName = self._class_name
        atom = self._user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            raise OSError(f"RegisterClassExW failed: {ctypes.get_last_error()}")

        try:
            self._hwnd = self._user32.CreateWindowExW(
                0, self._class_name, "SCAU Wayfinder", 0,
                0, 0, 0, 0, None, None, self._hinstance, None,
            )
            if not self._hwnd:
                raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")

            self._hicon = self._load_icon()
            self._add_icon()

            msg = wintypes.MSG()
            while True:
                ret = self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                self._user32.TranslateMessage(ctypes.byref(msg))
                self._user32.DispatchMessageW(ctypes.byref(msg))
            return 0
        finally:
            self._remove_icon()
            if self._hicon and self._custom_icon:
                self._user32.DestroyIcon(self._hicon)
                self._hicon = None
            self._user32.UnregisterClassW(self._class_name, self._hinstance)


def serve_with_tray(
    httpd,
    url: str,
    *,
    open_browser: bool = True,
    icon_path: Path | None = None,
) -> int:
    """在后台线程运行 HTTP 服务，主线程运行 Windows 系统托盘循环。"""
    ensure_windowless_stdio()
    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="wayfinder-http")
    server_thread.start()

    if open_browser:
        timer = threading.Timer(0.6, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()

    def _shutdown_server() -> None:
        threading.Thread(target=httpd.shutdown, daemon=True, name="wayfinder-shutdown").start()

    tray = WindowsTray(
        tooltip=f"SCAU Wayfinder ({url})",
        on_open=lambda: webbrowser.open(url),
        on_exit=_shutdown_server,
        icon_path=icon_path,
    )
    try:
        return tray.run()
    except KeyboardInterrupt:
        _shutdown_server()
        return 0
    finally:
        try:
            httpd.shutdown()
        except Exception:  # noqa: BLE001
            pass
        server_thread.join(timeout=2.0)
        httpd.server_close()
