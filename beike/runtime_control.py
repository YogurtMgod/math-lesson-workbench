"""Cancellation and process ownership, scoped to this workbench instance."""
from contextlib import contextmanager
import ctypes
import os
import subprocess
import threading


class Cancelled(Exception):
    pass


class Cancellation:
    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.RLock()
        self.callbacks = set()

    def check(self):
        if self.event.is_set():
            raise Cancelled()

    @contextmanager
    def guard(self):
        with self.lock:
            self.check()
            yield

    @contextmanager
    def on_cancel(self, callback):
        with self.guard():
            self.callbacks.add(callback)
        try:
            yield
        finally:
            with self.lock:
                self.callbacks.discard(callback)

    def cancel(self):
        with self.lock:
            self.event.set()
            callbacks = list(self.callbacks)
        for callback in callbacks:
            try:
                callback()
            except OSError:
                pass


def cancellable(work, cancel):
    """Return immediately on cancellation even during a provider connection timeout."""
    if cancel is None:
        return work()
    cancel.check()
    done, result = threading.Event(), []

    def run():
        try:
            result.append((True, work()))
        except BaseException as error:
            result.append((False, error))
        finally:
            done.set()

    threading.Thread(target=run, name='cancellable-review', daemon=True).start()
    while not done.wait(0.03):
        cancel.check()
    cancel.check()
    ok, value = result[0]
    if not ok:
        raise value
    return value


@contextmanager
def cancellable_lock(lock, cancel):
    if cancel is None:
        with lock:
            yield
        return
    while not lock.acquire(timeout=0.03):
        cancel.check()
    try:
        cancel.check()
        yield
    finally:
        lock.release()


class WindowsJob:
    """Closing our handle terminates only processes assigned to this job and descendants."""
    def __init__(self, process_handle):
        from ctypes import wintypes as w
        size = ctypes.c_size_t

        class Basic(ctypes.Structure):
            _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                        ('flags', w.DWORD), ('minimum', size), ('maximum', size),
                        ('active', w.DWORD), ('affinity', size), ('priority', w.DWORD), ('scheduling', w.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ('read_ops', 'write_ops', 'other_ops', 'read', 'write', 'other')]

        class Extended(ctypes.Structure):
            _fields_ = [('basic', Basic), ('io', IO), ('process_memory', size), ('job_memory', size),
                        ('peak_process', size), ('peak_job', size)]

        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
        self.kernel.CreateJobObjectW.restype = w.HANDLE
        self.kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
        self.kernel.SetInformationJobObject.restype = w.BOOL
        self.kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        self.kernel.AssignProcessToJobObject.restype = w.BOOL
        self.kernel.CloseHandle.argtypes = [w.HANDLE]
        self.kernel.CloseHandle.restype = w.BOOL
        self.handle = self.kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = Extended()
        info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            self.close()
            raise OSError('无法设置备课台进程管理')
        if not self.kernel.AssignProcessToJobObject(self.handle, process_handle):
            self.close()
            raise OSError('无法绑定备课台进程管理')

    def close(self):
        if self.handle:
            handle, self.handle = self.handle, None
            self.kernel.CloseHandle(handle)


_owner = None
STOPPING = threading.Event()


def own_process_tree():
    global _owner
    if os.name == 'nt' and _owner is None:
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        _owner = WindowsJob(kernel.GetCurrentProcess())


def shutdown_supported():
    return _owner is not None


def shutdown_state():
    from .materials import LIBRARY_LOCK, ACTIVE_JOBS
    from .store import rows
    from .visual_review import active_jobs
    with LIBRARY_LOCK:
        active = {row['id'] for row in rows("SELECT id FROM jobs WHERE status IN ('queued','running')")}
        active.update(ACTIVE_JOBS)
        active.update(active_jobs())
        return {'recognizing': bool(active), 'count': len(active), 'supported': shutdown_supported()}


def prepare_shutdown(confirmed=False):
    from .materials import LIBRARY_LOCK
    from .store import db
    if type(confirmed) is not bool:
        raise ValueError('退出确认参数无效')
    with LIBRARY_LOCK:
        state = shutdown_state()
        if not state['supported']:
            raise ValueError('当前服务尚不支持完整退出，请下次正常启动后使用此按钮')
        if state['recognizing'] and not confirmed:
            return dict(state, needs_confirmation=True)
        with db() as c:
            c.execute("UPDATE jobs SET status='paused',message='程序已退出，当前页未完成的处理已终止；可继续任务' WHERE status IN ('queued','running')")
        STOPPING.set()
        return {'ok': True, 'needs_confirmation': False}


def schedule_shutdown():
    timer = threading.Timer(0.3, finish_shutdown)
    timer.daemon = True
    timer.start()


def run_process(args, *, cancel=None, **kwargs):
    if cancel is None:
        return subprocess.run(args, **kwargs)
    cancel.check()
    timeout, data = kwargs.pop('timeout', None), kwargs.pop('input', None)
    if data is not None:
        kwargs['stdin'] = subprocess.PIPE
    process = subprocess.Popen(args, **kwargs)
    job = None
    try:
        if os.name == 'nt':
            job = WindowsJob(process._handle)
        def stop():
            if job:
                job.close()
            elif process.poll() is None:
                process.kill()
        with cancel.on_cancel(stop):
            stdout, stderr = process.communicate(data, timeout=timeout)
        cancel.check()
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    finally:
        if job:
            job.close()
        if process.poll() is None:
            process.kill()
        process.wait()


def finish_shutdown():
    # The process-owned Windows Job handle closes here, including Codex/XeLaTeX children.
    os._exit(0)
