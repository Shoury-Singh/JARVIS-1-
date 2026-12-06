"""Rotating, hash-chained JSON Lines audit events with minimal argument disclosure."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64
_HASH_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_FILE_PATH_ARGUMENTS: dict[str, tuple[str, ...]] = {
    "list_files": ("path",),
    "search_files": ("path",),
    "read_file": ("path",),
    "create_file": ("path",),
    "move_file": ("source", "destination"),
    "delete_file": ("path",),
    "list_personal_files": ("path",),
    "read_personal_file": ("path",),
    "create_personal_file": ("path",),
    "copy_personal_file": ("source", "destination"),
    "move_personal_file": ("source", "destination"),
    "delete_personal_file": ("path",),
    "pdf_info": ("path",),
    "pdf_extract_text": ("path",),
    "pdf_rotate": ("path",),
    "pdf_merge": ("paths",),
    "pdf_add_text": ("path",),
    "pdf_remove_text": ("path",),
    "pdf_replace_text": ("path",),
    "word_info": ("path",),
    "word_extract_text": ("path",),
    "word_create": ("path",),
    "word_add_text": ("path",),
    "word_replace_text": ("path",),
    "word_remove_text": ("path",),
    "update_project_file": ("path",),
}


class AuditIntegrityError(OSError):
    """The audit chain is malformed, inconsistent, or cannot be trusted."""


@dataclass(frozen=True)
class AuditVerification:
    record_count: int
    chained_record_count: int
    legacy_record_count: int
    history_truncated: bool
    head_hash: str


class AuditLogger:
    """Write privacy-conscious audit events with bounded rotation and a hash chain."""

    MAX_FILE_BYTES = 1_048_576
    BACKUP_COUNT = 3
    MAX_BACKUP_COUNT = 10

    def __init__(
        self,
        file_path: Path,
        *,
        debug_arguments: bool | None = None,
        max_bytes: int = MAX_FILE_BYTES,
        backup_count: int = BACKUP_COUNT,
    ) -> None:
        if max_bytes < 256:
            raise ValueError("Audit log size limit must be at least 256 bytes.")
        if not 1 <= backup_count <= self.MAX_BACKUP_COUNT:
            raise ValueError(
                f"Audit log backup count must be between 1 and {self.MAX_BACKUP_COUNT}."
            )
        self._file_path = file_path
        self._head_path = file_path.with_name(file_path.name + ".head")
        self._debug_arguments = (
            os.environ.get("JARVIS_AUDIT_DEBUG", "").strip() == "1"
            if debug_arguments is None
            else debug_arguments
        )
        self._max_bytes = max_bytes
        self._backup_count = backup_count
        self._lock = threading.RLock()
        self._integrity_error: AuditIntegrityError | None = None
        try:
            state = self._scan()
        except AuditIntegrityError as exc:
            self._integrity_error = exc
            self._chain_head = GENESIS_HASH
            self._history_truncated = False
        else:
            self._chain_head = state.head_hash
            self._history_truncated = state.history_truncated

    def record(
        self,
        *,
        event: str,
        tool_name: str,
        risk_level: str,
        outcome: str,
        detail: str | None = None,
        arguments: Mapping[str, object] | None = None,
    ) -> None:
        with self._lock:
            if self._integrity_error is not None:
                raise AuditIntegrityError(
                    "The audit log failed integrity verification; no action was recorded."
                ) from self._integrity_error

            payload: dict[str, Any] = {
                "timestamp": datetime.now(UTC).isoformat(),
                "event": event,
                "tool": tool_name,
                "risk_level": risk_level,
                "outcome": outcome,
                "previous_hash": self._chain_head,
            }
            if detail is not None:
                payload["detail"] = detail
            logged_arguments = self._arguments_for_log(tool_name, arguments)
            if logged_arguments is not None:
                payload.update(logged_arguments)

            record_hash = self._hash_payload(payload)
            entry = {**payload, "record_hash": record_hash}
            line = self._canonical_json(entry) + b"\n"
            if len(line) > self._max_bytes:
                raise OSError(
                    "Audit event exceeds the configured file-size limit; no action was recorded."
                )

            try:
                self._file_path.parent.mkdir(parents=True, exist_ok=True)
                if self._file_path.exists() and (
                    self._file_path.stat().st_size + len(line) > self._max_bytes
                ):
                    if self._rotate():
                        self._history_truncated = True
                        self._write_head()
                with self._file_path.open("ab") as stream:
                    stream.write(line)
                    stream.flush()
                    os.fsync(stream.fileno())
                self._chain_head = record_hash
                self._write_head()
            except OSError as exc:
                self._integrity_error = AuditIntegrityError(
                    "The audit log could not be safely updated."
                )
                raise self._integrity_error from exc

    def verify(self) -> AuditVerification:
        """Verify retained records and their links against the persisted chain head."""
        with self._lock:
            return self._scan()

    def _arguments_for_log(
        self,
        tool_name: str,
        arguments: Mapping[str, object] | None,
    ) -> dict[str, object] | None:
        if not arguments:
            return None
        if self._debug_arguments:
            return {"arguments": dict(arguments)}

        path_keys = _FILE_PATH_ARGUMENTS.get(tool_name, ())
        if not path_keys:
            return None
        file_paths: dict[str, object] = {}
        for key in path_keys:
            value = arguments.get(key)
            if not isinstance(value, str) or not value:
                continue
            if key == "paths":
                file_paths[key] = [item.strip() for item in value.split("|") if item.strip()]
            else:
                file_paths[key] = value
        return {"file_paths": file_paths} if file_paths else None

    def _rotate(self) -> bool:
        oldest = self._rotation_path(self._backup_count)
        dropped_history = oldest.exists()
        if dropped_history:
            oldest.unlink()
        for index in range(self._backup_count, 1, -1):
            source = self._rotation_path(index - 1)
            if source.exists():
                os.replace(source, self._rotation_path(index))
        if self._file_path.exists():
            os.replace(self._file_path, self._rotation_path(1))
        return dropped_history

    def _rotation_path(self, index: int) -> Path:
        return self._file_path.with_name(f"{self._file_path.name}.{index}")

    def _write_head(self) -> None:
        temporary = self._head_path.with_name(self._head_path.name + ".tmp")
        content = {
            "head_hash": self._chain_head,
            "history_truncated": self._history_truncated,
        }
        try:
            with temporary.open("wb") as stream:
                stream.write(self._canonical_json(content) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._head_path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _scan(self) -> AuditVerification:
        expected_hash: str | None = None
        record_count = 0
        chained_count = 0
        legacy_count = 0
        history_truncated = False

        try:
            for path in self._ordered_log_files():
                with path.open("rb") as stream:
                    for line_number, raw_line in enumerate(stream, start=1):
                        if not raw_line.endswith(b"\n"):
                            raise AuditIntegrityError(
                                f"Audit record is incomplete in {path.name} at line {line_number}."
                            )
                        try:
                            entry = json.loads(raw_line.decode("utf-8"))
                        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                            raise AuditIntegrityError(
                                f"Audit record is invalid in {path.name} at line {line_number}."
                            ) from exc
                        if not isinstance(entry, dict):
                            raise AuditIntegrityError(
                                f"Audit record is not an object in {path.name} "
                                f"at line {line_number}."
                            )
                        record_count += 1
                        record_hash = entry.get("record_hash")
                        if record_hash is None:
                            if expected_hash is not None:
                                raise AuditIntegrityError(
                                    f"Unchained record follows chained records in {path.name}."
                                )
                            legacy_count += 1
                            continue
                        if (
                            not isinstance(record_hash, str)
                            or not _HASH_PATTERN.fullmatch(record_hash)
                        ):
                            raise AuditIntegrityError(
                                f"Audit hash is invalid in {path.name} at line {line_number}."
                            )
                        previous_hash = entry.get("previous_hash")
                        if (
                            not isinstance(previous_hash, str)
                            or not _HASH_PATTERN.fullmatch(previous_hash)
                        ):
                            raise AuditIntegrityError(
                                f"Previous audit hash is invalid in {path.name} "
                                f"at line {line_number}."
                            )
                        if expected_hash is not None and previous_hash != expected_hash:
                            raise AuditIntegrityError(
                                f"Audit hash chain is broken in {path.name} "
                                f"at line {line_number}."
                            )
                        if expected_hash is None and previous_hash != GENESIS_HASH:
                            history_truncated = True
                        if legacy_count:
                            history_truncated = True

                        payload = dict(entry)
                        payload.pop("record_hash")
                        computed_hash = self._hash_payload(payload)
                        if computed_hash != record_hash:
                            raise AuditIntegrityError(
                                f"Audit record hash does not match in {path.name} "
                                f"at line {line_number}."
                            )
                        expected_hash = record_hash
                        chained_count += 1
        except OSError as exc:
            if isinstance(exc, AuditIntegrityError):
                raise
            raise AuditIntegrityError(f"Could not read the audit log: {exc}") from exc

        head_record = self._read_head()
        if legacy_count:
            history_truncated = True
        if expected_hash is None:
            if head_record is not None:
                raise AuditIntegrityError("Audit head exists without any chained records.")
            head_hash = GENESIS_HASH
        else:
            if head_record is None:
                raise AuditIntegrityError("Audit head checkpoint is missing.")
            if head_record["head_hash"] != expected_hash:
                raise AuditIntegrityError(
                    "Audit head checkpoint does not match the retained log."
                )
            if head_record["history_truncated"]:
                history_truncated = True
            head_hash = expected_hash
        return AuditVerification(
            record_count=record_count,
            chained_record_count=chained_count,
            legacy_record_count=legacy_count,
            history_truncated=history_truncated,
            head_hash=head_hash,
        )

    def _ordered_log_files(self) -> list[Path]:
        rotated = [
            self._rotation_path(index)
            for index in range(self._backup_count, 0, -1)
            if self._rotation_path(index).is_file()
        ]
        if self._file_path.is_file():
            rotated.append(self._file_path)
        return rotated

    def _read_head(self) -> dict[str, Any] | None:
        if not self._head_path.exists():
            return None
        try:
            entry = json.loads(self._head_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AuditIntegrityError("Audit head checkpoint is unreadable.") from exc
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("head_hash"), str)
            or not _HASH_PATTERN.fullmatch(entry["head_hash"])
            or type(entry.get("history_truncated")) is not bool
        ):
            raise AuditIntegrityError("Audit head checkpoint is malformed.")
        return entry

    @staticmethod
    def _canonical_json(payload: Mapping[str, Any]) -> bytes:
        try:
            return json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError) as exc:
            raise OSError("Audit data could not be encoded as JSON.") from exc

    @classmethod
    def _hash_payload(cls, payload: Mapping[str, Any]) -> str:
        return hashlib.sha256(cls._canonical_json(payload)).hexdigest()
