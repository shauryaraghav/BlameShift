"""Real OS-level system and process metrics collector via psutil."""
from __future__ import annotations

import os
from typing import Any, Dict, Optional
import psutil


# Prime cpu_percent once so subsequent calls are non-blocking and accurate
psutil.cpu_percent(interval=None)
_proc_cache: Dict[int, psutil.Process] = {}


def _get_process(pid: Optional[int]) -> Optional[psutil.Process]:
    if not pid:
        return None
    try:
        proc = _proc_cache.get(pid)
        if proc is None or not proc.is_running():
            proc = psutil.Process(pid)
            proc.cpu_percent(interval=None)
            _proc_cache[pid] = proc
        return proc
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        _proc_cache.pop(pid, None)
        return None


def collect_host_metrics(disk_path: str = ".") -> Dict[str, Any]:
    vm = psutil.virtual_memory()
    try:
        disk = psutil.disk_usage(os.path.abspath(disk_path))
        disk_pct = float(disk.percent)
        disk_free_gb = round(disk.free / (1024 ** 3), 2)
    except OSError:
        disk_pct = 0.0
        disk_free_gb = 0.0

    net = psutil.net_io_counters()
    return {
        "host_cpu_pct": float(psutil.cpu_percent(interval=None)),
        "host_memory_pct": float(vm.percent),
        "host_memory_used_mb": round(vm.used / (1024 ** 2), 2),
        "host_memory_total_mb": round(vm.total / (1024 ** 2), 2),
        "host_disk_pct": disk_pct,
        "host_disk_free_gb": disk_free_gb,
        "net_bytes_sent": float(net.bytes_sent) if net else 0.0,
        "net_bytes_recv": float(net.bytes_recv) if net else 0.0,
    }


def collect_process_metrics(pid: Optional[int]) -> Dict[str, Any]:
    proc = _get_process(pid)
    if proc is None:
        return {
            "alive": False,
            "pid": pid,
            "process_cpu_pct": 0.0,
            "process_memory_mb": 0.0,
            "thread_count": 0,
            "open_connections": 0,
            "status": "stopped",
            "children": [],
        }

    try:
        with proc.oneshot():
            cpu_pct = float(proc.cpu_percent(interval=None))
            mem_info = proc.memory_info()
            threads = int(proc.num_threads())
            status = proc.status()
            create_time = proc.create_time()
            children = proc.children(recursive=True)
            total_rss = mem_info.rss
            total_cpu = cpu_pct
            child_list = []
            for child in children:
                try:
                    c_mem = child.memory_info().rss
                    c_cpu = child.cpu_percent(interval=None)
                    total_rss += c_mem
                    total_cpu += c_cpu
                    child_list.append({
                        "pid": child.pid,
                        "name": child.name(),
                        "memory_mb": round(c_mem / (1024 ** 2), 2),
                    })
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        try:
            conns = len(proc.net_connections(kind="inet"))
        except (psutil.NoSuchProcess, psutil.AccessDenied, AttributeError):
            conns = 0

        return {
            "alive": True,
            "pid": proc.pid,
            "process_cpu_pct": round(total_cpu, 2),
            "process_memory_mb": round(total_rss / (1024 ** 2), 2),
            "thread_count": threads,
            "open_connections": conns,
            "status": status,
            "create_time": create_time,
            "children": child_list,
        }
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        _proc_cache.pop(pid, None)
        return {
            "alive": False,
            "pid": pid,
            "process_cpu_pct": 0.0,
            "process_memory_mb": 0.0,
            "thread_count": 0,
            "open_connections": 0,
            "status": "terminated",
            "children": [],
        }


def find_pid_by_port(port: int) -> Optional[int]:
    """Locate a listening process PID bound to localhost:<port> if already running."""
    try:
        for conn in psutil.net_connections(kind="inet"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == port:
                if conn.pid:
                    return int(conn.pid)
    except (psutil.AccessDenied, OSError):
        pass
    return None
