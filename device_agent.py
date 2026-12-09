"""Silent, stdlib-only Windows device telemetry agent for YM // Console."""

import argparse
import csv
import ctypes
from ctypes import wintypes
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DEFAULT_HEARTBEAT_URLS = (
    "https://your-node.tailnet.ts.net/console/device/heartbeat",
    "http://127.0.0.1:8817/console/device/heartbeat",
)
DEFAULT_INTERVAL_SECONDS = 35
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PORT_LABELS = {
    1234: "LM Studio",
    3000: "Dev Web",
    5000: "Local API",
    5173: "Vite Dev",
    7860: "Gradio UI",
    8000: "Local LLM/API",
    8080: "Local HTTP",
    8817: "YM Console",
    11434: "Ollama",
    11435: "Ollama Alt",
}

TAG_PATTERNS = (
    ("ollama", "LLM"),
    ("lm studio", "LLM"),
    ("llama", "LLM"),
    ("vllm", "LLM"),
    ("antigravity", "IDE"),
    ("python", "PY"),
    ("node", "JS"),
    ("ssh", "NET"),
    ("tailscale", "NET"),
    ("code", "IDE"),
)


def default_storage_dir():
    local_app = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    path = local_app / "YMConsole"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_env_path():
    return default_storage_dir() / "device_agent.env"


def parse_env_file(path):
    """Parse a KEY=VALUE env file without mutating os.environ."""
    values = {}
    target = Path(path)
    if not target.exists():
        return values
    for raw_line in target.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _slugify(value):
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return cleaned or "device"


def load_agent_config(config_path=None):
    """Load runtime config from %LOCALAPPDATA%\\YMConsole\\device_agent.env + os.environ."""
    env_file = Path(config_path) if config_path else default_env_path()
    file_vals = parse_env_file(env_file)

    def get_val(key, default=""):
        if key in os.environ and os.environ[key].strip():
            return os.environ[key].strip()
        return str(file_vals.get(key, default) or default).strip()

    role = get_val("YM_DEVICE_ROLE", "PC Workstation")
    default_id = "pc-workstation" if ("pc" in role.lower() or "workstation" in role.lower()) else (
        "laptop" if "laptop" in role.lower() else _slugify(socket.gethostname())
    )
    device_id = _slugify(get_val("YM_DEVICE_ID", default_id))
    urls_raw = get_val("YM_HEARTBEAT_URLS", ",".join(DEFAULT_HEARTBEAT_URLS))
    urls = [u.strip() for u in urls_raw.split(",") if u.strip()] or list(DEFAULT_HEARTBEAT_URLS)
    try:
        interval = int(get_val("YM_HEARTBEAT_INTERVAL", str(DEFAULT_INTERVAL_SECONDS)))
    except ValueError:
        interval = DEFAULT_INTERVAL_SECONDS
    interval = max(15, min(300, interval))
    token = get_val("CONSOLE_AUTH_TOKEN", "")
    drive = get_val("YM_DISK_DRIVE", os.environ.get("SystemDrive", "C:") + "\\")
    return {
        "env_file": str(env_file),
        "device_id": device_id,
        "role": role,
        "urls": urls,
        "interval_seconds": interval,
        "token": token,
        "disk_drive": drive,
    }


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def _filetime_to_int(ft):
    return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def parse_nvidia_smi_csv(output):
    """Parse one CSV line from nvidia-smi --format=csv,noheader,nounits."""
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            continue

        def metric(idx):
            try:
                value = float(parts[idx])
            except ValueError:
                return None
            return value if math.isfinite(value) else None

        def rounded_metric(idx, digits=None):
            value = metric(idx)
            return round(value, digits) if value is not None else None

        return {
            "gpu_name": parts[0][:80],
            "gpu_util_pct": rounded_metric(1, 1),
            "gpu_temp_c": rounded_metric(2, 1),
            "gpu_vram_used_mb": rounded_metric(3),
            "gpu_vram_total_mb": rounded_metric(4),
        }
    return {
        "gpu_name": "",
        "gpu_util_pct": None,
        "gpu_temp_c": None,
        "gpu_vram_used_mb": None,
        "gpu_vram_total_mb": None,
    }


NOISE_PROCS = {
    "system idle process", "memory compression", "system", "registry",
    "svchost.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe",
    "smss.exe", "dwm.exe", "fontdrvhost.exe", "sihost.exe", "taskhostw.exe",
    "ctfmon.exe", "dllhost.exe", "conhost.exe", "runtimebroker.exe",
    "searchapp.exe", "searchindexer.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "securityhealthservice.exe",
}


def parse_tasklist_csv(output, limit=8):
    """Parse Windows `tasklist /FO CSV /NH` output into top memory processes."""
    pid_names = {}
    grouped = {}
    reader = csv.reader(io.StringIO(output or ""))
    for row in reader:
        if len(row) < 5:
            continue
        name = row[0].strip()
        if not name:
            continue
        try:
            pid = int(row[1].strip())
        except ValueError:
            pid = 0
        if pid:
            pid_names[pid] = name
        low = name.lower()
        if low in NOISE_PROCS:
            continue
        mem_digits = re.sub(r"[^0-9]", "", row[4])
        mem_mb = round(int(mem_digits) / 1024.0, 1) if mem_digits else 0.0
        tag = ""
        for pat, lbl in TAG_PATTERNS:
            if pat in low:
                tag = lbl
                break
        key = low
        existing = grouped.get(key)
        if existing is None:
            grouped[key] = {"name": name[:48], "pid": pid, "mem_mb": mem_mb, "tag": tag, "count": 1}
        else:
            existing["mem_mb"] = round(existing["mem_mb"] + mem_mb, 1)
            existing["count"] += 1

    # Prioritize active LLM / IDE / Python tools alongside top RAM consumers.
    ranked = sorted(
        grouped.values(),
        key=lambda p: (1 if p["tag"] == "LLM" else 0, p["mem_mb"]),
        reverse=True,
    )
    out = []
    for item in ranked[:limit]:
        label = f"{item['name']} ({item['count']})" if item["count"] > 1 else item["name"]
        out.append({"name": label[:48], "pid": item["pid"], "mem_mb": item["mem_mb"], "tag": item["tag"]})
    return out, pid_names


def parse_netstat_ports(output, pid_names=None, limit=10):
    """Extract listening local dev/LLM TCP ports from `netstat -ano -p TCP`."""
    pid_names = pid_names or {}
    seen = {}
    for line in (output or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP":
            continue
        if parts[3].upper() != "LISTENING":
            continue
        local_addr = parts[1]
        m = re.search(r":(\d+)$", local_addr)
        if not m:
            continue
        port = int(m.group(1))
        if port not in PORT_LABELS and not (1024 <= port < 49152):
            continue
        # Only expose well-known dev/LLM ports or non-system Python/Node/Ollama listeners.
        try:
            pid = int(parts[4])
        except ValueError:
            pid = 0
        proc = pid_names.get(pid, "")
        low_proc = proc.lower()
        is_dev_proc = any(k in low_proc for k in ("ollama", "python", "node", "llama", "lmstudio", "vllm", "caddy"))
        if port not in PORT_LABELS and not is_dev_proc:
            continue
        if port not in seen:
            seen[port] = {
                "port": port,
                "process": proc[:32],
                "label": PORT_LABELS.get(port, proc[:24] or f"Port {port}"),
            }
    ordered = sorted(seen.values(), key=lambda x: (0 if x["port"] in PORT_LABELS else 1, x["port"]))
    return ordered[:limit]


class WindowsTelemetryCollector:
    """Collects Windows workstation hardware, GPU, process, and Tailscale metrics."""

    def __init__(self, *, disk_drive="C:\\"):
        self.disk_drive = disk_drive
        self._prev_cpu = None
        self._kernel32 = getattr(ctypes, "windll", None) and ctypes.windll.kernel32
        self._last_ts_ip = ""
        self._last_ts_check = 0.0

    def _run_silent(self, cmd, timeout=3.0):
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW,
            )
            if proc.returncode == 0:
                return proc.stdout
        except (OSError, subprocess.SubprocessError):
            pass
        return ""

    def _raw_cpu_times(self):
        if not self._kernel32 or not hasattr(self._kernel32, "GetSystemTimes"):
            return None
        idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
        if not self._kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return _filetime_to_int(idle), _filetime_to_int(kernel), _filetime_to_int(user)

    def read_cpu_pct(self):
        cur = self._raw_cpu_times()
        if cur is None:
            return None
        if self._prev_cpu is None:
            self._prev_cpu = cur
            time.sleep(0.35)
            cur = self._raw_cpu_times() or cur
        idle_d = cur[0] - self._prev_cpu[0]
        kern_d = cur[1] - self._prev_cpu[1]
        user_d = cur[2] - self._prev_cpu[2]
        self._prev_cpu = cur
        total = kern_d + user_d
        if total <= 0:
            return 0.0
        busy = max(0, total - idle_d)
        return round(min(100.0, (busy / total) * 100.0), 1)

    def read_ram_gb(self):
        if not self._kernel32 or not hasattr(self._kernel32, "GlobalMemoryStatusEx"):
            return None, None
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not self._kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return None, None
        total_gb = round(stat.ullTotalPhys / (1024 ** 3), 1)
        used_gb = round((stat.ullTotalPhys - stat.ullAvailPhys) / (1024 ** 3), 1)
        return used_gb, total_gb

    def read_disk_gb(self):
        try:
            usage = shutil.disk_usage(self.disk_drive)
            return round(usage.free / (1024 ** 3), 1), round(usage.total / (1024 ** 3), 1)
        except OSError:
            return None, None

    def read_uptime_hours(self):
        if not self._kernel32 or not hasattr(self._kernel32, "GetTickCount64"):
            return None
        self._kernel32.GetTickCount64.restype = ctypes.c_uint64
        ms = int(self._kernel32.GetTickCount64())
        return round(ms / 3_600_000.0, 2)

    def read_gpu(self):
        nvsmi = shutil.which("nvidia-smi")
        if not nvsmi:
            for cand in (
                r"C:\Windows\System32\nvidia-smi.exe",
                r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
            ):
                if Path(cand).exists():
                    nvsmi = cand
                    break
        if not nvsmi:
            return parse_nvidia_smi_csv("")
        out = self._run_silent(
            [
                nvsmi,
                "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            timeout=3.0,
        )
        return parse_nvidia_smi_csv(out)

    def read_tailscale_ip(self):
        now_mono = time.monotonic()
        if self._last_ts_ip and (now_mono - self._last_ts_check) < 180:
            return self._last_ts_ip
        self._last_ts_check = now_mono
        ts_bin = shutil.which("tailscale") or (
            r"C:\Program Files\Tailscale\tailscale.exe"
            if Path(r"C:\Program Files\Tailscale\tailscale.exe").exists()
            else ""
        )
        if ts_bin:
            out = self._run_silent([ts_bin, "ip", "-4"], timeout=2.5)
            ip = out.splitlines()[0].strip() if out.splitlines() else ""
            if ip:
                self._last_ts_ip = ip
                return ip
        return self._last_ts_ip

    def collect(self, *, device_id, role):
        cpu_pct = self.read_cpu_pct()
        ram_used, ram_total = self.read_ram_gb()
        disk_free, disk_total = self.read_disk_gb()
        uptime_h = self.read_uptime_hours()
        gpu = self.read_gpu()
        task_out = self._run_silent(["tasklist", "/FO", "CSV", "/NH"], timeout=4.0)
        top_procs, pid_names = parse_tasklist_csv(task_out, limit=8)
        net_out = self._run_silent(["netstat", "-ano", "-p", "TCP"], timeout=4.0)
        dev_ports = parse_netstat_ports(net_out, pid_names=pid_names, limit=10)
        return {
            "device_id": device_id,
            "hostname": socket.gethostname(),
            "role": role,
            "os_name": f"{platform.system()} {platform.release()}".strip(),
            "tailscale_ip": self.read_tailscale_ip(),
            "cpu_pct": cpu_pct,
            "ram_used_gb": ram_used,
            "ram_total_gb": ram_total,
            **gpu,
            "disk_free_gb": disk_free,
            "disk_total_gb": disk_total,
            "uptime_hours": uptime_h,
            "top_processes": top_procs,
            "dev_ports": dev_ports,
        }


def post_heartbeat(payload, *, urls, token="", timeout=6.0, opener=None):
    """POST telemetry payload across candidate Tailscale endpoints until one succeeds."""
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "YM-DeviceAgent/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    fn = opener or urlopen
    last_err = None
    for url in urls:
        req = Request(url, data=body, headers=headers, method="POST")
        try:
            with fn(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return json.loads(raw) if raw else {"ok": True, "url": url}
        except HTTPError as exc:
            last_err = f"HTTP {exc.code} from {url}"
            if exc.code in (401, 403):
                raise RuntimeError(last_err) from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            last_err = f"{type(exc).__name__} on {url}: {exc}"
    raise RuntimeError(last_err or "No heartbeat endpoint reachable")


def acquire_single_instance_mutex(name="Local\\YMConsoleDeviceAgent_v1"):
    """Return mutex handle if primary agent instance, or None if already running."""
    kernel32 = getattr(ctypes, "windll", None) and ctypes.windll.kernel32
    if not kernel32 or not hasattr(kernel32, "CreateMutexW"):
        return True
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle or True


def run_agent(cfg, *, once=False):
    collector = WindowsTelemetryCollector(disk_drive=cfg["disk_drive"])
    if once:
        payload = collector.collect(device_id=cfg["device_id"], role=cfg["role"])
        res = post_heartbeat(payload, urls=cfg["urls"], token=cfg["token"])
        print(json.dumps({"sent": payload, "response": res}, indent=2))
        return 0

    mutex = acquire_single_instance_mutex()
    if mutex is None:
        logging.info("Another YM device_agent instance is already running; exiting.")
        return 0

    backoff = cfg["interval_seconds"]
    while True:
        try:
            payload = collector.collect(device_id=cfg["device_id"], role=cfg["role"])
            post_heartbeat(payload, urls=cfg["urls"], token=cfg["token"])
            backoff = cfg["interval_seconds"]
        except Exception as exc:
            logging.warning("Heartbeat failed (retrying quietly): %s", exc)
            backoff = min(180, max(cfg["interval_seconds"], backoff * 2))
        time.sleep(backoff)


def main(argv=None):
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="Path to device_agent.env")
    parser.add_argument("--once", action="store_true", help="Collect and send one heartbeat, then exit")
    parser.add_argument("--dry-run", action="store_true", help="Collect telemetry and print JSON without sending")
    args = parser.parse_args(argv)

    log_path = default_storage_dir() / "device_agent.log"
    handler = RotatingFileHandler(log_path, maxBytes=262144, backupCount=2, encoding="utf-8")
    logging.basicConfig(
        handlers=[handler],
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        force=True,
    )

    cfg = load_agent_config(args.config)
    if args.dry_run:
        collector = WindowsTelemetryCollector(disk_drive=cfg["disk_drive"])
        print(json.dumps(collector.collect(device_id=cfg["device_id"], role=cfg["role"]), indent=2))
        return 0
    return run_agent(cfg, once=args.once)


if __name__ == "__main__":
    raise SystemExit(main())
