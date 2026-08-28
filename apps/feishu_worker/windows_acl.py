"""Windows private-DACL primitives for TASK-011A local onboarding state.

This module intentionally uses only documented Win32 APIs.  It never formats a
path, SID, descriptor, or operating-system error into its public exception.
"""

from __future__ import annotations

import ctypes
import os
from collections.abc import Callable
from contextlib import suppress
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path


class WindowsAclError(RuntimeError):
    """A fixed-code Windows ACL failure."""


@dataclass(frozen=True, slots=True)
class WindowsAce:
    sid: str
    allow: bool
    ace_flags: int
    access_mask: int


@dataclass(frozen=True, slots=True)
class WindowsAclInspection:
    owner_sid: str
    current_user_sid: str
    dacl_protected: bool
    entries: tuple[WindowsAce, ...]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = (
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    )


class _SidAndAttributes(ctypes.Structure):
    _fields_ = (
        ("Sid", wintypes.LPVOID),
        ("Attributes", wintypes.DWORD),
    )


class _TokenUser(ctypes.Structure):
    _fields_ = (("User", _SidAndAttributes),)


class _AclSizeInformation(ctypes.Structure):
    _fields_ = (
        ("AceCount", wintypes.DWORD),
        ("AclBytesInUse", wintypes.DWORD),
        ("AclBytesFree", wintypes.DWORD),
    )


class _AceHeader(ctypes.Structure):
    _fields_ = (
        ("AceType", wintypes.BYTE),
        ("AceFlags", wintypes.BYTE),
        ("AceSize", wintypes.WORD),
    )


class _AccessAce(ctypes.Structure):
    _fields_ = (
        ("Header", _AceHeader),
        ("Mask", wintypes.DWORD),
        ("SidStart", wintypes.DWORD),
    )


class _FileDispositionInfo(ctypes.Structure):
    _fields_ = (("DeleteFile", wintypes.BOOL),)


class WindowsLockLease:
    """Own one no-share Windows lock handle until explicit release."""

    def __init__(self, kernel32: ctypes.WinDLL, descriptor: int) -> None:
        self._kernel32 = kernel32
        self._descriptor = descriptor

    def release(self) -> None:
        descriptor, self._descriptor = self._descriptor, -1
        if descriptor < 0:
            return
        import msvcrt

        try:
            handle = msvcrt.get_osfhandle(descriptor)
            disposition = _FileDispositionInfo(DeleteFile=True)
            self._kernel32.SetFileInformationByHandle(
                handle,
                WindowsPrivateAcl._FILE_DISPOSITION_INFO,
                ctypes.byref(disposition),
                ctypes.sizeof(disposition),
            )
        finally:
            os.close(descriptor)


class WindowsPrivateAcl:
    """Create and inspect filesystem objects with an exact protected DACL."""

    _TOKEN_QUERY = 0x0008
    _TOKEN_USER = 1
    _SDDL_REVISION_1 = 1
    _SE_FILE_OBJECT = 1
    _OWNER_SECURITY_INFORMATION = 0x00000001
    _DACL_SECURITY_INFORMATION = 0x00000004
    _PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
    _SE_DACL_PROTECTED = 0x1000
    _ACL_SIZE_INFORMATION = 2
    _ACCESS_ALLOWED_ACE_TYPE = 0
    _ACCESS_DENIED_ACE_TYPE = 1
    _GENERIC_WRITE = 0x40000000
    _DELETE = 0x00010000
    _FILE_READ_ATTRIBUTES = 0x00000080
    _CREATE_NEW = 1
    _OPEN_EXISTING = 3
    _FILE_DISPOSITION_INFO = 4
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _ERROR_ALREADY_EXISTS = 183
    _ERROR_FILE_EXISTS = 80
    _ERROR_FILE_NOT_FOUND = 2

    def __init__(
        self,
        *,
        create_sddl_factory: Callable[[str], str] | None = None,
    ) -> None:
        if os.name != "nt":
            raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self._configure_prototypes()
        self._current_sid = self._read_current_user_sid()
        self._create_sddl_factory = create_sddl_factory or self._private_sddl

    @property
    def current_user_sid(self) -> str:
        return self._current_sid

    def secure_create_directory(self, path: Path) -> None:
        descriptor = self._descriptor(self._create_sddl_factory(self._current_sid))
        try:
            attributes = self._security_attributes(descriptor)
            if not self._kernel32.CreateDirectoryW(str(path), ctypes.byref(attributes)):
                error = ctypes.get_last_error()
                if error == self._ERROR_ALREADY_EXISTS:
                    raise FileExistsError(path.name)
                raise WindowsAclError("FEISHU_LOCAL_DIRECTORY_CREATE_FAILED")
        finally:
            self._local_free(descriptor)

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None:
        descriptor = self._descriptor(self._create_sddl_factory(self._current_sid))
        handle: int | None = None
        descriptor_fd: int | None = None
        created = False
        completed = False
        try:
            attributes = self._security_attributes(descriptor)
            raw_handle = self._kernel32.CreateFileW(
                str(path),
                self._GENERIC_WRITE,
                0,
                ctypes.byref(attributes),
                self._CREATE_NEW,
                self._FILE_ATTRIBUTE_NORMAL,
                None,
            )
            invalid = ctypes.c_void_p(-1).value
            if raw_handle == invalid:
                error = ctypes.get_last_error()
                if error in {self._ERROR_ALREADY_EXISTS, self._ERROR_FILE_EXISTS}:
                    raise FileExistsError(path.name)
                raise WindowsAclError("FEISHU_LOCAL_FILE_CREATE_FAILED")
            handle = int(raw_handle)
            created = True
            import msvcrt

            descriptor_fd = msvcrt.open_osfhandle(
                handle,
                os.O_WRONLY | getattr(os, "O_BINARY", 0),
            )
            handle = None  # the CRT descriptor now owns the Win32 handle
            with os.fdopen(descriptor_fd, "wb") as stream:
                descriptor_fd = None
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
                completed = True
        except (FileExistsError, WindowsAclError):
            raise
        except Exception:
            raise WindowsAclError("FEISHU_LOCAL_WRITE_FAILED") from None
        finally:
            if descriptor_fd is not None:
                with suppress(OSError):
                    os.close(descriptor_fd)
            if handle is not None:
                self._kernel32.CloseHandle(handle)
            self._local_free(descriptor)
            if created and not completed:
                with suppress(OSError):
                    path.unlink(missing_ok=True)

    def secure_acquire_lock(self, path: Path, payload: bytes) -> WindowsLockLease:
        descriptor = self._descriptor(self._create_sddl_factory(self._current_sid))
        handle: int | None = None
        descriptor_fd: int | None = None
        created = False
        completed = False
        try:
            attributes = self._security_attributes(descriptor)
            raw_handle = self._kernel32.CreateFileW(
                str(path),
                self._GENERIC_WRITE | self._DELETE,
                0,
                ctypes.byref(attributes),
                self._CREATE_NEW,
                self._FILE_ATTRIBUTE_NORMAL,
                None,
            )
            invalid = ctypes.c_void_p(-1).value
            if raw_handle == invalid:
                error = ctypes.get_last_error()
                if error in {self._ERROR_ALREADY_EXISTS, self._ERROR_FILE_EXISTS}:
                    raise FileExistsError(path.name)
                raise WindowsAclError("FEISHU_LOCAL_FILE_CREATE_FAILED")
            handle = int(raw_handle)
            created = True
            import msvcrt

            descriptor_fd = msvcrt.open_osfhandle(
                handle,
                os.O_WRONLY | getattr(os, "O_BINARY", 0),
            )
            handle = None
            view = memoryview(payload)
            while view:
                written = os.write(descriptor_fd, view)
                if written <= 0:
                    raise OSError("lock payload write failed")
                view = view[written:]
            os.fsync(descriptor_fd)
            completed = True
            lease = WindowsLockLease(self._kernel32, descriptor_fd)
            descriptor_fd = None
            return lease
        except (FileExistsError, WindowsAclError):
            raise
        except Exception:
            raise WindowsAclError("FEISHU_LOCAL_WRITE_FAILED") from None
        finally:
            if descriptor_fd is not None:
                with suppress(OSError):
                    os.close(descriptor_fd)
            if handle is not None:
                self._kernel32.CloseHandle(handle)
            self._local_free(descriptor)
            if created and not completed:
                with suppress(OSError):
                    path.unlink(missing_ok=True)

    def reclaim_stale_lock(self, path: Path) -> bool:
        raw_handle = self._kernel32.CreateFileW(
            str(path),
            self._DELETE | self._FILE_READ_ATTRIBUTES,
            0,
            None,
            self._OPEN_EXISTING,
            self._FILE_ATTRIBUTE_NORMAL,
            None,
        )
        invalid = ctypes.c_void_p(-1).value
        if raw_handle == invalid:
            return ctypes.get_last_error() == self._ERROR_FILE_NOT_FOUND
        handle = int(raw_handle)
        try:
            disposition = _FileDispositionInfo(DeleteFile=True)
            return bool(
                self._kernel32.SetFileInformationByHandle(
                    handle,
                    self._FILE_DISPOSITION_INFO,
                    ctypes.byref(disposition),
                    ctypes.sizeof(disposition),
                )
            )
        finally:
            self._kernel32.CloseHandle(handle)

    def harden_existing(self, path: Path) -> None:
        descriptor = self._descriptor(
            "D:P"
            f"(A;;FA;;;{self._current_sid})(A;;FA;;;SY)(A;;FA;;;BA)"
        )
        dacl = wintypes.LPVOID()
        present = wintypes.BOOL()
        defaulted = wintypes.BOOL()
        try:
            if not self._advapi32.GetSecurityDescriptorDacl(
                descriptor,
                ctypes.byref(present),
                ctypes.byref(dacl),
                ctypes.byref(defaulted),
            ) or not present.value:
                raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
            result = self._advapi32.SetNamedSecurityInfoW(
                str(path),
                self._SE_FILE_OBJECT,
                self._DACL_SECURITY_INFORMATION
                | self._PROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                dacl,
                None,
            )
            if result != 0:
                raise WindowsAclError("FEISHU_LOCAL_ACL_HARDEN_FAILED")
        finally:
            self._local_free(descriptor)

    def inspect(self, path: Path) -> WindowsAclInspection:
        owner = wintypes.LPVOID()
        dacl = wintypes.LPVOID()
        descriptor = wintypes.LPVOID()
        result = self._advapi32.GetNamedSecurityInfoW(
            str(path),
            self._SE_FILE_OBJECT,
            self._OWNER_SECURITY_INFORMATION | self._DACL_SECURITY_INFORMATION,
            ctypes.byref(owner),
            None,
            ctypes.byref(dacl),
            None,
            ctypes.byref(descriptor),
        )
        if result != 0 or not descriptor.value or not owner.value or not dacl.value:
            if descriptor.value:
                self._local_free(descriptor)
            raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
        try:
            control = wintypes.WORD()
            revision = wintypes.DWORD()
            if not self._advapi32.GetSecurityDescriptorControl(
                descriptor,
                ctypes.byref(control),
                ctypes.byref(revision),
            ):
                raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
            size = _AclSizeInformation()
            if not self._advapi32.GetAclInformation(
                dacl,
                ctypes.byref(size),
                ctypes.sizeof(size),
                self._ACL_SIZE_INFORMATION,
            ):
                raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
            entries: list[WindowsAce] = []
            for index in range(size.AceCount):
                ace_pointer = wintypes.LPVOID()
                if not self._advapi32.GetAce(dacl, index, ctypes.byref(ace_pointer)):
                    raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
                header = ctypes.cast(ace_pointer, ctypes.POINTER(_AceHeader)).contents
                if header.AceType not in {
                    self._ACCESS_ALLOWED_ACE_TYPE,
                    self._ACCESS_DENIED_ACE_TYPE,
                }:
                    raise WindowsAclError("FEISHU_LOCAL_ACL_UNSAFE")
                ace = ctypes.cast(ace_pointer, ctypes.POINTER(_AccessAce)).contents
                if ace_pointer.value is None:
                    raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
                sid_pointer = ctypes.c_void_p(
                    int(ace_pointer.value) + _AccessAce.SidStart.offset
                )
                entries.append(
                    WindowsAce(
                        sid=self._sid_to_string(sid_pointer),
                        allow=header.AceType == self._ACCESS_ALLOWED_ACE_TYPE,
                        ace_flags=int(header.AceFlags),
                        access_mask=int(ace.Mask),
                    )
                )
            return WindowsAclInspection(
                owner_sid=self._sid_to_string(owner),
                current_user_sid=self._current_sid,
                dacl_protected=bool(control.value & self._SE_DACL_PROTECTED),
                entries=tuple(entries),
            )
        finally:
            self._local_free(descriptor)

    def _configure_prototypes(self) -> None:
        self._kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL
        self._kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        self._kernel32.LocalFree.restype = wintypes.HLOCAL
        self._kernel32.CreateDirectoryW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(_SecurityAttributes),
        ]
        self._kernel32.CreateDirectoryW.restype = wintypes.BOOL
        self._kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(_SecurityAttributes),
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        self._kernel32.CreateFileW.restype = wintypes.HANDLE
        self._kernel32.SetFileInformationByHandle.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        self._kernel32.SetFileInformationByHandle.restype = wintypes.BOOL

        self._advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        self._advapi32.OpenProcessToken.restype = wintypes.BOOL
        self._advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._advapi32.GetTokenInformation.restype = wintypes.BOOL
        self._advapi32.ConvertSidToStringSidW.argtypes = [
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.LPWSTR),
        ]
        self._advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
        self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.ULONG),
        ]
        self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = (
            wintypes.BOOL
        )
        self._advapi32.GetNamedSecurityInfoW.argtypes = [
            wintypes.LPWSTR,
            ctypes.c_int,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.LPVOID),
        ]
        self._advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
        self._advapi32.GetSecurityDescriptorControl.argtypes = [
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.WORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
        self._advapi32.GetAclInformation.argtypes = [
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.c_int,
        ]
        self._advapi32.GetAclInformation.restype = wintypes.BOOL
        self._advapi32.GetAce.argtypes = [
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.LPVOID),
        ]
        self._advapi32.GetAce.restype = wintypes.BOOL
        self._advapi32.GetSecurityDescriptorDacl.argtypes = [
            wintypes.LPVOID,
            ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(wintypes.LPVOID),
            ctypes.POINTER(wintypes.BOOL),
        ]
        self._advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
        self._advapi32.SetNamedSecurityInfoW.argtypes = [
            wintypes.LPWSTR,
            ctypes.c_int,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.LPVOID,
        ]
        self._advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

    @staticmethod
    def _private_sddl(current_sid: str) -> str:
        return (
            f"O:{current_sid}D:P"
            f"(A;;FA;;;{current_sid})(A;;FA;;;SY)(A;;FA;;;BA)"
        )

    def _read_current_user_sid(self) -> str:
        token = wintypes.HANDLE()
        if not self._advapi32.OpenProcessToken(
            self._kernel32.GetCurrentProcess(),
            self._TOKEN_QUERY,
            ctypes.byref(token),
        ):
            raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
        try:
            required = wintypes.DWORD()
            self._advapi32.GetTokenInformation(
                token,
                self._TOKEN_USER,
                None,
                0,
                ctypes.byref(required),
            )
            if not required.value:
                raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
            buffer = ctypes.create_string_buffer(required.value)
            if not self._advapi32.GetTokenInformation(
                token,
                self._TOKEN_USER,
                buffer,
                required,
                ctypes.byref(required),
            ):
                raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
            token_user = ctypes.cast(buffer, ctypes.POINTER(_TokenUser)).contents
            return self._sid_to_string(token_user.User.Sid)
        finally:
            self._kernel32.CloseHandle(token)

    def _descriptor(self, sddl: str) -> wintypes.LPVOID:
        descriptor = wintypes.LPVOID()
        if not self._advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl,
            self._SDDL_REVISION_1,
            ctypes.byref(descriptor),
            None,
        ):
            raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
        return descriptor

    def _security_attributes(
        self,
        descriptor: wintypes.LPVOID,
    ) -> _SecurityAttributes:
        return _SecurityAttributes(
            nLength=ctypes.sizeof(_SecurityAttributes),
            lpSecurityDescriptor=descriptor,
            bInheritHandle=False,
        )

    def _sid_to_string(self, sid: wintypes.LPVOID) -> str:
        rendered = wintypes.LPWSTR()
        if not self._advapi32.ConvertSidToStringSidW(sid, ctypes.byref(rendered)):
            raise WindowsAclError("FEISHU_LOCAL_ACL_UNAVAILABLE")
        try:
            return str(rendered.value)
        finally:
            self._local_free(ctypes.cast(rendered, wintypes.LPVOID))

    def _local_free(self, value: wintypes.LPVOID) -> None:
        if value:
            self._kernel32.LocalFree(value)
