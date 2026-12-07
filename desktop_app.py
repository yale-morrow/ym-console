"""Always-on Jarvis-style Windows desktop shell for YM // Console (Edge WebView2 + Tray + Global Hotkey)."""

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from PIL import Image, ImageDraw
import pystray
import webview


def _default_droplet_target():
    val = os.environ.get("YM_DROPLET_TARGET", "").strip()
    if val:
        return val
    env_p = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "YMConsole" / "device_agent.env"
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("YM_DROPLET_TARGET="):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or "root@your-vps-ip"
    return "root@your-vps-ip"


@dataclass(frozen=True)
class AppConfig:
    """Configuration for the YM // Console desktop shell."""

    title: str = "YM // Console"
    host: str = "127.0.0.1"
    port: int = 8817
    route: str = "/hub"
    droplet_target: str = field(default_factory=_default_droplet_target)
    hotkey_label: str = "Ctrl+Alt+Space"
    app_dir: Path = Path(__file__).resolve().parent

    @property
    def base_url(self):
        return f"http://{self.host}:{self.port}"

    @property
    def hub_url(self):
        return f"{self.base_url}{self.route}"

    @property
    def health_url(self):
        return f"{self.base_url}/summary"

    @property
    def storage_dir(self):
        local_app = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        path = local_app / "YMConsole" / "webview"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def icon_path(self):
        return self.storage_dir.parent / "ym_console.ico"


class IconFactory:
    """Generates a crisp Vignelli OLED-black & Amber YM icon in memory and as .ico."""

    BG = (0, 0, 0, 255)
    CELL = (11, 13, 18, 255)
    AMBER = (235, 161, 42, 255)
    INK = (244, 245, 247, 255)

    @classmethod
    def create_image(cls, size=64):
        img = Image.new("RGBA", (size, size), cls.BG)
        draw = ImageDraw.Draw(img)
        pad = max(2, size // 16)
        draw.rectangle([pad, pad, size - pad - 1, size - pad - 1], fill=cls.CELL, outline=cls.AMBER, width=max(2, size // 24))
        # Geometric Swiss-grid "Y" (amber) + bar (white)
        cx = size // 2
        top = size // 4
        mid = int(size * 0.52)
        bot = int(size * 0.78)
        lx = int(size * 0.28)
        rx = int(size * 0.72)
        stroke = max(3, size // 12)
        draw.line([(lx, top), (cx, mid), (rx, top)], fill=cls.AMBER, width=stroke)
        draw.line([(cx, mid), (cx, bot)], fill=cls.AMBER, width=stroke)
        draw.line([(lx, int(size * 0.84)), (rx, int(size * 0.84))], fill=cls.INK, width=max(2, stroke // 2))
        return img

    @classmethod
    def ensure_ico(cls, path):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        img = cls.create_image(64)
        img.save(target, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
        return target


class WindowsInterop:
    """Windows API helpers for single-instance focus, dark titlebar, and global hotkeys."""

    MUTEX_NAME = "Local\\YMConsoleDesktopMutex_v1"
    WAKE_EVENT_NAME = "Local\\YMConsoleDesktopWake_v1"
    ERROR_ALREADY_EXISTS = 183
    WM_HOTKEY = 0x0312
    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000
    VK_SPACE = 0x20

    def __init__(self):
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.dwmapi = ctypes.windll.dwmapi
        self.kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel32.CreateMutexW.restype = wintypes.HANDLE
        self.kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel32.CreateEventW.restype = wintypes.HANDLE
        self.kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        self.kernel32.SetEvent.restype = wintypes.BOOL
        self.kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel32.WaitForSingleObject.restype = wintypes.DWORD
        self.user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        self.user32.FindWindowW.restype = wintypes.HWND
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        self.user32.AttachThreadInput.restype = wintypes.BOOL
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wintypes.BOOL
        self.user32.BringWindowToTop.argtypes = [wintypes.HWND]
        self.user32.BringWindowToTop.restype = wintypes.BOOL
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.IsIconic.argtypes = [wintypes.HWND]
        self.user32.IsIconic.restype = wintypes.BOOL
        self.user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user32.IsWindowVisible.restype = wintypes.BOOL
        self.user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self.user32.RegisterHotKey.restype = wintypes.BOOL
        self.user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.UnregisterHotKey.restype = wintypes.BOOL
        self.user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        self.user32.PeekMessageW.restype = wintypes.BOOL
        self.user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.user32.GetAsyncKeyState.restype = ctypes.c_short
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self._mutex = None
        self._wake_event = None

    def acquire_or_signal_existing(self):
        """Return True if this is the primary instance; False if an existing instance was woken."""
        self._mutex = self.kernel32.CreateMutexW(None, False, self.MUTEX_NAME)
        last_err = ctypes.get_last_error()
        already_running = last_err == self.ERROR_ALREADY_EXISTS
        self._wake_event = self.kernel32.CreateEventW(None, False, False, self.WAKE_EVENT_NAME)
        logging.info("Mutex=%s err=%s wake_event=%s", self._mutex, last_err, self._wake_event)
        if already_running and self._wake_event:
            ok = self.kernel32.SetEvent(self._wake_event)
            logging.info("Signaled existing instance: SetEvent=%s", ok)
            return False
        return True

    def watch_wakeup_signal(self, on_wake, stop_event):
        """Wait for secondary-instance launch signals and invoke on_wake()."""
        if not self._wake_event:
            return
        while not stop_event.is_set():
            res = self.kernel32.WaitForSingleObject(self._wake_event, 500)
            if res == 0 and not stop_event.is_set():
                logging.info("Wakeup signal received")
                try:
                    on_wake()
                except Exception:
                    logging.exception("Wakeup callback failed")

    def apply_dark_titlebar(self, window_title):
        """Style the Win32 window frame in pure #000000 OLED black with #1c2029 border."""
        hwnd = self.user32.FindWindowW(None, window_title)
        if not hwnd:
            return
        dark = ctypes.c_int(1)
        caption_black = ctypes.c_int(0x00000000)
        border_rule = ctypes.c_int(0x0029201C)  # BGR for #1c2029
        self.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        self.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_black), ctypes.sizeof(caption_black))
        self.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_rule), ctypes.sizeof(border_rule))

    def bring_to_front(self, window_title):
        hwnd = self.user32.FindWindowW(None, window_title)
        if not hwnd:
            return
        fg = self.user32.GetForegroundWindow()
        fg_tid = self.user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = self.kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(self.user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            if self.user32.IsIconic(hwnd):
                self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            else:
                self.user32.ShowWindow(hwnd, 5)  # SW_SHOW
            self.user32.BringWindowToTop(hwnd)
            self.user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                self.user32.AttachThreadInput(cur_tid, fg_tid, False)

    def is_foreground(self, window_title):
        hwnd = self.user32.FindWindowW(None, window_title)
        return bool(hwnd and self.user32.GetForegroundWindow() == hwnd and self.user32.IsWindowVisible(hwnd))

    def run_hotkey_loop(self, on_toggle, stop_event):
        """Poll edge-triggered global hotkeys (Ctrl+Alt+Space, Ctrl+Alt+Y, Ctrl+Shift+Space)."""
        VK_CONTROL = 0x11
        VK_SHIFT = 0x10
        VK_MENU = 0x12  # Alt
        VK_SPACE = 0x20
        VK_Y = 0x59

        def down(vk):
            return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)

        combos = (
            ("Ctrl+Alt+Space", lambda: down(VK_CONTROL) and down(VK_MENU) and down(VK_SPACE)),
            ("Ctrl+Alt+Y", lambda: down(VK_CONTROL) and down(VK_MENU) and down(VK_Y)),
            ("Ctrl+Shift+Space", lambda: down(VK_CONTROL) and down(VK_SHIFT) and down(VK_SPACE)),
        )
        logging.info("Global hotkey listener active: Ctrl+Alt+Space, Ctrl+Alt+Y, Ctrl+Shift+Space")
        was_down = {name: False for name, _ in combos}
        while not stop_event.is_set():
            for name, check in combos:
                now_down = check()
                if now_down and not was_down[name]:
                    logging.info("Global hotkey triggered: %s", name)
                    try:
                        on_toggle()
                    except Exception:
                        logging.exception("Hotkey toggle failed")
                was_down[name] = now_down
            time.sleep(0.03)


class TunnelSupervisor:
    """Keeps the loopback SSH tunnel (127.0.0.1:8817) healthy and self-healing."""

    def __init__(self, config, probe_fn=None):
        self.config = config
        self._probe_fn = probe_fn
        self._ssh_proc = None
        self._lock = threading.Lock()
        self.last_error = ""

    def is_healthy(self):
        if self._probe_fn is not None:
            return bool(self._probe_fn())
        try:
            with urlopen(self.config.health_url, timeout=1.5) as resp:
                return resp.status == 200
        except HTTPError as exc:
            return exc.code in (401, 503)
        except (URLError, TimeoutError, OSError):
            return False

    def ensure_connected(self, wait_seconds=7.0):
        """Return True if tunnel is healthy, launching a hidden ssh.exe process if needed."""
        if self.is_healthy():
            self.last_error = ""
            return True

        with self._lock:
            if self.is_healthy():
                self.last_error = ""
                return True
            self._stop_own_process()
            self._kill_stale_listeners()
            ssh_exe = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
            if not ssh_exe.exists():
                self.last_error = "OpenSSH ssh.exe not found"
                return False
            args = [
                str(ssh_exe),
                "-N",
                "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ConnectTimeout=8",
                "-o", "ServerAliveInterval=30",
                "-o", "ServerAliveCountMax=3",
                "-L", f"{self.config.host}:{self.config.port}:{self.config.host}:{self.config.port}",
                self.config.droplet_target,
            ]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._ssh_proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )

        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if self.is_healthy():
                self.last_error = ""
                return True
            if self._ssh_proc and self._ssh_proc.poll() is not None:
                break
            time.sleep(0.25)

        self.last_error = "Could not reach droplet tunnel (check network / SSH key)"
        return False

    def force_reconnect(self):
        with self._lock:
            self._stop_own_process()
        return self.ensure_connected()

    def _kill_stale_listeners(self):
        """Terminate dead ssh.exe tunnel listeners holding the local port after sleep/drop."""
        cmd = (
            f"Get-NetTCPConnection -LocalPort {self.config.port} -State Listen -ErrorAction SilentlyContinue "
            "| ForEach-Object { $p = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue; "
            "if ($p -and $p.ProcessName -eq 'ssh') { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } }"
        )
        try:
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass

    def _stop_own_process(self):
        if self._ssh_proc and self._ssh_proc.poll() is None:
            try:
                self._ssh_proc.terminate()
                self._ssh_proc.wait(timeout=2)
            except Exception:
                try:
                    self._ssh_proc.kill()
                except Exception:
                    pass
        self._ssh_proc = None

    def shutdown(self):
        with self._lock:
            self._stop_own_process()


def render_boot_html(message="CONNECTING TO DROPLET TUNNEL (127.0.0.1:8817)..."):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>YM // Console</title>
<style>
  html,body{{margin:0;height:100%;background:#000000;color:#f4f5f7;font:12px/1.5 'JetBrains Mono',Consolas,monospace;display:flex;align-items:center;justify-content:center}}
  .box{{border:1px solid #eba12a;background:#07080b;padding:24px 28px;max-width:460px;width:90%}}
  h1{{margin:0 0 8px;font-size:14px;letter-spacing:.1em;text-transform:uppercase;color:#eba12a}}
  p{{margin:0;color:#7e8796}}
</style>
</head>
<body>
  <div class="box">
    <h1>YM // CONSOLE</h1>
    <p id="status">{message}</p>
  </div>
</body>
</html>"""


class JsBridge:
    """JavaScript-to-Python bridge for native window controls inside Edge WebView2."""

    def __init__(self, shell):
        self._shell = shell

    def toggle_fullscreen(self):
        if self._shell.window:
            self._shell.window.toggle_fullscreen()
        return True

    def maximize(self):
        if self._shell.window:
            self._shell.window.maximize()
        return True


class YmDesktopShell:
    """Coordinates the native WebView2 window, system tray icon, global hotkey, and tunnel."""

    def __init__(self, config=None, *, start_hidden=False):
        self.config = config or AppConfig()
        self.start_hidden = start_hidden
        self.interop = WindowsInterop()
        self.tunnel = TunnelSupervisor(self.config)
        self.stop_event = threading.Event()
        self.window = None
        self.tray = None
        self._quitting = False
        self._visible = not start_hidden
        self._loaded_hub = False

    def _navigate(self, page_hash):
        self.show_window()
        if not self.window:
            return
        if not self._loaded_hub and self.tunnel.is_healthy():
            self.window.load_url(f"{self.config.hub_url}#{page_hash}")
            self._loaded_hub = True
        else:
            self.window.evaluate_js(f"if (window.app && window.app.router) window.app.router.go('{page_hash}');")

    def show_window(self):
        if not self.window:
            return
        self._visible = True
        self.window.show()
        self.window.restore()
        self.window.maximize()
        self.interop.apply_dark_titlebar(self.config.title)
        self.interop.bring_to_front(self.config.title)
        logging.info("Window shown")

    def hide_window(self):
        if not self.window:
            return
        self._visible = False
        self.window.hide()

    def toggle_window(self):
        if not self.window:
            return
        if self._visible and self.interop.is_foreground(self.config.title):
            self.hide_window()
        else:
            self.show_window()

    def reload_console(self):
        if not self.window:
            return
        if self.tunnel.ensure_connected():
            self._loaded_hub = True
            self.window.load_url(self.config.hub_url)
        else:
            self._loaded_hub = False
            self.window.load_html(render_boot_html(self.tunnel.last_error or "OFFLINE — RETRYING TUNNEL..."))

    def reconnect_tunnel(self):
        self.tunnel.force_reconnect()
        self.reload_console()

    def quit_app(self):
        self._quitting = True
        self.stop_event.set()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        if self.window:
            try:
                self.window.destroy()
            except Exception:
                pass
        self.tunnel.shutdown()

    def _on_closing(self):
        logging.info("Window closing event -> exiting cleanly")
        self._quitting = True
        self.stop_event.set()
        return True

    def _on_closed(self):
        logging.info("Window closed -> shutting down tray and mutex")
        self.quit_app()
        os._exit(0)

    def _start_tray(self, icon_img):
        menu = pystray.Menu(
            pystray.MenuItem(f"Show / Hide ({self.config.hotkey_label})", lambda *_: self.toggle_window(), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Home Grid", lambda *_: self._navigate("home")),
            pystray.MenuItem("Trading Bot", lambda *_: self._navigate("trading")),
            pystray.MenuItem("Fit Dash", lambda *_: self._navigate("fit-dash")),
            pystray.MenuItem("Bet App", lambda *_: self._navigate("bet-app")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Reconnect Tunnel", lambda *_: threading.Thread(target=self.reconnect_tunnel, daemon=True).start()),
            pystray.MenuItem("Reload Console", lambda *_: threading.Thread(target=self.reload_console, daemon=True).start()),
            pystray.MenuItem("Quit YM // Console", lambda *_: self.quit_app()),
        )
        self.tray = pystray.Icon("YMConsole", icon_img, "YM // Console (Ctrl+Alt+Space)", menu)
        threading.Thread(target=self.tray.run, name="ym-tray", daemon=True).start()

    def _supervisor_loop(self):
        if self.tunnel.ensure_connected():
            self._loaded_hub = True
            if self.window:
                self.window.load_url(self.config.hub_url)
        elif self.window:
            self.window.load_html(render_boot_html("WAITING FOR DROPLET TUNNEL — AUTO-RECONNECTING..."))

        last_tick = time.monotonic()
        while not self.stop_event.is_set():
            time.sleep(8)
            if self.stop_event.is_set():
                break
            now_tick = time.monotonic()
            woke_from_sleep = (now_tick - last_tick) > 20.0
            last_tick = now_tick

            was_loaded = self._loaded_hub
            healthy = False if woke_from_sleep else self.tunnel.is_healthy()
            if not healthy:
                logging.info("Tunnel unhealthy or woke from sleep (woke=%s), reconnecting...", woke_from_sleep)
                healthy = self.tunnel.force_reconnect() if woke_from_sleep else self.tunnel.ensure_connected(wait_seconds=6.0)
                if healthy and self.window:
                    self._loaded_hub = True
                    self.window.load_url(self.config.hub_url)
            elif not was_loaded and self.window:
                self._loaded_hub = True
                self.window.load_url(self.config.hub_url)

    def _on_webview_ready(self):
        logging.info("WebView ready (start_hidden=%s)", self.start_hidden)
        self.interop.apply_dark_titlebar(self.config.title)
        if not self.start_hidden and self.window:
            self.window.maximize()
        if self.start_hidden:
            threading.Timer(0.15, self.hide_window).start()
        threading.Thread(target=self._supervisor_loop, name="ym-tunnel-supervisor", daemon=True).start()
        threading.Thread(
            target=self.interop.run_hotkey_loop,
            args=(self.toggle_window, self.stop_event),
            name="ym-hotkey",
            daemon=True,
        ).start()
        threading.Thread(
            target=self.interop.watch_wakeup_signal,
            args=(self.show_window, self.stop_event),
            name="ym-wakeup",
            daemon=True,
        ).start()

    def run(self):
        if not self.interop.acquire_or_signal_existing():
            return 0
        ico_path = IconFactory.ensure_ico(self.config.icon_path)
        icon_img = IconFactory.create_image(64)
        self._start_tray(icon_img)

        self.window = webview.create_window(
            self.config.title,
            html=render_boot_html(),
            js_api=JsBridge(self),
            width=1400,
            height=860,
            min_size=(960, 620),
            hidden=False,
            minimized=self.start_hidden,
            maximized=not self.start_hidden,
            background_color="#000000",
            text_select=True,
            zoomable=True,
        )
        self.window.events.closing += self._on_closing
        self.window.events.closed += self._on_closed
        webview.start(
            func=self._on_webview_ready,
            gui="edgechromium",
            private_mode=False,
            storage_path=str(self.config.storage_dir),
            icon=str(ico_path),
        )
        self.quit_app()
        return 0


def main(argv=None):
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    cfg = AppConfig()
    log_path = cfg.storage_dir.parent / "desktop.log"
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        force=True,
    )
    parser = argparse.ArgumentParser(description="YM // Console Jarvis Desktop App")
    parser.add_argument("--tray", action="store_true", help="Start pre-warmed in the system tray")
    args = parser.parse_args(argv)
    try:
        return YmDesktopShell(config=cfg, start_hidden=args.tray).run()
    except Exception:
        logging.exception("Desktop shell crashed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
