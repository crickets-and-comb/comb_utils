"""Module for custom exceptions."""

from requests.exceptions import Timeout


class CombUtilsError(Exception):
    """Base class for exceptions in this module."""


class DuplicateKeysDetected(CombUtilsError):
    """Raised when a user enters a query string key twice."""


class RequestTimeout(CombUtilsError, Timeout):
    """Raised by a synthetic response when an API request times out."""
