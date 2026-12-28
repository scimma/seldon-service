"""Limits of the REST API and the chat tools, read from the environment.

Each is a ``SELDON_``-prefixed variable, so a cap can be changed on a
deployment without a release. Django's settings load them once, at startup,
as ``settings.API_LIMITS``; a value that makes no sense stops the process
there, naming the variable. An empty variable means the default.

The consumer, the forecasters and the scheduled jobs load the same Django
settings, so nothing here is required of them. The web server alone needs
``SELDON_PUBLIC_BASE_URL``, and ``seldon_project.wsgi`` checks for it.
"""

from typing import Self
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from seldon.config.brokers import BROKER_SETTINGS

ENV_PREFIX = "SELDON_"

#: The brokers a deployment can name, by the names their settings carry.
BROKER_NAMES = tuple(BROKER_SETTINGS)


def _names(value: str) -> tuple[str, ...]:
    """Split a comma-separated list of names.

    Args:
        value: The comma-separated text.

    Returns:
        Each name that is not blank, in the order given.
    """
    return tuple(name.strip() for name in value.split(",") if name.strip())


class ApiSettings(BaseSettings):
    """The API's and the chat tools' limits.

    Attributes:
        api_lookup_max_objects: Most objects in one REST lookup.
        mcp_lookup_max_objects: Most objects in one chat lookup.
        api_class_search_default: REST class search results per model when
            the caller gives no number.
        api_class_search_max: Most REST class search results per model.
        mcp_class_search_default: Chat class search results per model when
            the caller gives no number.
        mcp_class_search_max: Most chat class search results per model.
        api_max_nights: Longest night range over REST.
        mcp_max_nights: Longest night range in chat.
        mcp_result_max_characters: Most characters of JSON in one chat
            answer; a longer one is shortened. Claude cuts off at about
            150,000.
        api_page_max: Largest page of a list; the Comparison page asks for
            100 rows, so it cannot be smaller.
        heavy_request_limit: Class searches, lookups of several objects and
            chat performance reports that may run at once, REST and chat
            together.
        tool_call_retention_days: Days a chat tool call's record is kept.
        tool_call_recording: Whether chat tool calls are recorded.
        described_brokers: The brokers in use, comma-separated, for the
            service description.
        public_base_url: The address the service is reached at, used in
            links, without a trailing slash.
    """

    api_lookup_max_objects: int = Field(100, gt=0)
    mcp_lookup_max_objects: int = Field(20, gt=0)
    api_class_search_default: int = Field(10, gt=0)
    api_class_search_max: int = Field(50, gt=0)
    mcp_class_search_default: int = Field(10, gt=0)
    mcp_class_search_max: int = Field(20, gt=0)
    api_max_nights: int = Field(31, gt=0)
    mcp_max_nights: int = Field(31, gt=0)
    mcp_result_max_characters: int = Field(140_000, ge=20_000)
    api_page_max: int = Field(200, ge=100)
    heavy_request_limit: int = Field(2, gt=0)
    tool_call_retention_days: int = Field(90, ge=31)
    tool_call_recording: bool = True
    described_brokers: str = ""
    public_base_url: str | None = None

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX, case_sensitive=False, env_ignore_empty=True
    )

    @property
    def broker_names(self) -> tuple[str, ...]:
        """The names in ``described_brokers``, in the order given."""
        return _names(self.described_brokers)

    @field_validator("described_brokers")
    @classmethod
    def _check_brokers(cls, value: str) -> str:
        """Refuse a broker the service has no settings for.

        Args:
            value: The comma-separated names.

        Returns:
            The value.

        Raises:
            ValueError: If a name is not a known broker's.
        """
        for name in _names(value):
            if name not in BROKER_NAMES:
                raise ValueError(
                    f"unknown broker {name!r}; known: {', '.join(BROKER_NAMES)}"
                )
        return value

    @field_validator("public_base_url")
    @classmethod
    def _check_base_url(cls, value: str | None) -> str | None:
        """Require an http(s) address with a host.

        Args:
            value: The address, or ``None``.

        Returns:
            The address without a trailing slash, or ``None``.

        Raises:
            ValueError: If it is not an http(s) address.
        """
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("must be an http or https address")
        return value.rstrip("/")

    @model_validator(mode="after")
    def _check_defaults(self) -> Self:
        """Keep each default at or below its maximum.

        Returns:
            The settings.

        Raises:
            ValueError: If a default is over its maximum.
        """
        for kind in ("api", "mcp"):
            default = getattr(self, f"{kind}_class_search_default")
            largest = getattr(self, f"{kind}_class_search_max")
            if default > largest:
                name = f"{ENV_PREFIX}{kind.upper()}_CLASS_SEARCH"
                raise ValueError(
                    f"{name}_DEFAULT ({default}) is over {name}_MAX ({largest})"
                )
        return self


def load_api_settings() -> ApiSettings:
    """Build the limits from the current environment.

    Returns:
        The validated limits.

    Raises:
        ImproperlyConfigured: If a variable holds a value that makes no
            sense; the message names each such variable.
    """
    try:
        return ApiSettings()
    except ValidationError as exc:
        problems = "; ".join(
            " ".join(
                [
                    *(f"{ENV_PREFIX}{str(part).upper()}:" for part in error["loc"]),
                    error["msg"],
                ]
            )
            for error in exc.errors()
        )
        raise ImproperlyConfigured(problems) from exc
