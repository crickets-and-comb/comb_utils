"""A test suite for the API callers module."""

from collections.abc import Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import Any, Final, Literal, get_args
from unittest.mock import Mock, patch

import pytest
import requests
from typeguard import typechecked

from comb_utils import (
    BaseCaller,
    DeleteCaller,
    GetCaller,
    PagedResponseGetter,
    PostCaller,
    get_responses,
)
from comb_utils.lib import errors
from comb_utils.lib.constants import RateLimits

BASE_URL: Final[str] = "https://example.com/api/test"


RequestType = Literal["get", "post", "delete"]
REQUEST_TYPES: Final = get_args(RequestType)


@typechecked
def _caller_factory(request_type: RequestType) -> BaseCaller:
    mock_caller: BaseCaller

    # Repeated class definition to avoid mypy errors about abstract classes.
    if request_type == "get":

        class MockGetCaller(GetCaller):
            def _set_url(self) -> None:
                self._url = BASE_URL

        mock_caller = MockGetCaller(url=BASE_URL)

    elif request_type == "post":

        class MockPostCaller(PostCaller):
            def _set_url(self) -> None:
                self._url = BASE_URL

        mock_caller = MockPostCaller(url=BASE_URL)

    elif request_type == "delete":

        class MockDeleteCaller(DeleteCaller):
            def _set_url(self) -> None:
                self._url = BASE_URL

        mock_caller = MockDeleteCaller(url=BASE_URL)

    return mock_caller


ResponseSpec = dict[str, Any] | type[Exception]


@typechecked
def _side_effects(
    response_sequence: Sequence[ResponseSpec],
) -> list[Mock | type[Exception]]:
    """Mock responses from specs, passing exceptions through to be raised by the call."""
    return [resp if isinstance(resp, type) else Mock(**resp) for resp in response_sequence]


@pytest.mark.parametrize(
    "request_type",
    REQUEST_TYPES,
)
@typechecked
def test_key_call(request_type: RequestType) -> None:
    """Test `call_api` calls `_get_API_key`."""
    response_sequence: list[dict[str, Any]] = [
        {"json.return_value": {"data": [1, 2, 3]}, "status_code": 200}
    ]

    with patch(f"requests.{request_type}") as mock_request:
        mock_request.side_effect = _side_effects(response_sequence)
        mock_caller = _caller_factory(request_type)

        with patch.object(
            mock_caller, "_get_API_key", wraps=mock_caller._get_API_key
        ) as spy_handle_get_API_key:
            mock_caller.call_api()
            spy_handle_get_API_key.assert_called_once()


@pytest.mark.parametrize(
    "request_type",
    REQUEST_TYPES,
)
@pytest.mark.parametrize(
    "response_sequence, expected_result, error_context",
    [
        (
            [{"json.return_value": {"data": [1, 2, 3]}, "status_code": 200}],
            {"data": [1, 2, 3]},
            nullcontext(),
        ),
        ([{"json.return_value": {}, "status_code": 204}], {}, nullcontext()),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 429,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                },
                {"json.return_value": {"data": [5, 6]}, "status_code": 200},
            ],
            {"data": [5, 6]},
            nullcontext(),
        ),
        (
            [
                requests.exceptions.Timeout,
                {"json.return_value": {"data": [7, 8]}, "status_code": 200},
            ],
            {"data": [7, 8]},
            nullcontext(),
        ),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 598,
                    "raise_for_status.side_effect": errors.RequestTimeout,
                },
                {"json.return_value": {"data": [9]}, "status_code": 200},
            ],
            {"data": [9]},
            nullcontext(),
        ),
        (
            [
                {
                    "status_code": 598,
                    "raise_for_status.side_effect": requests.exceptions.Timeout,
                }
            ],
            None,
            pytest.raises(requests.exceptions.Timeout),
        ),
        (
            [
                {
                    "status_code": 400,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                }
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError, match="Got 400 response"),
        ),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 429,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                },
                {
                    "status_code": 400,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                },
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError, match="Got 400 response"),
        ),
        (
            [
                requests.exceptions.Timeout,
                {
                    "status_code": 400,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                },
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError, match="Got 400 response"),
        ),
    ],
)
@typechecked
def test_base_caller_response_handling(
    request_type: RequestType,
    response_sequence: list[ResponseSpec],
    expected_result: dict[str, Any] | None,
    error_context: AbstractContextManager,
) -> None:
    """Test `call_api` handling of different HTTP responses, including retries."""
    with patch(f"requests.{request_type}") as mock_request:
        mock_request.side_effect = _side_effects(response_sequence)
        mock_caller = _caller_factory(request_type)

        with patch.object(
            mock_caller, "_handle_429", wraps=mock_caller._handle_429
        ) as spy_handle_429, patch.object(
            mock_caller, "_handle_timeout", wraps=mock_caller._handle_timeout
        ) as spy_handle_timeout:

            with error_context:
                mock_caller.call_api()

                assert mock_caller.response_json == expected_result

                if any(
                    isinstance(resp, dict) and resp["status_code"] == 429
                    for resp in response_sequence
                ):
                    spy_handle_429.assert_called_once()

                if requests.exceptions.Timeout in response_sequence or any(
                    isinstance(resp, dict) and resp["status_code"] == 598
                    for resp in response_sequence
                ):
                    spy_handle_timeout.assert_called_once()

                assert mock_request.call_count == len(response_sequence)


@pytest.mark.parametrize(
    "request_type, response_sequence, expected_wait_time",
    [
        (
            "get",
            [{"status_code": 200, "raise_for_status.side_effect": None}],
            RateLimits.READ_SECONDS,
        ),
        (
            "post",
            [{"status_code": 200, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_SECONDS,
        ),
        (
            "delete",
            [{"status_code": 200, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_SECONDS,
        ),
        (
            "get",
            [{"status_code": 204, "raise_for_status.side_effect": None}],
            RateLimits.READ_SECONDS,
        ),
        (
            "post",
            [{"status_code": 204, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_SECONDS,
        ),
        (
            "delete",
            [{"status_code": 204, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_SECONDS,
        ),
        (
            "get",
            [
                {
                    "status_code": 429,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                },
                {"status_code": 200, "raise_for_status.side_effect": None},
            ],
            RateLimits.READ_SECONDS
            * RateLimits.WAIT_INCREASE_SCALAR
            * RateLimits.WAIT_DECREASE_SECONDS,
        ),
        (
            "post",
            [
                {
                    "status_code": 429,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                },
                {"status_code": 200, "raise_for_status.side_effect": None},
            ],
            RateLimits.WRITE_SECONDS
            * RateLimits.WAIT_INCREASE_SCALAR
            * RateLimits.WAIT_DECREASE_SECONDS,
        ),
        (
            "delete",
            [
                {
                    "status_code": 429,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError,
                },
                {"status_code": 200, "raise_for_status.side_effect": None},
            ],
            RateLimits.WRITE_SECONDS
            * RateLimits.WAIT_INCREASE_SCALAR
            * RateLimits.WAIT_DECREASE_SECONDS,
        ),
    ],
)
@typechecked
def test_base_caller_wait_time_adjusting(
    request_type: RequestType,
    response_sequence: list[dict[str, Any]],
    expected_wait_time: float,
) -> None:
    """Test request wait time adjustments on rate-limiting."""
    with patch(f"requests.{request_type}") as mock_request:
        mock_request.side_effect = _side_effects(response_sequence)

        mock_caller = _caller_factory(request_type)
        mock_caller.call_api()

        assert mock_caller.__class__._wait_seconds == expected_wait_time


@pytest.mark.parametrize(
    "request_type, response_sequence, expected_timeout",
    [
        (
            "get",
            [{"status_code": 200, "raise_for_status.side_effect": None}],
            RateLimits.READ_TIMEOUT_SECONDS,
        ),
        (
            "post",
            [{"status_code": 200, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_TIMEOUT_SECONDS,
        ),
        (
            "delete",
            [{"status_code": 200, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_TIMEOUT_SECONDS,
        ),
        (
            "get",
            [{"status_code": 204, "raise_for_status.side_effect": None}],
            RateLimits.READ_TIMEOUT_SECONDS,
        ),
        (
            "post",
            [{"status_code": 204, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_TIMEOUT_SECONDS,
        ),
        (
            "delete",
            [{"status_code": 204, "raise_for_status.side_effect": None}],
            RateLimits.WRITE_TIMEOUT_SECONDS,
        ),
        (
            "get",
            [
                requests.exceptions.Timeout,
                {"status_code": 200, "raise_for_status.side_effect": None},
            ],
            RateLimits.READ_TIMEOUT_SECONDS * RateLimits.WAIT_INCREASE_SCALAR,
        ),
        (
            "post",
            [
                requests.exceptions.Timeout,
                {"status_code": 200, "raise_for_status.side_effect": None},
            ],
            RateLimits.WRITE_TIMEOUT_SECONDS * RateLimits.WAIT_INCREASE_SCALAR,
        ),
        (
            "delete",
            [
                requests.exceptions.Timeout,
                {"status_code": 200, "raise_for_status.side_effect": None},
            ],
            RateLimits.WRITE_TIMEOUT_SECONDS * RateLimits.WAIT_INCREASE_SCALAR,
        ),
    ],
)
@typechecked
def test_base_caller_timeout_adjusting(
    request_type: RequestType,
    response_sequence: list[ResponseSpec],
    expected_timeout: float,
) -> None:
    """Test timeout adjustment on timeout retry."""
    with patch(f"requests.{request_type}") as mock_request:
        mock_request.side_effect = _side_effects(response_sequence)

        mock_caller = _caller_factory(request_type)
        mock_caller.call_api()

        assert mock_caller.__class__._timeout == expected_timeout


@pytest.mark.parametrize("request_type", REQUEST_TYPES)
@pytest.mark.parametrize(
    "timeout_type",
    [
        requests.exceptions.Timeout,
        requests.exceptions.ConnectTimeout,
        requests.exceptions.ReadTimeout,
    ],
)
@pytest.mark.parametrize("has_previous_response", [False, True])
@typechecked
def test_request_timeout_response(
    request_type: RequestType,
    timeout_type: type[requests.exceptions.Timeout],
    has_previous_response: bool,
) -> None:
    """Convert request timeouts to status errors without retaining stale responses."""
    timeout = timeout_type("Request timed out")
    caller = _caller_factory(request_type)
    if has_previous_response:
        caller._response = requests.Response()

    with patch(f"requests.{request_type}", side_effect=timeout):
        caller._make_call()

    with pytest.raises(errors.RequestTimeout, match="Request timed out") as exc_info:
        caller._response.raise_for_status()

    assert isinstance(exc_info.value, requests.exceptions.Timeout)
    assert exc_info.value.__cause__ is timeout
    with patch.object(caller, "_handle_timeout") as mock_handle_timeout:
        caller._raise_for_status()
    mock_handle_timeout.assert_called_once()


@pytest.mark.parametrize("request_type", REQUEST_TYPES)
@pytest.mark.parametrize("status_code", [200, 204])
@typechecked
def test_repeated_request_timeouts(request_type: RequestType, status_code: int) -> None:
    """Route each timeout retry through status handling and keep the final response."""
    response = Mock(status_code=status_code, **{"json.return_value": {"data": [1]}})
    caller = _caller_factory(request_type)
    initial_timeout = caller._timeout
    with patch(
        f"requests.{request_type}",
        side_effect=[
            requests.exceptions.ConnectTimeout,
            requests.exceptions.ReadTimeout,
            response,
        ],
    ) as mock_request, patch.object(
        caller, "_raise_for_status", wraps=caller._raise_for_status
    ) as spy_raise_for_status, patch.object(
        caller, "_parse_response", wraps=caller._parse_response
    ) as spy_parse_response, patch(
        "comb_utils.lib.api_callers.sleep"
    ):
        caller.call_api()

    assert spy_raise_for_status.call_count == 3
    spy_parse_response.assert_called_once()
    assert caller._response is response
    assert caller.response_json == ({"data": [1]} if status_code == 200 else {})
    assert [call.kwargs["timeout"] for call in mock_request.call_args_list] == [
        initial_timeout * RateLimits.WAIT_INCREASE_SCALAR**attempt for attempt in range(3)
    ]


@pytest.mark.parametrize(
    "response_sequence",
    [
        ([{"status_code": 200, "json.return_value": {"nextPageToken": "abc123"}}]),
        ([{"status_code": 200, "json.return_value": {"nextPageToken": None}}]),
        ([{"status_code": 200, "json.return_value": {}}]),
    ],
)
@typechecked
def test_paged_getter(response_sequence: list[dict[str, Any]]) -> None:
    """Test PagedResponseGetterBFB."""
    with patch("requests.get") as mock_request:
        mock_request.side_effect = _side_effects(response_sequence)

        url = "https://example.com/api/test"
        caller = PagedResponseGetter(page_url=url)
        caller.call_api()
        assert mock_request.call_args_list[0][1]["url"] == url
        assert caller.next_page_salsa == response_sequence[-1]["json.return_value"].get(
            "nextPageToken", None
        )


@pytest.mark.parametrize(
    "url, params, expected_url, error_context",
    [
        (BASE_URL, {}, BASE_URL, nullcontext()),
        (BASE_URL, {"foo": "bar"}, BASE_URL + "?foo=bar", nullcontext()),
        (
            BASE_URL + "?foo=bar",
            {"foo": "baz"},
            "",
            pytest.raises(
                errors.DuplicateKeysDetected,
                match="Duplicate entries found in query string",
            ),
        ),
        (
            BASE_URL + "?foo=bar",
            {"qux": "quux"},
            BASE_URL + "?foo=bar&qux=quux",
            nullcontext(),
        ),
        (
            BASE_URL + "?foo=bar",
            {"foo": "baz", "qux": "quux"},
            "",
            pytest.raises(
                errors.DuplicateKeysDetected,
                match="Duplicate entries found in query string",
            ),
        ),
        (BASE_URL, {"foo": "bar baz"}, BASE_URL + "?foo=bar+baz", nullcontext()),
        (BASE_URL, {"foo": "bar\nbaz"}, BASE_URL + "?foo=bar%0Abaz", nullcontext()),
        (BASE_URL, {"foo": "bar\rbaz"}, BASE_URL + "?foo=bar%0Dbaz", nullcontext()),
        (BASE_URL, {"foo": "bar\tbaz"}, BASE_URL + "?foo=bar%09baz", nullcontext()),
        (BASE_URL, {"foo": 'bar"baz'}, BASE_URL + "?foo=bar%22baz", nullcontext()),
        (BASE_URL, {"foo": "bar<baz"}, BASE_URL + "?foo=bar%3Cbaz", nullcontext()),
        (BASE_URL, {"foo": "bar>baz"}, BASE_URL + "?foo=bar%3Ebaz", nullcontext()),
        (BASE_URL, {"foo": "bar#baz"}, BASE_URL + "?foo=bar%23baz", nullcontext()),
        (BASE_URL, {"foo": "bar%baz"}, BASE_URL + "?foo=bar%25baz", nullcontext()),
        (BASE_URL, {"foo": "bar[baz"}, BASE_URL + "?foo=bar%5Bbaz", nullcontext()),
        (BASE_URL, {"foo": "bar]baz"}, BASE_URL + "?foo=bar%5Dbaz", nullcontext()),
        (BASE_URL, {"foo": "bar{baz"}, BASE_URL + "?foo=bar%7Bbaz", nullcontext()),
        (BASE_URL, {"foo": "bar}baz"}, BASE_URL + "?foo=bar%7Dbaz", nullcontext()),
        (BASE_URL, {"foo": "bar|baz"}, BASE_URL + "?foo=bar%7Cbaz", nullcontext()),
        (BASE_URL, {"foo": "bar\\baz"}, BASE_URL + "?foo=bar%5Cbaz", nullcontext()),
        (BASE_URL, {"foo": "bar^baz"}, BASE_URL + "?foo=bar%5Ebaz", nullcontext()),
    ],
)
@typechecked
def test_paged_getter_params(
    url: str, params: dict, expected_url: str, error_context: AbstractContextManager
) -> None:
    """Test addition of query string parameters in url."""
    response_sequence: list[dict[str, Any]] = [
        {"json.return_value": {"data": [1, 2, 3]}, "status_code": 200}
    ]
    with patch("requests.get") as mock_request, error_context:
        mock_request.side_effect = _side_effects(response_sequence)

        caller = PagedResponseGetter(page_url=url, params=params)
        caller.call_api()
        assert mock_request.call_args_list[0][1]["url"] == expected_url


@pytest.mark.parametrize(
    "responses, expected_result, error_context",
    [
        (
            [
                {
                    "json.return_value": {"data": [1, 2, 3], "nextPageToken": None},
                    "status_code": 200,
                }
            ],
            [{"data": [1, 2, 3], "nextPageToken": None}],
            nullcontext(),
        ),
        (
            [
                {
                    "json.return_value": {"data": [1], "nextPageToken": "abc"},
                    "status_code": 200,
                },
                {
                    "json.return_value": {"data": [2], "nextPageToken": None},
                    "status_code": 200,
                },
            ],
            [
                {"data": [1], "nextPageToken": "abc"},
                {"data": [2], "nextPageToken": None},
            ],
            nullcontext(),
        ),
        (
            [
                {"json.return_value": {}, "status_code": 429},
                {"json.return_value": {}, "status_code": 429},
                {
                    "json.return_value": {"data": [3], "nextPageToken": "asfg"},
                    "status_code": 200,
                },
                {"json.return_value": {}, "status_code": 429},
                {
                    "json.return_value": {"data": [54], "nextPageToken": None},
                    "status_code": 200,
                },
            ],
            [
                {"data": [3], "nextPageToken": "asfg"},
                {"data": [54], "nextPageToken": None},
            ],
            nullcontext(),
        ),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 400,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError(),
                }
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError),
        ),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 401,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError(),
                }
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError),
        ),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 403,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError(),
                }
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError),
        ),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 404,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError(),
                }
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError),
        ),
        (
            [
                {
                    "json.return_value": {},
                    "status_code": 500,
                    "raise_for_status.side_effect": requests.exceptions.HTTPError(),
                }
            ],
            None,
            pytest.raises(requests.exceptions.HTTPError),
        ),
    ],
)
@typechecked
def test_get_responses_returns(
    responses: list[dict[str, Any]],
    expected_result: list[dict[str, Any]] | None,
    error_context: AbstractContextManager,
) -> None:
    """Test get_responses function."""
    with patch("requests.get") as mock_get:
        mock_get.side_effect = [Mock(**resp) for resp in responses]

        with error_context:
            result = get_responses(url=BASE_URL, paged_response_class=PagedResponseGetter)
            assert result == expected_result

        assert mock_get.call_count == len(responses)


@pytest.mark.parametrize(
    "params, responses",
    [
        (
            "",
            [
                {
                    "json.return_value": {"data": [1, 2, 3], "nextPageToken": None},
                    "status_code": 200,
                }
            ],
        ),
        (
            "",
            [
                {
                    "json.return_value": {"data": [1], "nextPageToken": "abc"},
                    "status_code": 200,
                },
                {
                    "json.return_value": {"data": [2], "nextPageToken": None},
                    "status_code": 200,
                },
            ],
        ),
        (
            "",
            [
                {"json.return_value": {}, "status_code": 429},
                {"json.return_value": {}, "status_code": 429},
                {
                    "json.return_value": {"data": [3], "nextPageToken": "asfg"},
                    "status_code": 200,
                },
                {"json.return_value": {}, "status_code": 429},
                {
                    "json.return_value": {"data": [54], "nextPageToken": None},
                    "status_code": 200,
                },
            ],
        ),
        (
            "?filter.startsGte=2015-12-12&filter.startsLTE=2021-06-25",
            [
                {
                    "json.return_value": {"data": [1], "nextPageToken": "abc"},
                    "status_code": 200,
                },
                {
                    "json.return_value": {"data": [2], "nextPageToken": None},
                    "status_code": 200,
                },
            ],
        ),
    ],
)
@typechecked
def test_get_responses_urls(responses: list[dict[str, Any]], params: str) -> None:
    """Test get_responses function."""
    base_url = f"{BASE_URL}{params}"
    with patch("requests.get") as mock_get:
        mock_get.side_effect = [Mock(**resp) for resp in responses]

        _ = get_responses(url=base_url, paged_response_class=PagedResponseGetter)

        expected_urls = [base_url]
        last_next_page_token = None
        for resp in responses:
            next_page_token = resp["json.return_value"].get("nextPageToken")
            if next_page_token or (not next_page_token and resp["status_code"] == 429):
                if resp["status_code"] == 429:
                    next_page_token = last_next_page_token
                last_next_page_token = next_page_token

                token_prefix = "?" if "?" not in base_url else "&"
                token = (
                    f"{token_prefix}pageToken={next_page_token}" if next_page_token else ""
                )
                expected_urls.append(f"{base_url}{token}")

        actual_urls = [call[1]["url"] for call in mock_get.call_args_list]

        assert actual_urls == expected_urls
