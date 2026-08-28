"""Offline filesystem safety regression for TASK-011A onboarding."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from apps.feishu_worker.onboarding_state import (
    AclAdapter,
    AclEntry,
    AclPrincipal,
    AclSnapshot,
    AtomicProfileUpdater,
    FeishuOnboardingLocalError,
    FeishuProfileRecoveryStatus,
    LockLease,
    OnboardingFileSecurity,
    OnboardingLocalPaths,
    OnboardingPrivateStore,
    PlatformAclAdapter,
)
from imaging_domain.feishu_onboarding import (
    FeishuOnboardingMode,
    FeishuOnboardingOutcome,
    FeishuOnboardingState,
    FeishuOnboardingStatusCode,
    onboarding_evidence,
    prepare_onboarding_session,
)

NOW = datetime(2026, 8, 12, 8, 0, tzinfo=UTC)


class _AlwaysIgnored:
    def is_ignored(self, path: Path) -> bool:
        del path
        return True


class _FakeLease(LockLease):
    def __init__(self, acl: _FakeAcl, path: Path) -> None:
        self._acl = acl
        self._path = path

    def release(self) -> None:
        with self._acl.guard:
            self._acl.active_locks.discard(self._path)
            self._path.unlink(missing_ok=True)


class _FakeAcl(AclAdapter):
    def __init__(self, snapshot: AclSnapshot | None = None) -> None:
        self.snapshot = snapshot or AclSnapshot(
            owner_is_current_user=True,
            entries=(
                AclEntry(AclPrincipal.CURRENT_USER, True, True, True),
                AclEntry(AclPrincipal.SYSTEM, True, True, True),
                AclEntry(AclPrincipal.ADMINISTRATORS, True, True, True),
            ),
        )
        self.applied: list[Path] = []
        self.events: list[tuple[str, Path, int]] = []
        self.fail_secure_create_for: set[str] = set()
        self.snapshots_by_name: dict[str, AclSnapshot] = {}
        self.active_locks: set[Path] = set()
        self.guard = threading.Lock()

    def secure_create_directory(self, path: Path) -> None:
        self.events.append(("directory_create_attempt", path, 0))
        os.mkdir(path, mode=0o700)
        self.events.append(("private_directory_created", path, 0))

    def secure_create_exclusive(self, path: Path, payload: bytes) -> None:
        self.events.append(("create_attempt", path, len(payload)))
        if path.name in self.fail_secure_create_for:
            raise OSError("synthetic secure-create failure")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self.events.append(("private_handle_created", path, len(payload)))
        try:
            with os.fdopen(descriptor, "wb") as stream:
                self.events.append(("payload_write", path, len(payload)))
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def harden_existing(self, path: Path) -> None:
        self.applied.append(path)

    def secure_acquire_lock(self, path: Path, payload: bytes) -> LockLease:
        with self.guard:
            self.secure_create_exclusive(path, payload)
            self.active_locks.add(path)
        return _FakeLease(self, path)

    def reclaim_stale_lock(self, path: Path) -> bool:
        with self.guard:
            if path in self.active_locks:
                return False
            path.unlink(missing_ok=True)
            return True

    def inspect(self, path: Path) -> AclSnapshot:
        return self.snapshots_by_name.get(path.name, self.snapshot)


def _profile() -> bytes:
    return (
        b"# synthetic local profile\r\n"
        b"APP_ENV=feishu_worker\r\n"
        b"FEISHU_APP_ID=cli_synthetic_user_value\r\n"
        b"FEISHU_APP_SECRET=synthetic-secret-preserve-byte-for-byte\r\n"
        b"FEISHU_LIVE_MODE=provision\r\n"
        b"FEISHU_PROVISION_FETCH_BOT_INFO=false\r\n"
        b"FEISHU_INTERNAL_TENANT_ID=\r\n"
        b"FEISHU_INTERNAL_USER_ID=\r\n"
        b"FEISHU_INTERNAL_PERMISSION_SCOPE_ID=\r\n"
        b"FEISHU_TENANT_KEY=\r\n"
        b"FEISHU_USER_OPEN_ID=\r\n"
        b"FEISHU_BOT_OPEN_ID=\r\n"
        b"FEISHU_GROUP_CHAT_ID=\r\n"
        b"DB_MIGRATION_URL=\r\n"
        b"DB_URL=\r\n"
        b"DB_RUNTIME_ROLE=\r\n"
        b"UNRELATED_SETTING=preserve-this-line\r\n"
    )


def _workspace(tmp_path: Path, *, content: bytes | None = None) -> tuple[
    OnboardingLocalPaths, _FakeAcl
]:
    paths = OnboardingLocalPaths.for_test(tmp_path)
    paths.profile.write_bytes(_profile() if content is None else content)
    acl = _FakeAcl()
    return paths, acl


def _updater(paths: OnboardingLocalPaths, acl: _FakeAcl, **kwargs: object) -> AtomicProfileUpdater:
    return AtomicProfileUpdater(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
        **kwargs,  # type: ignore[arg-type]
    )


def test_fixed_paths_are_root_anchored_and_have_no_runtime_path_parameter() -> None:
    paths = OnboardingLocalPaths.production()
    assert paths.private_directory == paths.workspace_root / ".task011a-local"
    assert paths.profile == paths.workspace_root / ".env.task011a.local"
    assert paths.session.name == "onboarding-session.private.json"
    assert paths.challenge.name == "onboarding-challenges.txt"
    assert paths.evidence.name == "onboarding-evidence.json"
    assert paths.onboarding_lock.name == "onboarding-session.lock"
    assert paths.onboarding_recovery.name == "onboarding-session.recovery.json"
    assert paths.profile_lock.name == "profile-update.lock"


def test_private_store_writes_only_short_lived_challenges_and_redacted_evidence(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    store.write_prepared(transition.session, evidence)
    loaded_session, loaded_evidence = store.read_prepared()
    assert loaded_session == transition.session
    assert loaded_evidence == evidence

    challenge = paths.challenge.read_text(encoding="utf-8")
    assert "TASK011A-DISCOVERY-DIRECT:" in challenge
    assert "TASK011A-DISCOVERY-GROUP:" in challenge
    assert "expires_at=" in challenge
    for forbidden in (
        "cli_synthetic_app",
        "ou_synthetic_bot",
        "tenant",
        "DB_",
        "secret",
    ):
        assert forbidden not in challenge

    public = paths.evidence.read_text(encoding="utf-8")
    for forbidden in ("cli_", "ou_", "oc_", "tenant_key", "open_id", "app_secret"):
        assert forbidden not in public.lower()
    private = paths.session.read_text(encoding="utf-8")
    assert "cli_synthetic_app" in private
    assert "ou_synthetic_bot" in private

    for private_file in (
        paths.onboarding_lock,
        paths.challenge_temporary,
        paths.evidence_temporary,
        paths.session_temporary,
        paths.onboarding_recovery,
    ):
        create_index = next(
            index
            for index, event in enumerate(acl.events)
            if event[0] == "private_handle_created" and event[1] == private_file
        )
        payload_index = next(
            index
            for index, event in enumerate(acl.events)
            if event[0] == "payload_write" and event[1] == private_file
        )
        assert create_index < payload_index
    assert not acl.applied


def test_private_store_replaces_session_last_as_the_commit_marker(tmp_path: Path) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    destinations: list[Path] = []

    def record_replace(source: Path, destination: Path) -> None:
        os.replace(source, destination)
        destinations.append(destination)

    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
        replace=record_replace,
    )
    store.write_prepared(transition.session, evidence)
    assert destinations == [paths.challenge, paths.evidence, paths.session]
    assert paths.session.exists()
    assert not paths.onboarding_recovery.exists()


def test_reader_rejects_evidence_that_does_not_hash_the_committed_session(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    store.write_prepared(transition.session, evidence)
    tampered = evidence.model_copy(
        update={
            "hashes": evidence.hashes.model_copy(
                update={"session_sha256": "f" * 64}
            )
        }
    )
    paths.evidence.write_text(tampered.model_dump_json(), encoding="utf-8")

    with pytest.raises(FeishuOnboardingLocalError, match="EVIDENCE_CONTENT_UNSAFE"):
        store.read_prepared()


@pytest.mark.parametrize("failure_at", [1, 2])
def test_prepare_replace_interruption_never_leaves_a_trusted_mixed_generation(
    tmp_path: Path,
    failure_at: int,
) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    replacements = 0

    def interrupted_replace(source: Path, destination: Path) -> None:
        nonlocal replacements
        replacements += 1
        if replacements == failure_at:
            raise OSError("synthetic replace interruption")
        os.replace(source, destination)

    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
        replace=interrupted_replace,
    )
    with pytest.raises(FeishuOnboardingLocalError, match="WRITE_FAILED"):
        store.write_prepared(transition.session, evidence)
    assert not paths.session.exists()
    assert not any(
        path.exists()
        for path in (
            paths.challenge_temporary,
            paths.evidence_temporary,
            paths.session_temporary,
        )
    )
    assert not paths.onboarding_lock.exists()
    if failure_at == 1:
        assert not paths.challenge.exists()
        assert not paths.onboarding_recovery.exists()
    else:
        assert paths.challenge.exists()
        assert paths.onboarding_recovery.exists()
        with pytest.raises(FeishuOnboardingLocalError, match="RECOVERY_REQUIRED"):
            store.read_prepared()


def test_prepare_refuses_to_overwrite_an_existing_generation(tmp_path: Path) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    store.write_prepared(transition.session, evidence)
    old_generation = {
        path: path.read_bytes()
        for path in (paths.challenge, paths.evidence, paths.session)
    }

    with pytest.raises(FeishuOnboardingLocalError, match="RECOVERY_REQUIRED"):
        store.write_prepared(transition.session, evidence)
    assert {path: path.read_bytes() for path in old_generation} == old_generation
    assert not paths.onboarding_lock.exists()


def test_two_concurrent_prepare_calls_cannot_overwrite_each_other(tmp_path: Path) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    first_replace_started = threading.Event()
    release_first = threading.Event()

    def blocking_replace(source: Path, destination: Path) -> None:
        if destination == paths.challenge:
            first_replace_started.set()
            assert release_first.wait(timeout=5)
        os.replace(source, destination)

    first = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
        replace=blocking_replace,
    )
    second = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(first.write_prepared, transition.session, evidence)
        assert first_replace_started.wait(timeout=5)
        with pytest.raises(FeishuOnboardingLocalError, match="ONBOARDING_LOCKED"):
            second.write_prepared(transition.session, evidence)
        release_first.set()
        future.result(timeout=5)
    assert first.read_prepared() == (transition.session, evidence)


@pytest.mark.parametrize(
    ("session_update", "evidence_update"),
    [
        ({"state": FeishuOnboardingState.CAPTURED}, {}),
        ({}, {"mode": FeishuOnboardingMode.DISCOVERY_CAPTURE}),
        ({}, {"status_code": FeishuOnboardingStatusCode.DISCOVERY_CAPTURED}),
        ({}, {"outcome": FeishuOnboardingOutcome.INCONCLUSIVE}),
    ],
)
def test_write_prepared_accepts_only_the_exact_prepare_bundle(
    tmp_path: Path,
    session_update: dict[str, object],
    evidence_update: dict[str, object],
) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    with pytest.raises(FeishuOnboardingLocalError, match="PREPARE_INPUT_INVALID"):
        store.write_prepared(
            transition.session.model_copy(update=session_update),
            evidence.model_copy(update=evidence_update),
        )
    assert not paths.session.exists()


def test_secure_create_rejects_broad_acl_or_creation_failure_without_residue(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    acl.snapshots_by_name[paths.challenge_temporary.name] = AclSnapshot(
        owner_is_current_user=True,
        entries=(AclEntry(AclPrincipal.EVERYONE, True, True, False),),
    )
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        store.write_prepared(transition.session, evidence)
    assert not any(paths.private_directory.iterdir())

    acl.snapshots_by_name.clear()
    acl.fail_secure_create_for.add(paths.challenge_temporary.name)
    with pytest.raises(FeishuOnboardingLocalError, match="WRITE_FAILED"):
        store.write_prepared(transition.session, evidence)
    assert not any(paths.private_directory.iterdir())


@pytest.mark.parametrize(
    "principal",
    [
        AclPrincipal.EVERYONE,
        AclPrincipal.USERS,
        AclPrincipal.AUTHENTICATED_USERS,
        AclPrincipal.OTHER,
    ],
)
def test_acl_rejects_any_broad_or_unknown_read_access(
    tmp_path: Path, principal: AclPrincipal
) -> None:
    paths, _ = _workspace(tmp_path)
    acl = _FakeAcl(
        AclSnapshot(
            owner_is_current_user=True,
            entries=(AclEntry(principal, True, True, False),),
        )
    )
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        OnboardingFileSecurity(paths, acl).assert_private_acl(paths.profile)


def test_acl_allows_only_current_user_system_and_administrators(tmp_path: Path) -> None:
    paths, acl = _workspace(tmp_path)
    OnboardingFileSecurity(paths, acl).assert_private_acl(paths.profile)
    acl.snapshot = AclSnapshot(owner_is_current_user=False, entries=acl.snapshot.entries)
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        OnboardingFileSecurity(paths, acl).assert_private_acl(paths.profile)


@pytest.mark.parametrize(
    "entry",
    [
        AclEntry(
            AclPrincipal.EVERYONE,
            True,
            False,
            False,
            full_control=False,
            access_mask=0x00040000,
        ),
        AclEntry(
            AclPrincipal.CURRENT_USER,
            True,
            False,
            False,
            full_control=False,
            access_mask=0x00080000,
        ),
    ],
)
def test_acl_rejects_allow_ace_with_control_rights_even_without_data_access(
    tmp_path: Path,
    entry: AclEntry,
) -> None:
    paths, _ = _workspace(tmp_path)
    acl = _FakeAcl(AclSnapshot(owner_is_current_user=True, entries=(entry,)))
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        OnboardingFileSecurity(paths, acl).assert_private_acl(paths.profile)


@pytest.mark.parametrize("ace_flags", [0x01, 0x02, 0x04, 0x08, 0x10])
def test_acl_rejects_every_inheritance_or_propagation_flag(
    tmp_path: Path,
    ace_flags: int,
) -> None:
    paths, _ = _workspace(tmp_path)
    acl = _FakeAcl(
        AclSnapshot(
            owner_is_current_user=True,
            entries=(
                AclEntry(
                    AclPrincipal.CURRENT_USER,
                    True,
                    True,
                    True,
                    ace_flags=ace_flags,
                ),
            ),
        )
    )
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        OnboardingFileSecurity(paths, acl).assert_private_acl(paths.profile)


def test_windows_acl_atomically_creates_private_directory_and_file(
    tmp_path: Path,
) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific ACL integration")
    adapter = PlatformAclAdapter()
    directory = tmp_path / "synthetic-private-directory"
    adapter.secure_create_directory(directory)
    target = directory / "synthetic-private-file"
    adapter.secure_create_exclusive(target, b"synthetic")

    for path in (directory, target):
        snapshot = adapter.inspect(path)
        assert snapshot.owner_is_current_user is True
        assert snapshot.dacl_protected is True
        assert snapshot.required_principals == {
            AclPrincipal.CURRENT_USER,
            AclPrincipal.SYSTEM,
            AclPrincipal.ADMINISTRATORS,
        }
        assert {entry.principal for entry in snapshot.entries} == (
            snapshot.required_principals
        )
        assert all(
            entry.allow
            and entry.full_control
            and not entry.inherited
            and entry.ace_flags == 0
            and entry.can_read
            and entry.can_write
            for entry in snapshot.entries
        )
    assert target.read_bytes() == b"synthetic"


@pytest.mark.parametrize("broad_principal", ["S-1-1-0", "current-user"])
def test_windows_acl_actual_inspection_rejects_write_dacl_only_allow_ace(
    tmp_path: Path,
    broad_principal: str,
) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific ACL integration")
    from apps.feishu_worker.windows_acl import WindowsPrivateAcl

    def unsafe_sddl(current_sid: str) -> str:
        principal = current_sid if broad_principal == "current-user" else broad_principal
        required_current = (
            "" if principal == current_sid else f"(A;;FA;;;{current_sid})"
        )
        return (
            f"O:{current_sid}D:P{required_current}"
            f"(A;;FA;;;SY)(A;;FA;;;BA)(A;;WD;;;{principal})"
        )

    adapter = PlatformAclAdapter(
        windows_adapter=WindowsPrivateAcl(create_sddl_factory=unsafe_sddl)
    )
    target = tmp_path / f"synthetic-broad-{broad_principal}"
    adapter.secure_create_exclusive(target, b"synthetic")
    snapshot = adapter.inspect(target)
    assert any(entry.access_mask & 0x00040000 for entry in snapshot.entries)
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        OnboardingFileSecurity(
            OnboardingLocalPaths.for_test(tmp_path), adapter
        ).assert_private_acl(target)


def test_windows_acl_create_new_is_concurrency_safe(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific ACL integration")
    adapter = PlatformAclAdapter()
    target = tmp_path / "synthetic-create-new"

    def create_once() -> str:
        try:
            adapter.secure_create_exclusive(target, b"synthetic")
        except FileExistsError:
            return "exists"
        return "created"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(lambda _: create_once(), range(2)))
    assert outcomes == ["created", "exists"]
    OnboardingFileSecurity(
        OnboardingLocalPaths.for_test(tmp_path), adapter
    ).assert_private_acl(target)


def test_windows_os_lock_distinguishes_active_and_crashed_writer_without_pid_signal(
    tmp_path: Path,
) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific lock integration")
    adapter = PlatformAclAdapter()
    active = tmp_path / "synthetic-active.lock"
    lease = adapter.secure_acquire_lock(active, b"")
    assert adapter.reclaim_stale_lock(active) is False
    assert os.getpid() > 0  # the probe did not signal or terminate this process
    lease.release()

    crashed = tmp_path / "synthetic-crashed.lock"
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import os,sys; from pathlib import Path; "
                "from apps.feishu_worker.onboarding_state import PlatformAclAdapter; "
                "lease=PlatformAclAdapter().secure_acquire_lock(Path(sys.argv[1]),b'partial'); "
                "os._exit(0)"
            ),
            str(crashed),
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert child.returncode == 0
    assert child.stdout == child.stderr == ""
    assert crashed.exists()
    assert adapter.reclaim_stale_lock(crashed) is True
    assert not crashed.exists()

    class _UnknownWindowsLock:
        def reclaim_stale_lock(self, path: Path) -> bool:
            del path
            raise PermissionError

    unknown = PlatformAclAdapter(windows_adapter=_UnknownWindowsLock())
    assert unknown.reclaim_stale_lock(tmp_path / "unknown.lock") is False


def test_windows_acl_write_failure_closes_handle_and_removes_residue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific ACL integration")
    adapter = PlatformAclAdapter()
    target = tmp_path / "synthetic-write-failure"
    original_fdopen = os.fdopen
    with monkeypatch.context() as scoped:
        scoped.setattr(
            os,
            "fdopen",
            lambda *args, **kwargs: (_ for _ in ()).throw(OSError("synthetic")),
        )
        with pytest.raises(FeishuOnboardingLocalError, match="WRITE_FAILED"):
            adapter.secure_create_exclusive(target, b"synthetic")
    assert not target.exists()
    assert os.fdopen is original_fdopen
    adapter.secure_create_exclusive(target, b"synthetic-retry")
    assert target.read_bytes() == b"synthetic-retry"
    OnboardingFileSecurity(
        OnboardingLocalPaths.for_test(tmp_path), adapter
    ).assert_private_acl(target)


def test_windows_inherited_acl_is_rejected_before_explicit_harden(
    tmp_path: Path,
) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific ACL integration")
    paths = OnboardingLocalPaths.for_test(tmp_path)
    paths.profile.write_bytes(b"synthetic")
    security = OnboardingFileSecurity(paths, PlatformAclAdapter())
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        security.assert_private_acl(paths.profile)


def test_windows_profile_harden_does_not_read_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if os.name != "nt":
        pytest.skip("Windows-specific ACL integration")
    paths = OnboardingLocalPaths.for_test(tmp_path)
    paths.profile.write_bytes(b"synthetic-profile-content")
    security = OnboardingFileSecurity(paths, PlatformAclAdapter())

    def reject_read(self: Path) -> bytes:
        del self
        raise AssertionError("profile content must not be read while hardening")

    monkeypatch.setattr(Path, "read_bytes", reject_read)
    security.harden_existing_profile()
    security.assert_private_acl(paths.profile)


def test_profile_update_preserves_user_values_comments_and_unmanaged_lines_bytewise(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    updater = _updater(paths, acl)
    original = paths.profile.read_bytes()
    old_hash = updater.snapshot_sha256()
    new_hash = updater.update(
        {
            "FEISHU_LIVE_MODE": "onboarding-finalize",
            "FEISHU_ONBOARDING_ENABLED": "true",
            "FEISHU_TENANT_KEY": "tenant_synthetic",
            "FEISHU_USER_OPEN_ID": "ou_synthetic_user",
            "FEISHU_BOT_OPEN_ID": "ou_synthetic_bot",
            "FEISHU_GROUP_CHAT_ID": "oc_synthetic_group",
            "FEISHU_INTERNAL_TENANT_ID": "00000000-0000-0000-0000-000000000001",
            "FEISHU_INTERNAL_USER_ID": "00000000-0000-0000-0000-000000000002",
            "FEISHU_INTERNAL_PERMISSION_SCOPE_ID": "00000000-0000-0000-0000-000000000003",
            "DB_MIGRATION_URL": "synthetic-db-migration",
            "DB_URL": "synthetic-db-runtime",
            "DB_RUNTIME_ROLE": "synthetic_runtime_role",
        },
        expected_sha256=old_hash,
    )
    updated = paths.profile.read_bytes()
    assert new_hash == hashlib.sha256(updated).hexdigest()
    for unchanged in (
        b"# synthetic local profile\r\n",
        b"FEISHU_APP_ID=cli_synthetic_user_value\r\n",
        b"FEISHU_APP_SECRET=synthetic-secret-preserve-byte-for-byte\r\n",
        b"UNRELATED_SETTING=preserve-this-line\r\n",
    ):
        assert unchanged in original
        assert unchanged in updated
    assert b"FEISHU_TENANT_KEY=tenant_synthetic\r\n" in updated
    assert updated.endswith(b"FEISHU_ONBOARDING_ENABLED=true\r\n")
    assert not paths.profile_temporary.exists()
    assert not paths.profile_recovery.exists()
    assert not paths.profile_lock.exists()


def test_profile_update_rejects_unknown_field_missing_field_and_cas_mismatch(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    updater = _updater(paths, acl)
    current = updater.snapshot_sha256()
    with pytest.raises(FeishuOnboardingLocalError, match="UPDATE_FIELDS_INVALID"):
        updater.update({"FEISHU_APP_SECRET": "replacement"}, expected_sha256=current)
    with pytest.raises(FeishuOnboardingLocalError, match="CHANGED"):
        updater.update({"FEISHU_TENANT_KEY": "tenant"}, expected_sha256="0" * 64)

    paths.profile.write_bytes(_profile().replace(b"FEISHU_TENANT_KEY=\r\n", b""))
    missing_updater = _updater(paths, acl)
    with pytest.raises(FeishuOnboardingLocalError, match="MANAGED_FIELD_MISSING"):
        missing_updater.update(
            {"FEISHU_TENANT_KEY": "tenant"},
            expected_sha256=missing_updater.snapshot_sha256(),
        )


@pytest.mark.parametrize(
    "content",
    [
        b"\xffFEISHU_APP_ID=synthetic-x\nFEISHU_APP_SECRET=synthetic-y\n",
        b"FEISHU_APP_ID=synthetic-x\nFEISHU_APP_ID=synthetic-y\n"
        b"FEISHU_APP_SECRET=synthetic-z\n",
        b"export FEISHU_APP_ID=synthetic-x\nFEISHU_APP_SECRET=synthetic-y\n",
        b"FEISHU_APP_ID=${SYNTHETIC_AMBIENT}\n"
        b"FEISHU_APP_SECRET=synthetic-y\n",
        b"FEISHU_APP_ID=synthetic-x\\\nFEISHU_APP_SECRET=synthetic-y\n",
        b"FEISHU_APP_ID=synthetic-x\nFEISHU_APP_SECRET=synthetic-y\n"
        b"FEISHU_UNKNOWN_MANAGED=value\n",
    ],
)
def test_profile_parser_fails_closed_on_encoding_grammar_duplicate_interpolation_and_unknown_key(
    tmp_path: Path, content: bytes
) -> None:
    paths, acl = _workspace(tmp_path, content=content)
    with pytest.raises(FeishuOnboardingLocalError):
        _updater(paths, acl).snapshot_sha256()


def test_lock_is_exclusive_and_failed_replace_cleans_sensitive_temporary_files(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    updater = _updater(paths, acl)
    updater.snapshot_sha256()
    paths.profile_lock.write_bytes(b"")
    with pytest.raises(FeishuOnboardingLocalError, match="LOCKED"):
        updater.update(
            {"FEISHU_TENANT_KEY": "tenant"},
            expected_sha256=updater.snapshot_sha256(),
        )
    paths.profile_lock.unlink()

    def failed_replace(source: Path, destination: Path) -> None:
        del source, destination
        raise OSError("synthetic replace failure")

    failing = _updater(paths, acl, replace=failed_replace)
    with pytest.raises(FeishuOnboardingLocalError, match="WRITE_FAILED"):
        failing.update(
            {"FEISHU_TENANT_KEY": "tenant"},
            expected_sha256=failing.snapshot_sha256(),
        )
    assert not paths.profile_temporary.exists()
    assert not paths.profile_recovery.exists()
    assert not paths.profile_lock.exists()


def test_recovery_deterministically_discards_unapplied_temp_or_completes_applied_replace(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    updater = _updater(paths, acl)
    updater.snapshot_sha256()
    original = paths.profile.read_bytes()
    replacement = original.replace(b"FEISHU_TENANT_KEY=\r\n", b"FEISHU_TENANT_KEY=tenant\r\n")
    old_hash = hashlib.sha256(original).hexdigest()
    new_hash = hashlib.sha256(replacement).hexdigest()
    journal = {
        "schema_version": "task011a.profile-recovery.v1",
        "old_sha256": old_hash,
        "new_sha256": new_hash,
    }
    paths.profile_temporary.write_bytes(replacement)
    paths.profile_recovery.write_text(json.dumps(journal), encoding="ascii")
    paths.profile_lock.write_bytes(b"")
    recovering = _updater(paths, acl)
    assert recovering.recover() is FeishuProfileRecoveryStatus.DISCARDED
    assert paths.profile.read_bytes() == original

    paths.profile.write_bytes(replacement)
    paths.profile_recovery.write_text(json.dumps(journal), encoding="ascii")
    paths.profile_lock.write_bytes(b"partial-crash")
    assert recovering.recover() is FeishuProfileRecoveryStatus.COMPLETED
    assert not paths.profile_temporary.exists()
    assert not paths.profile_recovery.exists()


def test_recovery_discards_orphan_temp_without_reading_it_or_profile_then_allows_update(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths, acl = _workspace(tmp_path)
    updater = _updater(paths, acl)
    original = paths.profile.read_bytes()
    paths.private_directory.mkdir()
    paths.profile_temporary.write_bytes(b"synthetic-partial-temp-must-not-be-read")
    paths.profile_lock.write_bytes(b"partial-crash")

    with monkeypatch.context() as scoped:
        def reject_read(self: Path) -> bytes:
            del self
            raise AssertionError("orphan-temp recovery must not read local content")

        scoped.setattr(Path, "read_bytes", reject_read)
        assert updater.recover() is FeishuProfileRecoveryStatus.DISCARDED

    assert paths.profile.read_bytes() == original
    assert not paths.profile_temporary.exists()
    assert not paths.profile_recovery.exists()
    assert not paths.profile_lock.exists()

    expected = updater.snapshot_sha256()
    updated = updater.update(
        {"FEISHU_TENANT_KEY": "tenant_synthetic_retry"},
        expected_sha256=expected,
    )
    assert updated == updater.snapshot_sha256()
    assert b"FEISHU_TENANT_KEY=tenant_synthetic_retry\r\n" in paths.profile.read_bytes()


def test_profile_recovery_checks_private_acl_before_reading_any_profile_content(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths, acl = _workspace(tmp_path)
    acl.snapshots_by_name[paths.profile.name] = AclSnapshot(
        owner_is_current_user=True,
        entries=(AclEntry(AclPrincipal.EVERYONE, True, True, True),),
    )

    def reject_read(self: Path) -> bytes:
        del self
        raise AssertionError("unsafe profile must not be read")

    monkeypatch.setattr(Path, "read_bytes", reject_read)
    with pytest.raises(FeishuOnboardingLocalError, match="ACL_UNSAFE"):
        _updater(paths, acl).recover()


def test_recovery_never_removes_active_onboarding_or_profile_writer_lock(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    paths.private_directory.mkdir()
    paths.challenge.write_bytes(b"synthetic-incomplete")
    onboarding_lease = acl.secure_acquire_lock(paths.onboarding_lock, b"")
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    with pytest.raises(FeishuOnboardingLocalError, match="ONBOARDING_LOCKED"):
        store.recover()
    assert paths.onboarding_lock.exists()
    assert paths.challenge.exists()

    paths.profile_temporary.write_bytes(b"synthetic-profile-temp")
    profile_lease = acl.secure_acquire_lock(paths.profile_lock, b"partial-active")
    updater = _updater(paths, acl)
    with pytest.raises(FeishuOnboardingLocalError, match="PROFILE_LOCKED"):
        updater.recover()
    assert paths.profile_lock.exists()
    assert paths.profile_temporary.exists()
    onboarding_lease.release()
    profile_lease.release()


@pytest.mark.parametrize("payload", [b"", b"partial-create-crash"])
def test_onboarding_recovery_reclaims_empty_or_partial_crashed_lock(
    tmp_path: Path,
    payload: bytes,
) -> None:
    paths, acl = _workspace(tmp_path)
    paths.private_directory.mkdir()
    paths.challenge.write_bytes(b"synthetic-incomplete")
    paths.onboarding_lock.write_bytes(payload)
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    assert store.recover().value == "FEISHU_ONBOARDING_RECOVERED"
    assert not paths.onboarding_lock.exists()
    assert not paths.challenge.exists()


def test_recovery_loses_reclaim_to_new_writer_without_deleting_its_lock(
    tmp_path: Path,
) -> None:
    paths, _ = _workspace(tmp_path)

    class _RacingAcl(_FakeAcl):
        competing_lease: LockLease | None = None

        def reclaim_stale_lock(self, path: Path) -> bool:
            path.unlink(missing_ok=True)
            self.competing_lease = self.secure_acquire_lock(path, b"active-writer")
            return True

    acl = _RacingAcl()
    paths.private_directory.mkdir()
    paths.challenge.write_bytes(b"synthetic-incomplete")
    paths.onboarding_lock.write_bytes(b"stale")
    store = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
    )
    with pytest.raises(FeishuOnboardingLocalError, match="ONBOARDING_LOCKED"):
        store.recover()
    assert paths.onboarding_lock.read_bytes() == b"active-writer"
    assert paths.challenge.exists()
    assert acl.competing_lease is not None
    acl.competing_lease.release()


def test_recover_discards_only_expired_or_terminal_generation_and_allows_prepare(
    tmp_path: Path,
) -> None:
    paths, acl = _workspace(tmp_path)
    transition = prepare_onboarding_session(
        session_id="1" * 32,
        expected_app_id="cli_synthetic_app",
        expected_bot_open_id="ou_synthetic_bot",
        direct_nonce="a" * 32,
        group_nonce="b" * 32,
        issued_at=NOW,
        ttl_seconds=300,
    )
    valid = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
        now_factory=lambda: NOW + timedelta(seconds=299),
    )
    evidence = onboarding_evidence(
        transition,
        mode=FeishuOnboardingMode.DISCOVERY_PREPARE,
    )
    valid.write_prepared(transition.session, evidence)
    assert valid.recover().value == "FEISHU_ONBOARDING_NO_RECOVERY"

    expired = OnboardingPrivateStore(
        paths=paths,
        acl=acl,
        ignore_checker=_AlwaysIgnored(),
        now_factory=lambda: NOW + timedelta(seconds=301),
    )
    assert expired.recover().value == "FEISHU_ONBOARDING_RECOVERED"
    expired.write_prepared(transition.session, evidence)
    assert expired.read_prepared()[0].state is FeishuOnboardingState.PREPARED


def test_symlink_and_hardlink_profiles_are_rejected_when_supported(tmp_path: Path) -> None:
    target = tmp_path / "target.env"
    target.write_bytes(_profile())
    paths = OnboardingLocalPaths.for_test(tmp_path)
    try:
        paths.profile.symlink_to(target)
    except OSError:
        pass
    else:
        acl = _FakeAcl()
        with pytest.raises(FeishuOnboardingLocalError, match="FILE_UNSAFE"):
            _updater(paths, acl).snapshot_sha256()
        paths.profile.unlink()

    try:
        os.link(target, paths.profile)
    except OSError:
        pytest.skip("hardlink creation is unavailable")
    if paths.profile.stat().st_nlink == 1:
        pytest.skip("hardlink count is unavailable")
    acl = _FakeAcl()
    with pytest.raises(FeishuOnboardingLocalError, match="FILE_UNSAFE"):
        _updater(paths, acl).snapshot_sha256()
