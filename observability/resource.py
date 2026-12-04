"""Low-cost process and host resource samples."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def _windows_resource_sample() -> tuple[int, int]:
    rss = 0
    available = 0
    try:
        import ctypes
        from ctypes import wintypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        memory_status = ctypes.windll.kernel32.GlobalMemoryStatusEx
        memory_status.argtypes = [ctypes.POINTER(MemoryStatus)]
        memory_status.restype = wintypes.BOOL
        if memory_status(ctypes.byref(status)):
            available = int(status.ullAvailPhys)

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(ProcessMemoryCounters)
        process = ctypes.windll.kernel32.GetCurrentProcess()
        process_memory = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        process_memory.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        process_memory.restype = wintypes.BOOL
        if process_memory(
            process, ctypes.byref(counters), counters.cb
        ):
            rss = int(counters.WorkingSetSize)
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return rss, available


def sample_resources(path: Path) -> dict[str, int]:
    rss = 0
    available = 0
    tesseract = 0
    try:
        rss = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        if os.name == "nt":
            rss, available = _windows_resource_sample()
        else:
            try:
                import resource
                rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
            except (ImportError, OSError):
                pass
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                available = int(line.split()[1]) * 1024
                break
        for process in Path("/proc").iterdir():
            if process.name.isdigit():
                try:
                    if (process / "comm").read_text(encoding="ascii").strip() == "tesseract":
                        tesseract += 1
                except OSError:
                    continue
    except OSError:
        pass
    if os.name == "nt" and not available:
        _, available = _windows_resource_sample()
    try:
        disk = shutil.disk_usage(path).free
    except OSError:
        disk = 0
    return {"rss_bytes": rss, "available_memory_bytes": available,
            "disk_free_bytes": disk, "tesseract_processes": tesseract}
