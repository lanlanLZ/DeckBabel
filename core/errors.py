"""Exception hierarchy for steam-deck-l10n core."""

from __future__ import annotations


class CoreError(Exception):
    """Base class for expected, user-facing failures."""

    code = "CORE_ERROR"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = details or {}


class ManifestError(CoreError):
    code = "INVALID_MANIFEST"


class UnsupportedPatchError(ManifestError):
    code = "UNSUPPORTED_PATCH"


class ArchiveError(CoreError):
    code = "INVALID_ARCHIVE"


class PathSecurityError(CoreError):
    code = "PATH_SECURITY"


class SteamLibraryError(CoreError):
    code = "STEAM_LIBRARY"


class PlanError(CoreError):
    code = "PLAN_REJECTED"


class TransactionError(CoreError):
    code = "TRANSACTION_FAILED"


class RecoveryError(CoreError):
    code = "RECOVERY_FAILED"


class InvalidStateError(CoreError):
    code = "INVALID_STATE"
