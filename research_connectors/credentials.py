"""Optional, injectable credentials for connectors that support auth.

Credentials are always passed in by the caller, never read from hardcoded
values or committed config. :meth:`SourceCredentials.from_env` is a
convenience constructor for the common case of reading them from environment
variables by convention.
"""

import os
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class SourceCredentials:
    """Optional auth material for a connector.

    ``token`` is a source-specific bearer/API token (e.g. an Earthdata Login
    or PhysioNet token). ``app_token`` is a Socrata app token, which raises
    the unauthenticated rate limit substantially for Socrata-backed portals.
    """

    token: Optional[str] = None
    app_token: Optional[str] = None

    @classmethod
    def from_env(cls, source_name: str) -> "SourceCredentials":
        """Build credentials from environment variables by convention.

        Reads ``{SOURCE_NAME}_TOKEN`` into ``token`` and ``SOCRATA_APP_TOKEN``
        into ``app_token``, defaulting each to ``None`` when unset.
        """
        return cls(
            token=os.environ.get(f"{source_name.upper()}_TOKEN"),
            app_token=os.environ.get("SOCRATA_APP_TOKEN"),
        )
