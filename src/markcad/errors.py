"""Project-specific exception types."""


class MarkcadError(Exception):
    """Base error for expected, user-facing failures."""


class ConfigError(MarkcadError):
    """Local tool configuration is missing or invalid."""


class ExtractionError(MarkcadError):
    """The drawing could not be read into evidence."""


class ValidationError(MarkcadError):
    """A markup or design document is structurally or semantically invalid."""


class CompileError(MarkcadError):
    """The CAD backend failed to build or verify an artifact."""


class ArchiveError(MarkcadError):
    """The archived evidence snapshot does not match its manifest."""


class TrialError(MarkcadError):
    """A trial manifest is malformed or cannot be executed."""