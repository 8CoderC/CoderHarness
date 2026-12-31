"""Sample total GPU VRAM and available physical RAM on this Windows host."""

import ctypes
import subprocess
from threading import Event, Lock, Thread
from time import monotonic

import psutil


class PerformanceInformation(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong)] + [(name, ctypes.c_size_t) for name in (
        "commit_total", "commit_limit", "commit_peak", "physical_total", "physical_available",
        "system_cache", "kernel_total", "kernel_paged", "kernel_nonpaged", "page_size",
    )] + [(name, ctypes.c_ulong) for name in ("handle_count", "process_count", "thread_count")]


MIB = 1024 * 1024


def ram_sample():
    info = PerformanceInformation()
    info.length = ctypes.sizeof(info)
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.length):
        return {"ram_available_mib": None, "ram_total_mib": None, "system_cache_mib": None, "system_commit_mib": None}
    return {key: round(value * info.page_size / MIB) for key, value in (
        ("ram_available_mib", info.physical_available), ("ram_total_mib", info.physical_total),
        ("system_cache_mib", info.system_cache),
        ("system_commit_mib", info.commit_total),
    )}


def _gpu_activity():
    try:
        sample = subprocess.check_output([
            "nvidia-smi", "-i", "0", "--query-gpu=utilization.gpu,memory.used,memory.total,memory.free",
            "--format=csv,noheader,nounits",
        ], text=True, timeout=2, creationflags=subprocess.CREATE_NO_WINDOW)
        gpu, used, total, free = (int(value.strip()) for value in sample.split(","))
        return {"gpu_percent": gpu, "vram_used_mib": used, "vram_total_mib": total, "vram_free_mib": free}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


class HostActivity:
    """Sample host counters once per interval, shared by all tabs."""

    def __init__(self):
        self.lock = Lock()
        self.previous_time = None
        self.previous_cpu = None
        self.previous_disks = {}
        self.cached = {}

    def sample(self):
        with self.lock:
            now = monotonic()
            if self.previous_time is not None and now - self.previous_time < 2:
                return self.cached
            cpu = psutil.cpu_times()
            try:
                disks = psutil.disk_io_counters(perdisk=True) or {}
            except (OSError, RuntimeError):
                disks = {}
            cpu_percent = None
            if self.previous_cpu is not None:
                idle = cpu.idle - self.previous_cpu.idle
                busy = cpu.user + cpu.system - self.previous_cpu.user - self.previous_cpu.system
                if busy + idle > 0:
                    cpu_percent = round(100 * busy / (busy + idle), 1)
            return self._commit(now, cpu, disks, cpu_percent)

    def _commit(self, now, cpu, disks, cpu_percent):
        rates = []
        if self.previous_time is not None:
            seconds = now - self.previous_time
            for name, counters in sorted(disks.items()):
                before = self.previous_disks.get(name)
                if before is None:
                    continue
                rates.append({
                    "name": name,
                    "read_mib_s": max(0, counters.read_bytes - before.read_bytes) / MIB / seconds,
                    "write_mib_s": max(0, counters.write_bytes - before.write_bytes) / MIB / seconds,
                })
        self.previous_time, self.previous_cpu, self.previous_disks = now, cpu, disks
        self.cached = {"cpu_percent": cpu_percent, "disks": rates, **_gpu_activity()}
        return self.cached


def memory_sample():
    try:
        gpu = subprocess.check_output([
            "nvidia-smi", "-i", "0", "--query-gpu=memory.used,memory.free", "--format=csv,noheader,nounits",
        ], text=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        used, free = map(int, gpu.split(","))
    except (OSError, subprocess.SubprocessError, ValueError):
        used = free = None
    return {"vram_used_mib": used, "vram_free_mib": free, **ram_sample()}


class DeviceMemory(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint)] + [
        (name, ctypes.c_ulonglong) for name in ("total", "reserved", "free", "used")
    ]


class MemoryMonitor:
    """Read NVML directly during tests. Avoid launching nvidia-smi ten times per second."""

    def _start_nvml(self):
        try:
            driver = ctypes.CDLL("nvml.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
            self.read_memory = driver.nvmlDeviceGetMemoryInfo_v2
            get_device = driver.nvmlDeviceGetHandleByIndex_v2
            self.device = ctypes.c_void_p()
            if driver.nvmlInit_v2() == 0:
                if get_device(0, ctypes.byref(self.device)) == 0:
                    return driver
                driver.nvmlShutdown()
        except (OSError, AttributeError):
            pass
        return None

    def _sample(self):
        if self.driver is not None:
            info = DeviceMemory(version=(2 << 24) | ctypes.sizeof(DeviceMemory))
            if self.read_memory(self.device, ctypes.byref(info)) == 0:
                return {"vram_used_mib": round(info.used / MIB), "vram_free_mib": info.free // MIB, **ram_sample()}
            self.driver.nvmlShutdown()
            self.driver = None
        return memory_sample()

    def __enter__(self):
        self.driver = self._start_nvml()
        self.samples = [self._sample()]
        self.stop = Event()
        self.worker = Thread(target=self._collect, daemon=True)
        self.worker.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.worker.join()
        if self.driver is not None:
            self.driver.nvmlShutdown()

    def _collect(self):
        while not self.stop.wait(0.1 if self.driver is not None else 0.85):
            self.samples.append(self._sample())

    def metrics(self):
        vram = [s["vram_used_mib"] for s in self.samples if s["vram_used_mib"] is not None]
        free = [s["vram_free_mib"] for s in self.samples if s.get("vram_free_mib") is not None]
        ram = [s["ram_available_mib"] for s in self.samples if s["ram_available_mib"] is not None]
        return {"vram_peak_mib": max(vram, default=None), "ram_min_available_mib": min(ram, default=None),
                "vram_min_free_mib": min(free, default=None), "samples": len(self.samples)}
