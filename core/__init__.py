"""steam-deck-l10n Phase 1A core (Python standard library only)."""

__version__ = "0.1.0.dev0"

from .errors import (
    ArchiveError,
    CoreError,
    InvalidStateError,
    ManifestError,
    PathSecurityError,
    PlanError,
    RecoveryError,
    SteamLibraryError,
    TransactionError,
    UnsupportedPatchError,
)

__all__ = [
    "ArchiveError",
    "CoreError",
    "InvalidStateError",
    "ManifestError",
    "PathSecurityError",
    "PlanError",
    "RecoveryError",
    "SteamLibraryError",
    "TransactionError",
    "UnsupportedPatchError",
]
