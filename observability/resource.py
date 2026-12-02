"""Low-cost process and host resource samples."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def sample_resources(path: Path) -> dict[str, int]:
    rss = 0
    available = 0
    tesseract = 0
    try:
        rss = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        try:
            import resource
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1024 if os.name == "posix" else 1)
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
    try:
        disk = shutil.disk_usage(path).free
    except OSError:
        disk = 0
    return {"rss_bytes": rss, "available_memory_bytes": available,
            "disk_free_bytes": disk, "tesseract_processes": tesseract}
