"""Exact, bounded process-tree ownership for the TASK-011A foreground tools."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from ctypes import wintypes
from pathlib import Path
from typing import Protocol, cast

_ROOT = Path(__file__).resolve().parents[2]
_WINDOWS_GATE = _ROOT / "scripts" / "run_owned_process_gate.py"
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TREE_EXIT_CODE = 2
_TREE_STOP_SECONDS = 2.0


class OwnedProcessStartError(RuntimeError):
    """Fixed process-containment failure with no command or environment values."""


class OwnedProcess(Protocol):
    @property
    def pid(self) -> int: ...

    @property
    def returncode(self) -> int | None: ...

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def communicate(self, timeout: float | None = None) -> tuple[str, str]: ...


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("read_operation_count", ctypes.c_ulonglong),
        ("write_operation_count", ctypes.c_ulonglong),
        ("other_operation_count", ctypes.c_ulonglong),
        ("read_transfer_count", ctypes.c_ulonglong),
        ("write_transfer_count", ctypes.c_ulonglong),
        ("other_transfer_count", ctypes.c_ulonglong),
    ]


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("per_process_user_time_limit", ctypes.c_longlong),
        ("per_job_user_time_limit", ctypes.c_longlong),
        ("limit_flags", wintypes.DWORD),
        ("minimum_working_set_size", ctypes.c_size_t),
        ("maximum_working_set_size", ctypes.c_size_t),
        ("active_process_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority_class", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("basic_limit_information", _BasicLimitInformation),
        ("io_info", _IoCounters),
        ("process_memory_limit", ctypes.c_size_t),
        ("job_memory_limit", ctypes.c_size_t),
        ("peak_process_memory_used", ctypes.c_size_t),
        ("peak_job_memory_used", ctypes.c_size_t),
    ]


class _BasicAccountingInformation(ctypes.Structure):
    _fields_ = [
        ("total_user_time", ctypes.c_longlong),
        ("total_kernel_time", ctypes.c_longlong),
        ("this_period_total_user_time", ctypes.c_longlong),
        ("this_period_total_kernel_time", ctypes.c_longlong),
        ("total_page_fault_count", wintypes.DWORD),
        ("total_processes", wintypes.DWORD),
        ("active_processes", wintypes.DWORD),
        ("total_terminated_processes", wintypes.DWORD),
    ]


class _WindowsJob:
    def __init__(self, kernel32: ctypes.WinDLL, handle: int) -> None:
        self._kernel32 = kernel32
        self._handle = handle

    @classmethod
    def create(cls) -> _WindowsJob:
        if os.name != "nt":
            raise OwnedProcessStartError("OWNED_PROCESS_START_FAILED")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _configure_kernel32(kernel32)
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise OwnedProcessStartError("OWNED_PROCESS_START_FAILED")
        job = cls(kernel32, int(handle))
        limits = _ExtendedLimitInformation()
        limits.basic_limit_information.limit_flags = (
            _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        if not kernel32.SetInformationJobObject(
            job._handle,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(limits),
            ctypes.sizeof(limits),
        ):
            job.close_killing()
            raise OwnedProcessStartError("OWNED_PROCESS_START_FAILED")
        return job

    def assign(self, pid: int) -> None:
        process_handle = self._kernel32.OpenProcess(
            _PROCESS_TERMINATE
            | _PROCESS_SET_QUOTA
            | _PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            pid,
        )
        if not process_handle:
            raise OwnedProcessStartError("OWNED_PROCESS_START_FAILED")
        assigned = False
        closed = False
        try:
            assigned = bool(
                self._kernel32.AssignProcessToJobObject(
                    self._handle,
                    process_handle,
                )
            )
        finally:
            closed = bool(self._kernel32.CloseHandle(process_handle))
        if not assigned or not closed:
            raise OwnedProcessStartError("OWNED_PROCESS_START_FAILED")

    def terminate_and_close(self, timeout_seconds: float = _TREE_STOP_SECONDS) -> bool:
        if not self._handle:
            return False
        success = False
        try:
            active = self._active_processes()
            if active is not None:
                terminated = active == 0 or bool(
                    self._kernel32.TerminateJobObject(
                        self._handle,
                        _TREE_EXIT_CODE,
                    )
                )
                deadline = time.monotonic() + timeout_seconds
                while terminated and active > 0 and time.monotonic() < deadline:
                    time.sleep(0.01)
                    observed = self._active_processes()
                    if observed is None:
                        terminated = False
                        break
                    active = observed
                success = terminated and active == 0
        finally:
            if not self._kernel32.CloseHandle(self._handle):
                success = False
            self._handle = 0
        return success

    def close_killing(self) -> None:
        if not self._handle:
            return
        try:
            self._kernel32.TerminateJobObject(self._handle, _TREE_EXIT_CODE)
        finally:
            self._kernel32.CloseHandle(self._handle)
            self._handle = 0

    def _active_processes(self) -> int | None:
        accounting = _BasicAccountingInformation()
        if not self._kernel32.QueryInformationJobObject(
            self._handle,
            _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
            ctypes.byref(accounting),
            ctypes.sizeof(accounting),
            None,
        ):
            return None
        return int(accounting.active_processes)


class WindowsOwnedProcess:
    """Popen-compatible root plus its OS-owned Windows Job Object."""

    def __init__(self, process: subprocess.Popen[str], job: _WindowsJob) -> None:
        self._process = process
        self._job = job
        self._tree_reaped: bool | None = None

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    def poll(self) -> int | None:
        return self._process.poll()

    def wait(self, timeout: float | None = None) -> int:
        return self._process.wait(timeout=timeout)

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        stdout, stderr = self._process.communicate(timeout=timeout)
        return stdout or "", stderr or ""

    def terminate(self) -> None:
        self.terminate_tree()

    def kill(self) -> None:
        self.terminate_tree()

    def terminate_tree(self) -> bool:
        if self._tree_reaped is not None:
            return self._tree_reaped
        self._tree_reaped = self._job.terminate_and_close()
        with suppress(Exception):
            self._process.wait(timeout=0.0)
        return self._tree_reaped

    def __del__(self) -> None:
        with suppress(Exception):
            if self._tree_reaped is None:
                self._job.close_killing()


def start_owned_process(
    command: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdout: int,
    stderr: int,
) -> OwnedProcess:
    """Start a command inside an exact tree container before it can spawn children."""

    if os.name != "nt":
        return cast(
            OwnedProcess,
            subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                text=True,
                shell=False,
                env=dict(env),
                start_new_session=True,
            ),
        )
    job = _WindowsJob.create()
    process: subprocess.Popen[str] | None = None
    try:
        process = subprocess.Popen(
            [sys.executable, str(_WINDOWS_GATE), "--", *command],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=stderr,
            text=True,
            shell=False,
            env=dict(env),
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        job.assign(process.pid)
        if process.stdin is None:
            raise OwnedProcessStartError("OWNED_PROCESS_START_FAILED")
        process.stdin.write("1")
        process.stdin.flush()
        process.stdin.close()
        process.stdin = None
        return WindowsOwnedProcess(process, job)
    except BaseException:
        with suppress(Exception):
            job.close_killing()
        if process is not None:
            with suppress(Exception):
                process.kill()
                process.wait(timeout=_TREE_STOP_SECONDS)
        raise OwnedProcessStartError("OWNED_PROCESS_START_FAILED") from None


def _configure_kernel32(kernel32: ctypes.WinDLL) -> None:
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
