"""Transactional, hash-verified managed-file manifest and removal."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

BEGIN, END = '<!-- AIWH:BEGIN -->', '<!-- AIWH:END -->'
APPENDED = '<!-- AIWH:APPENDED -->'
IGNORE_NOTE = '# Forge Workbench private local context'
APPENDED_IGNORE_NOTE = IGNORE_NOTE + ' (appended)'

# Root instruction files whose ownership is scoped to the managed marker block.
INSTRUCTION_FILES = ('AGENTS.md', 'CLAUDE.md')
# The ignore file is managed by rule presence only, never by whole-file hash.
IGNORE_FILE = '.gitignore'
# Private outputs that `attach` and `init` both regenerate; overwriting or removing
# them never loses user work, so they are owned without whole-file hash checks.
REGENERATED_FILES = frozenset({'.ai-workbench/RESOURCES.md', '.ai-workbench/attachment.json'})
LOCK_FILE = '.ai-workbench/managed-files.lock'
DIRECTORIES_FILE = '.ai-workbench/managed-dirs.json'
RECOVER_HINT = ('run `forge-workbench managed recover PROJECT --abandon` to keep the current files '
                'and set the interrupted transaction aside')

_REPARSE_POINT = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
_NAME_SURROGATE = 0x20000000
_UNSET = object()


def line_ending(content):
    return '\r\n' if '\r\n' in content else '\n'


def managed_ignore_text(original):
    eol = line_ending(original)
    return original + eol.join(('', '', APPENDED_IGNORE_NOTE, '.ai-workbench/', ''))


def _long_path(path):
    """Expand Windows 8.3 short names (``RUNNER~1``) without following links.

    ``GetLongPathNameW`` only rewrites name components, so junctions and symlinks keep
    being detected by the reparse-point checks. Non-existing tails are kept verbatim.
    """
    path = Path(path)
    if os.name != 'nt' or '~' not in str(path):
        return path
    import ctypes
    existing, tail = path, []
    while not existing.exists() and existing.parent != existing:
        tail.insert(0, existing.name)
        existing = existing.parent
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetLongPathNameW(str(existing), buffer, len(buffer))
    if not 0 < length < len(buffer):
        return path
    return Path(buffer.value, *tail)


def has_ignore_rule(text):
    """True when an ignore file already contains an equivalent ``.ai-workbench/`` rule."""
    for index, line in enumerate(text.splitlines()):
        value = line.lstrip('﻿') if index == 0 else line
        value = value.rstrip()
        if value.startswith('**/'):
            value = value[3:]
        elif value.startswith('/'):
            value = value[1:]
        if value in ('.ai-workbench', '.ai-workbench/', '.ai-workbench/*', '.ai-workbench/**'):
            return True
    return False


def content_digest(data):
    """SHA-256 of text with LF line endings (stable across core.autocrlf); raw bytes otherwise."""
    if b'\0' not in data:
        try:
            data.decode('utf-8')
        except UnicodeDecodeError:
            pass
        else:
            data = data.replace(b'\r\n', b'\n')
    return hashlib.sha256(data).hexdigest()


def _digest_matches(data, stored):
    # Older manifests stored byte-exact hashes; accept both forms.
    return stored == content_digest(data) or stored == hashlib.sha256(data).hexdigest()


def _block_span(text):
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        return None
    start, end = text.index(BEGIN), text.index(END) + len(END)
    if end < start:
        return None
    return start, end


def block_digest(data):
    """Hash of the LF-normalized managed block, or None when there is no single block."""
    try:
        text = data.decode('utf-8') if isinstance(data, bytes) else data
    except UnicodeDecodeError:
        return None
    span = _block_span(text)
    if span is None:
        return None
    block = text[span[0]:span[1]].replace('\r\n', '\n')
    return hashlib.sha256(b'aiwh-block\0' + block.encode('utf-8')).hexdigest()


def _ownership_digest(name, data):
    if name in INSTRUCTION_FILES:
        digest = block_digest(data)
        if digest is not None:
            return digest
    return content_digest(data)


def _owned(name, data, stored):
    if _digest_matches(data, stored):
        return True
    return name in INSTRUCTION_FILES and block_digest(data) == stored


def _is_link_like(path):
    """Symlinks, junctions and other name-surrogate reparse points (not cloud placeholders)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    if getattr(info, 'st_file_attributes', 0) & _REPARSE_POINT:
        tag = getattr(info, 'st_reparse_tag', 0)
        return not tag or bool(tag & _NAME_SURROGATE)
    is_junction = getattr(Path(path), 'is_junction', None)
    return bool(is_junction and is_junction())


def _unsafe_path(project, relative):
    """Return a reason when a project-relative path crosses a link or resolves outside."""
    current = project
    for part in PurePosixPath(relative).parts:
        current = current / part
        if _is_link_like(current):
            return 'Symlinked or junctioned path is not managed'
    resolved = current.resolve(strict=False)
    if resolved != project and project not in resolved.parents:
        return 'Path resolves outside the project'
    return None


def _write_atomic(path, data):
    temporary = path.with_name(f'{path.name}.aiwh-{uuid.uuid4().hex}.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _pid_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: the process exists
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


_ACTIVE_LOCKS = set()


class ProjectLock:
    """Exclusive per-project lock file (O_CREAT|O_EXCL) with dead-process detection."""

    STALE_UNREADABLE_SECONDS = 60

    def __init__(self, project):
        self.project = Path(project)
        self.path = self.project / Path(*PurePosixPath(LOCK_FILE).parts)
        self.token = None
        self.created_directory = False

    def _busy(self):
        return ValueError(f'Another forge-workbench operation is running in {self.project} '
                          f'(lock {self.path}); wait for it to finish, or delete the lock file '
                          'if no forge-workbench process is running')

    def _stale(self):
        try:
            info = json.loads(self.path.read_text(encoding='utf-8'))
            pid, token = info['pid'], info['token']
        except FileNotFoundError:
            return True
        except (OSError, ValueError, KeyError, TypeError):
            try:
                age = time.time() - self.path.stat().st_mtime
            except OSError:
                return True
            return age > self.STALE_UNREADABLE_SECONDS
        if pid == os.getpid():
            return token not in _ACTIVE_LOCKS
        return not _pid_alive(pid)

    def check(self):
        """Fail when another live operation holds the lock (no writes)."""
        if _is_link_like(self.path.parent) or _is_link_like(self.path):
            raise ValueError(f'Refusing symlinked managed-file lock path: {self.path}')
        if self.path.exists() and not self._stale():
            raise self._busy()

    def acquire(self):
        if self.token is not None:
            return
        directory = self.path.parent
        if _is_link_like(directory) or _is_link_like(self.path):
            raise ValueError(f'Refusing symlinked managed-file lock path: {self.path}')
        if not directory.exists():
            directory.mkdir()
            self.created_directory = True
        token = uuid.uuid4().hex
        payload = json.dumps({'pid': os.getpid(), 'token': token, 'created': time.time()}).encode('utf-8')
        for _ in range(3):
            try:
                descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0))
            except FileExistsError:
                if not self._stale():
                    raise self._busy() from None
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
                continue
            try:
                os.write(descriptor, payload)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            self.token = token
            _ACTIVE_LOCKS.add(token)
            return
        raise self._busy()

    def release(self):
        if self.token is None:
            return
        token, self.token = self.token, None
        _ACTIVE_LOCKS.discard(token)
        # Retry Windows sharing violations (another process reading the lock): swallowing
        # one would leak the lock and block every later operation until it goes stale.
        for _ in range(100):
            try:
                info = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(info, dict) and info.get('token') == token:
                    self.path.unlink()
                break
            except PermissionError:
                time.sleep(0.01)
            except (OSError, ValueError):
                break
        if self.created_directory:
            self.created_directory = False
            try:
                self.path.parent.rmdir()  # only when still empty
            except OSError:
                pass

    def __del__(self):
        try:
            self.release()
        except Exception:  # noqa: BLE001 - never raise from a finalizer
            pass


@dataclass
class Operation:
    action: str
    path: str
    detail: str = ''


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON field: {key}')
        result[key] = value
    return result


class ManagedFileTransaction:
    DIRECTORY = '.ai-workbench/managed-files.transaction'

    def __init__(self, project, dry_run, *, recover=True):
        self.project = Path(project).resolve()
        self.dry_run = dry_run
        self.root_relative = PurePosixPath(self.DIRECTORY)
        self.root = self.project / Path(*self.root_relative.parts)
        self.journal_path = self.root / 'journal.json'
        self.data = None
        self.created_dirs = []
        self.lock = ProjectLock(self.project)
        if dry_run:
            self.lock.check()
        elif (self.project / '.ai-workbench').is_dir() or _is_link_like(self.project / '.ai-workbench'):
            # Without .ai-workbench there is nothing to recover; the lock is taken on first write.
            self.lock.acquire()
        if recover:
            try:
                self._recover()
            except BaseException:
                self.release()
                raise

    def release(self):
        self.lock.release()

    def _relative(self, path):
        target = Path(path)
        if not target.is_absolute():
            target = self.project / target
        try:
            relative = _long_path(target.absolute()).relative_to(self.project).as_posix()
        except ValueError as error:
            raise ValueError(f'Transaction path is outside project: {path}') from error
        pure = PurePosixPath(relative)
        if (not relative or pure.is_absolute() or '\\' in relative
                or any(part in ('', '.', '..') for part in pure.parts)
                or pure == self.root_relative or self.root_relative in pure.parents):
            raise ValueError(f'Invalid transaction path: {path}')
        return pure

    def _path(self, relative):
        pure = PurePosixPath(relative)
        if (pure.is_absolute() or '\\' in relative
                or any(part in ('', '.', '..') for part in pure.parts)):
            raise ValueError(f'Invalid transaction path: {relative}')
        return self.project / Path(*pure.parts)

    def _has_symlink_component(self, relative):
        return _unsafe_path(self.project, relative) is not None

    def _write_journal(self):
        temporary = self.root / 'journal.tmp'
        if _is_link_like(temporary) or (temporary.exists() and not temporary.is_file()):
            raise ValueError(f'Invalid transaction journal temporary path: {temporary}')
        encoded = json.dumps(self.data, indent=2, ensure_ascii=False).encode('utf-8')
        with temporary.open('wb') as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.journal_path)

    def _read_journal(self):
        try:
            data = json.loads(self.journal_path.read_text(encoding='utf-8'),
                              object_pairs_hook=_unique_json_object)
            if (not isinstance(data, dict)
                    or set(data) != {'schema_version', 'transaction_id', 'committed', 'entries'}
                    or type(data.get('schema_version')) is not int
                    or data['schema_version'] != 1
                    or not isinstance(data.get('transaction_id'), str)
                    or not re.fullmatch(r'[0-9a-f]{32}', data['transaction_id'])
                    or type(data.get('committed')) is not bool
                    or not isinstance(data.get('entries'), list)):
                raise ValueError('unsupported transaction journal schema')
            return data
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError(f'Invalid managed-file transaction {self.journal_path}: {error}') from error

    def _entry_paths(self, entry):
        required = {'path', 'operation', 'existed', 'previous_sha256', 'desired_sha256',
                    'backup', 'backup_ready', 'temporary'}
        if (not isinstance(entry, dict) or set(entry) != required
                or entry['operation'] not in ('write', 'remove')
                or type(entry['existed']) is not bool
                or type(entry['backup_ready']) is not bool):
            raise ValueError('invalid transaction entry')
        relative = self._relative(self.project / entry['path'])
        if relative.as_posix() != entry['path']:
            raise ValueError(f'non-canonical transaction path: {entry["path"]}')
        target = self._path(entry['path'])
        temporary_relative = self._relative(self.project / entry['temporary'])
        if (temporary_relative.as_posix() != entry['temporary']
                or temporary_relative.parent != relative.parent
                or not temporary_relative.name.startswith(relative.name + '.aiwh-')):
            raise ValueError(f'invalid transaction temporary path: {entry["temporary"]}')
        temporary = self._path(entry['temporary'])
        backup = None
        if entry['existed']:
            if (not isinstance(entry['backup'], str)
                    or not re.fullmatch(r'backup-[0-9]{6}\.bin', entry['backup'])):
                raise ValueError('invalid transaction backup name')
            if (not isinstance(entry['previous_sha256'], str)
                    or not re.fullmatch(r'[0-9a-f]{64}', entry['previous_sha256'])):
                raise ValueError('invalid previous content hash in transaction')
            backup = self.root / entry['backup']
        elif entry['backup'] is not None or entry['previous_sha256'] is not None:
            raise ValueError('unexpected backup for a newly created file')
        if entry['operation'] == 'write':
            if (not isinstance(entry['desired_sha256'], str)
                    or not re.fullmatch(r'[0-9a-f]{64}', entry['desired_sha256'])):
                raise ValueError('invalid desired content hash in transaction')
        elif entry['desired_sha256'] is not None:
            raise ValueError('unexpected desired hash for a removed file')
        return target, temporary, backup

    def _remove_artifact(self, path):
        if path is None or not (path.exists() or _is_link_like(path)):
            return
        if _is_link_like(path) or not path.is_file():
            raise ValueError(f'Refusing to remove unexpected transaction artifact: {path}')
        path.unlink()

    def _restore_entry(self, entry):
        target, temporary, backup = self._entry_paths(entry)
        if self._has_symlink_component(self._relative(target)):
            raise ValueError(f'Refusing to recover through a symlink, junction or outside path: {target}')

        if entry['backup_ready']:
            exists = target.exists()
            if exists and (_is_link_like(target) or not target.is_file()):
                raise ValueError(f'Refusing to recover non-regular file: {target}')
            current_hash = hashlib.sha256(target.read_bytes()).hexdigest() if exists else None
            old_hash = entry['previous_sha256']
            desired_hash = entry['desired_sha256']
            already_restored = current_hash == old_hash if entry['existed'] else not exists
            if not already_restored:
                expected_after = desired_hash if entry['operation'] == 'write' else None
                if current_hash != expected_after:
                    raise ValueError(f'Cannot safely recover changed file: {target}; {RECOVER_HINT}')
                if entry['existed']:
                    if backup is None or _is_link_like(backup) or not backup.is_file():
                        raise ValueError(f'Managed-file backup is missing: {backup}; {RECOVER_HINT}')
                    original = backup.read_bytes()
                    if hashlib.sha256(original).hexdigest() != old_hash:
                        raise ValueError(f'Managed-file backup hash mismatch: {backup}; {RECOVER_HINT}')
                    if _is_link_like(temporary) or (temporary.exists() and not temporary.is_file()):
                        raise ValueError(f'Refusing unexpected recovery temporary path: {temporary}')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with temporary.open('wb') as stream:
                        stream.write(original)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, target)
                elif exists:
                    target.unlink()

        self._remove_artifact(temporary)
        self._remove_artifact(backup)

    def _cleanup_committed(self, data):
        for entry in data['entries']:
            _, temporary, backup = self._entry_paths(entry)
            self._remove_artifact(temporary)
            self._remove_artifact(backup)
        journal_temporary = self.root / 'journal.tmp'
        self._remove_artifact(journal_temporary)
        if any(path.name not in {'journal.json'} for path in self.root.iterdir()):
            raise ValueError(f'Unexpected files in transaction directory: {self.root}')
        self.journal_path.unlink(missing_ok=True)
        self.root.rmdir()
        self.data = None

    def _recover(self):
        if self._has_symlink_component(self.root_relative):
            raise ValueError(f'Refusing symlinked transaction directory: {self.root}')
        if not self.root.exists():
            return
        if not self.root.is_dir():
            raise ValueError(f'Invalid transaction directory: {self.root}')
        if self.dry_run:
            raise ValueError(f'Incomplete managed-file transaction; rerun without --dry-run to recover: {self.root}')
        if self.lock.token is None:
            self.lock.acquire()
        if not self.journal_path.is_file() or _is_link_like(self.journal_path):
            journal_temporary = self.root / 'journal.tmp'
            if journal_temporary.is_file() and not _is_link_like(journal_temporary):
                journal_temporary.unlink()
            if any(self.root.iterdir()):
                raise ValueError(f'Managed-file transaction journal is missing: {self.root}; {RECOVER_HINT}')
            self.root.rmdir()
            return
        data = self._read_journal()
        self.data = data
        if not data['committed']:
            for entry in reversed(data['entries']):
                self._restore_entry(entry)
        self._cleanup_committed(data)

    def _begin(self):
        if self.data is not None:
            return
        if self.lock.token is None:
            self.lock.acquire()
        if self.root.exists() or self.root.is_symlink():
            raise ValueError(f'Transaction directory unexpectedly exists: {self.root}')
        if self._has_symlink_component(self.root_relative):
            raise ValueError(f'Refusing symlinked transaction directory: {self.root}')
        self.root.mkdir(parents=True)
        self.data = {'schema_version': 1, 'transaction_id': uuid.uuid4().hex,
                     'committed': False, 'entries': []}
        self._write_journal()

    def _record(self, target, operation, desired, expected=_UNSET):
        target = Path(target)
        relative = self._relative(target)
        if self._has_symlink_component(relative):
            raise ValueError(f'Refusing managed write through a symlink, junction or outside path: {target}')
        missing = []
        parent = target.parent
        while parent != self.project and not parent.exists():
            missing.append(parent)
            parent = parent.parent
        target.parent.mkdir(parents=True, exist_ok=True)
        self.created_dirs.extend(self._relative(path).as_posix() for path in reversed(missing))
        exists = target.exists()
        if exists and (_is_link_like(target) or not target.is_file()):
            raise ValueError(f'Refusing to transact non-regular file: {target}')
        original = target.read_bytes() if exists else None
        if expected is not _UNSET and original != expected:
            raise ValueError(f'File changed while the operation was running: {target}')
        index = len(self.data['entries'])
        backup_name = f'backup-{index:06d}.bin' if exists else None
        transaction_id = self.data['transaction_id']
        temporary = target.with_name(f'{target.name}.aiwh-{transaction_id}-{index:06d}.tmp')
        temporary_relative = self._relative(temporary).as_posix()
        entry = {'path': relative.as_posix(), 'operation': operation, 'existed': exists,
                 'previous_sha256': hashlib.sha256(original).hexdigest() if exists else None,
                 'desired_sha256': hashlib.sha256(desired).hexdigest() if operation == 'write' else None,
                 'backup': backup_name, 'backup_ready': False, 'temporary': temporary_relative}
        self.data['entries'].append(entry)
        self._write_journal()
        if exists:
            backup = self.root / backup_name
            with backup.open('xb') as stream:
                stream.write(original)
                stream.flush()
                os.fsync(stream.fileno())
        entry['backup_ready'] = True
        self._write_journal()
        return target, temporary, entry

    def write(self, target, content, expected=_UNSET):
        self._begin()
        target = Path(target)
        data = content if isinstance(content, bytes) else content.encode('utf-8')
        target, temporary, _ = self._record(target, 'write', data, expected)
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)

    def remove(self, target, expected=_UNSET):
        self._begin()
        target, _, _ = self._record(target, 'remove', None, expected)
        target.unlink()

    def commit(self):
        if self.data is None:
            return
        self.data['committed'] = True
        self._write_journal()
        self._cleanup_committed(self.data)

    def rollback(self):
        """Restore every recorded entry in reverse order and discard the journal."""
        if self.data is None:
            return
        if not self.data['committed']:
            for entry in reversed(self.data['entries']):
                self._restore_entry(entry)
        self._cleanup_committed(self.data)
        for relative in reversed(self.created_dirs):
            try:
                self._path(relative).rmdir()  # only directories this transaction created, if empty
            except OSError:
                pass
        self.created_dirs = []


def abandon_transaction(project):
    """Set aside an interrupted transaction, keeping the current project files as they are.

    The journal and backups are moved to ``.ai-workbench/managed-files.abandoned-<id>`` for
    manual inspection; leftover temporary files beside targets are deleted.
    """
    project = Path(project).expanduser().resolve()
    if not project.is_dir():
        raise ValueError(f'Project not found: {project}')
    transaction = ManagedFileTransaction(project, False, recover=False)
    try:
        if transaction._has_symlink_component(transaction.root_relative):
            raise ValueError(f'Refusing symlinked transaction directory: {transaction.root}')
        if not transaction.root.exists():
            return {'project': str(project), 'abandoned': False, 'kept': []}
        transaction.lock.acquire()
        if not transaction.root.is_dir():
            raise ValueError(f'Invalid transaction directory: {transaction.root}')
        kept, identifier = [], uuid.uuid4().hex
        if transaction.journal_path.is_file() and not _is_link_like(transaction.journal_path):
            try:
                data = transaction._read_journal()
            except ValueError:
                data = None
            if data is not None:
                identifier = data['transaction_id']
                for entry in data['entries']:
                    try:
                        _, temporary, _ = transaction._entry_paths(entry)
                    except ValueError:
                        continue
                    if not transaction._has_symlink_component(transaction._relative(temporary)):
                        transaction._remove_artifact(temporary)
                    kept.append(entry.get('path'))
        destination = transaction.root.with_name(f'managed-files.abandoned-{identifier}')
        if destination.exists():
            destination = transaction.root.with_name(f'managed-files.abandoned-{uuid.uuid4().hex}')
        os.replace(transaction.root, destination)
        return {'project': str(project), 'abandoned': True, 'kept': sorted(set(kept)),
                'set_aside': str(destination)}
    finally:
        transaction.release()


def recover_transaction(project):
    """Run interrupted-transaction recovery explicitly (same as the next mutating command)."""
    project = Path(project).expanduser().resolve()
    if not project.is_dir():
        raise ValueError(f'Project not found: {project}')
    transaction = ManagedFileTransaction(project, False, recover=False)
    try:
        pending = transaction.root.exists()
        if pending:
            transaction._recover()
        return {'project': str(project), 'recovered': pending}
    finally:
        transaction.release()


class ManagedFilePlan:
    MANIFEST = '.ai-workbench/managed-files.json'
    DIRECTORIES = DIRECTORIES_FILE
    SCHEMA_VERSION = 1

    def __init__(self, project, dry_run):
        self.project = Path(project).resolve()
        self.dry_run = dry_run
        self.transaction = ManagedFileTransaction(self.project, dry_run)
        try:
            self.manifest_path = self.project / self.MANIFEST
            self.manifest_relative = PurePosixPath(self.MANIFEST)
            self.directories_relative = PurePosixPath(self.DIRECTORIES)
            self.directories_path = self.project / self.DIRECTORIES
            self.previous = self._load_manifest()
            self.previous_dirs = self._load_directories()
            self.manifest_present = self.manifest_path.is_file()
            self.next = dict(self.previous)
            self.created_dirs = set(self.previous_dirs)
            self.categories = {name: [] for name in ('added', 'unchanged', 'changed', 'conflicting')}
            self.operations = []
            self.visited = set()
            self._expected = {}
        except BaseException:
            self.transaction.release()
            raise

    def close(self):
        """Release the project lock; safe to call more than once."""
        self.transaction.release()

    def abort(self):
        """Roll back any applied writes of this plan, then release the lock."""
        try:
            self.transaction.rollback()
        finally:
            self.close()

    def _relative(self, path):
        target = Path(path)
        if not target.is_absolute():
            target = self.project / target
        try:
            relative = _long_path(target.absolute()).relative_to(self.project).as_posix()
        except ValueError as error:
            raise ValueError(f'Managed path is outside project: {path}') from error
        pure = PurePosixPath(relative)
        if (not relative or pure.is_absolute() or '\\' in relative
                or any(part in ('', '.', '..') for part in pure.parts)
                or pure in (self.manifest_relative, PurePosixPath(self.DIRECTORIES),
                            PurePosixPath(LOCK_FILE))):
            raise ValueError(f'Invalid managed path: {path}')
        return pure

    def _has_symlink_component(self, relative):
        return _unsafe_path(self.project, relative) is not None

    def _load_manifest(self):
        if self._has_symlink_component(self.manifest_relative):
            raise ValueError(f'Refusing symlinked managed-file manifest: {self.manifest_path}')
        if not self.manifest_path.exists():
            return {}
        try:
            value = json.loads(self.manifest_path.read_text(encoding='utf-8'),
                               object_pairs_hook=_unique_json_object)
            if (not isinstance(value, dict)
                    or type(value.get('schema_version')) is not int
                    or value['schema_version'] != self.SCHEMA_VERSION
                    or set(value) != {'schema_version', 'files'}
                    or not isinstance(value['files'], dict)):
                raise ValueError('unsupported manifest schema')
            files = {}
            for name, digest in value['files'].items():
                relative = self._relative(self.project / name)
                if (relative.as_posix() != name or not isinstance(digest, str)
                        or not re.fullmatch(r'[0-9a-f]{64}', digest)):
                    raise ValueError(f'invalid file entry: {name}')
                files[name] = digest
            return files
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError(f'Invalid managed-file manifest {self.manifest_path}: {error}') from error

    def _load_directories(self):
        if self._has_symlink_component(self.directories_relative):
            raise ValueError(f'Refusing symlinked managed-directory record: {self.directories_path}')
        if not self.directories_path.exists():
            return set()
        try:
            value = json.loads(self.directories_path.read_text(encoding='utf-8'),
                               object_pairs_hook=_unique_json_object)
            if (not isinstance(value, dict) or set(value) != {'schema_version', 'directories'}
                    or type(value['schema_version']) is not int or value['schema_version'] != 1
                    or not isinstance(value['directories'], list)):
                raise ValueError('unsupported schema')
            directories = set()
            for name in value['directories']:
                if not isinstance(name, str):
                    raise ValueError('invalid directory entry')
                relative = self._relative(self.project / name)
                if relative.as_posix() != name:
                    raise ValueError(f'invalid directory entry: {name}')
                directories.add(name)
            return directories
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError(f'Invalid managed-directory record {self.directories_path}: {error}') from error

    def _conflict(self, name, target, detail):
        self.categories['conflicting'].append(name)
        self.operations.append(Operation('skip-conflict', str(target), detail))
        previous_hash = self.previous.get(name)
        if previous_hash:
            self.next[name] = previous_hash

    def conflict(self, path, detail):
        """Record a path the caller could not plan (for example undecodable text) as a conflict."""
        relative = self._relative(path)
        name = relative.as_posix()
        self.visited.add(name)
        self._conflict(name, self.project / Path(*relative.parts), detail)

    def write(self, path, content, *, kind='write', allow_unowned_merge=False):
        relative = self._relative(path)
        name = relative.as_posix()
        self.visited.add(name)
        target = self.project / Path(*relative.parts)
        desired = content if isinstance(content, bytes) else content.encode('utf-8')
        record = _ownership_digest(name, desired)
        previous_hash = self.previous.get(name)

        reason = _unsafe_path(self.project, relative)
        if reason:
            self._conflict(name, target, reason)
            return

        exists = target.exists()
        if exists and not target.is_file():
            self._conflict(name, target, 'Existing path is not a regular file')
            return

        current = target.read_bytes() if exists else None
        if not exists:
            category, action = 'added', 'copy' if kind == 'copy' else 'create'
        elif current == desired or content_digest(current) == content_digest(desired):
            # Identical content (including after core.autocrlf conversion or a fresh clone)
            # is owned without rewriting it.
            self.categories['unchanged'].append(name)
            self.next[name] = record
            return
        elif name == IGNORE_FILE and (allow_unowned_merge or desired.startswith(current)):
            # Only the presence of the ignore rule is managed; user edits never conflict.
            category, action = 'changed', 'update'
        elif name in REGENERATED_FILES:
            category, action = 'changed', 'update'
        elif previous_hash is not None and _owned(name, current, previous_hash):
            category, action = 'changed', 'update'
        elif allow_unowned_merge and previous_hash is None:
            category, action = 'changed', 'update'
        else:
            self._conflict(name, target, 'Existing file has no matching ownership hash')
            return

        self.categories[category].append(name)
        self.next[name] = record
        self.operations.append(Operation(action, str(target)))
        if not self.dry_run:
            self._apply('write', target, desired, current)

    def _apply(self, action, target, content, expected):
        # The expected bytes travel beside the call so the two-argument hooks below stay
        # stable; the transaction re-reads the file and refuses it if it changed.
        self._expected[str(target)] = expected
        try:
            if action == 'remove':
                self._transactional_remove(target)
            else:
                self._transactional_write(target, content)
        finally:
            self._expected.pop(str(target), None)

    def _transactional_write(self, target, content):
        self.transaction.write(target, content, self._expected.get(str(target), _UNSET))

    def _transactional_remove(self, target):
        self.transaction.remove(target, self._expected.get(str(target), _UNSET))

    def finish(self):
        try:
            for name, expected_hash in self.previous.items():
                if name in self.visited:
                    continue
                relative = PurePosixPath(name)
                target = self.project / Path(*relative.parts)
                unsafe = self._has_symlink_component(relative)
                if not unsafe and target.is_file() and (name == IGNORE_FILE or name in REGENERATED_FILES):
                    self.categories['unchanged'].append(name)
                    continue
                if (unsafe or not target.is_file()
                        or not _owned(name, target.read_bytes(), expected_hash)):
                    self.categories['conflicting'].append(name)
                    self.operations.append(Operation('skip-conflict', str(target),
                                                     'Previously managed file changed or is missing'))
                else:
                    self.categories['unchanged'].append(name)
            manifest_action = self._save_manifest()
            self.transaction.commit()
        except BaseException:
            self.abort()
            raise
        self.close()
        return {**{key: sorted(set(paths)) for key, paths in self.categories.items()},
                'manifest': manifest_action}

    def _save_manifest(self):
        payload = {'schema_version': self.SCHEMA_VERSION,
                   'files': dict(sorted(self.next.items()))}
        encoded = json.dumps(payload, indent=2, ensure_ascii=False) + '\n'
        previous_bytes = None
        if self.manifest_path.is_file() and not _is_link_like(self.manifest_path):
            previous_bytes = self.manifest_path.read_bytes()
        if previous_bytes == encoded.encode('utf-8'):
            manifest_action = 'unchanged'
        else:
            manifest_action = 'create' if previous_bytes is None else 'update'
            self.operations.append(Operation(manifest_action, str(self.manifest_path),
                                             'Versioned SHA-256 ownership manifest'))
            if not self.dry_run:
                self._transactional_write(self.manifest_path, encoded)
        if not self.dry_run:
            directories = set(self.created_dirs)
            directories.update(self.transaction.created_dirs)
            directories = {name for name in directories
                           if (self.project / Path(*PurePosixPath(name).parts)).is_dir()}
            if directories != self.previous_dirs or (self.directories_path.exists() and not directories):
                if directories:
                    record = json.dumps({'schema_version': 1, 'directories': sorted(directories)},
                                        indent=2, ensure_ascii=False) + '\n'
                    self.operations.append(Operation('update' if self.directories_path.exists() else 'create',
                                                     str(self.directories_path),
                                                     'Directories created by Forge Workbench'))
                    self.transaction.write(self.directories_path, record)
                else:
                    self.operations.append(Operation('remove', str(self.directories_path),
                                                     'No Workbench-created directories remain'))
                    self.transaction.remove(self.directories_path)
        return manifest_action

    def remove(self):
        if not self.manifest_present:
            self.close()
            return {'removed': [], 'updated': [], 'missing': [], 'conflicting': [],
                    'manifest': 'missing', 'dry_run': self.dry_run, 'operations': []}
        try:
            return self._remove()
        except BaseException:
            self.abort()
            raise
        finally:
            self.close()

    def _remove(self):
        removed, updated, missing, conflicting = [], [], [], []
        planned = []
        for name, expected_hash in sorted(self.previous.items()):
            relative = PurePosixPath(name)
            target = self.project / Path(*relative.parts)
            reason = _unsafe_path(self.project, relative)
            if reason:
                conflicting.append(name)
                self.operations.append(Operation('skip-conflict', str(target), reason))
                continue
            if not target.exists():
                missing.append(name)
                self.next.pop(name, None)
                self.operations.append(Operation('already-missing', str(target)))
                continue
            if not target.is_file():
                conflicting.append(name)
                self.operations.append(Operation('skip-conflict', str(target), 'Existing path is not a regular file'))
                continue
            try:
                content = target.read_bytes()
            except OSError as error:
                conflicting.append(name)
                self.operations.append(Operation('skip-conflict', str(target), f'Cannot verify file: {error}'))
                continue
            if name == IGNORE_FILE:
                self.operations.append(Operation('preserve', str(target), 'Private Workbench files remain on disk'))
                self.next.pop(name, None)
                continue
            if name not in REGENERATED_FILES and not _owned(name, content, expected_hash):
                conflicting.append(name)
                self.operations.append(Operation('skip-conflict', str(target), 'Content hash differs from manifest'))
                continue

            if name in INSTRUCTION_FILES:
                try:
                    cleaned = _remove_managed_instruction_block(content.decode('utf-8'))
                except UnicodeDecodeError:
                    cleaned = None
                if cleaned is None:
                    conflicting.append(name)
                    self.operations.append(Operation('skip-conflict', str(target), 'Managed instruction markers are missing or ambiguous'))
                    continue
                if not cleaned:
                    removed.append(name)
                    planned.append(('remove', target, None, content))
                    self.operations.append(Operation('remove', str(target), 'Only the managed instruction block remained'))
                else:
                    updated.append(name)
                    planned.append(('write', target, cleaned.encode('utf-8'), content))
                    self.operations.append(Operation('update', str(target), 'Removed only the managed instruction block'))
            else:
                removed.append(name)
                planned.append(('remove', target, None, content))
                self.operations.append(Operation('remove', str(target), 'Manifest hash verified'))
            self.next.pop(name, None)

        prunable = []
        if not self.dry_run:
            for action, target, data, current in planned:
                self._apply(action, target, data, current)
            prunable = self._prunable_directories()
            self.created_dirs.difference_update(prunable)
        manifest_action = self._save_manifest()
        self.transaction.commit()
        for name in prunable:
            try:
                (self.project / Path(*PurePosixPath(name).parts)).rmdir()
            except OSError:
                pass
        return {'removed': removed, 'updated': updated, 'missing': missing,
                'conflicting': conflicting, 'manifest': manifest_action,
                'dry_run': self.dry_run, 'operations': [vars(op) for op in self.operations]}

    def _prunable_directories(self):
        """Empty directories that Workbench itself created, deepest first (never .ai-workbench)."""
        candidates = sorted(self.created_dirs, key=lambda name: len(PurePosixPath(name).parts), reverse=True)
        prunable = []
        for name in candidates:
            relative = PurePosixPath(name)
            if name == '.ai-workbench' or _unsafe_path(self.project, relative):
                continue
            directory = self.project / Path(*relative.parts)
            if not directory.is_dir():
                continue
            try:
                children = list(directory.iterdir())
            except OSError:
                continue
            if all(child.is_dir() and not _is_link_like(child)
                   and child.relative_to(self.project).as_posix() in prunable for child in children):
                prunable.append(name)
        return prunable


def _remove_managed_instruction_block(content):
    span = _block_span(content)
    if span is None:
        return None
    start, end = span
    prefix, suffix = content[:start], content[end:]
    eol = '\r\n' if content.startswith(BEGIN + '\r\n', start) else '\n'
    if content.startswith(BEGIN + eol + APPENDED + eol, start):
        # Appended form: original + eol + eol + block + eol. Text the user added before or
        # after the block is kept; only the block and its separators are stripped.
        separator = eol * 2
        if prefix.endswith(separator):
            prefix = prefix[:-len(separator)]
        elif prefix.endswith(eol):
            prefix = prefix[:-len(eol)]
        if suffix.startswith(eol):
            suffix = suffix[len(eol):]
        return prefix + suffix
    if not suffix.strip('\r\n'):
        # Appended block: init wrote original.rstrip() + blank line + block + newline.
        stripped = prefix.rstrip('\r\n')
        return stripped + eol if stripped else ''
    if prefix.endswith(eol * 2):
        prefix = prefix[:-2 * len(eol)]
    elif prefix.endswith(eol):
        prefix = prefix[:-len(eol)]
    if suffix.startswith(eol):
        suffix = suffix[len(eol):]
    return prefix + suffix


def remove_managed(project, *, dry_run=False):
    project = Path(project).expanduser().resolve()
    if not project.is_dir():
        raise ValueError(f'Project not found: {project}')
    return ManagedFilePlan(project, dry_run).remove()
