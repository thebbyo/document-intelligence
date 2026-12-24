class PermanentError(Exception):
    """The input itself is bad, so retrying cannot help. The message is shown to the user."""


class UnsupportedFile(PermanentError):
    """Refused at upload."""
