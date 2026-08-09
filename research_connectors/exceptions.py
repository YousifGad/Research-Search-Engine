"""The single exception hierarchy raised by every connector.

Callers catch :class:`ConnectorError` to handle any connector failure without
knowing which source raised it. Source-specific error types never escape a
connector; they are translated into one of the subclasses below.
"""


class ConnectorError(Exception):
    """Base class for every error raised by a connector."""


class APIRequestError(ConnectorError):
    """An HTTP request to a source API failed.

    Stores the ``source_name``, HTTP ``status_code``, and ``endpoint`` of the
    failed request so callers and logs can see exactly what went wrong.
    """

    def __init__(self, source_name: str, status_code: int, endpoint: str) -> None:
        self.source_name = source_name
        self.status_code = status_code
        self.endpoint = endpoint
        super().__init__(
            f"{source_name} API request to {endpoint} failed "
            f"with status {status_code}"
        )


class RateLimitExceededError(ConnectorError):
    """A source's rate limit was exceeded and retries were exhausted."""


class RecordNotFoundError(ConnectorError):
    """A requested record does not exist at the source."""


class NormalizationError(ConnectorError):
    """A source response could not be mapped into a NormalizedDatasetRecord."""


class AuthenticationRequiredError(ConnectorError):
    """An operation requires credentials that were not supplied."""


class AccessRestrictedError(ConnectorError):
    """Credentials are valid but insufficient for one specific record.

    Raised, for example, when a record requires a signed Data Use Agreement.
    Unlike :class:`AuthenticationRequiredError`, this is not fixable by
    supplying a different token.
    """
