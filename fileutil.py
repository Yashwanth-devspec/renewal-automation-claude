"""
fileutil.py — small helpers that make file saving and long runs behave the
same on Windows, macOS and Linux.
"""
import contextlib
import os
import subprocess
import sys
import time


def safe_replace(src: str, dst: str, wait_seconds: float = 10.0):
    """
    os.replace, but patient on Windows: there a file can't be replaced while
    another program (e.g. the dashboard reading renewals.csv) has it open for a
    moment. Retries briefly instead of crashing the run.
    """
    deadline = time.time() + wait_seconds
    delay = 0.05
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.time() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


@contextlib.contextmanager
def keep_awake():
    """
    Stop the computer from going to sleep while a run is going (the screen may
    still turn off). Windows: SetThreadExecutionState on this thread. macOS:
    caffeinate for as long as this process lives. Linux servers don't sleep.
    Never raises.
    """
    if sys.platform == "win32":
        try:
            import ctypes
            ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        except Exception:
            pass
        try:
            yield
        finally:
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)   # back to normal
            except Exception:
                pass
        return
    proc = None
    if sys.platform == "darwin":
        try:
            proc = subprocess.Popen(["caffeinate", "-is", "-w", str(os.getpid())],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            proc = None
    try:
        yield
    finally:
        if proc is not None:
            proc.terminate()
