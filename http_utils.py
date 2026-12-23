
"""
Shared HTTP helper: POSTs JSON with retry + exponential backoff.

Every outbound call (Tavily search, OpenRouter chat completions) goes
through this helper.

Phase 2:
- Logs every actual HTTP attempt, including retries.
- Captures complete provider error responses for debugging.
- Captures generation/request IDs when available.
- Retries connection errors, timeouts, and retryable HTTP statuses.
- Raises immediately for non-retryable HTTP errors (such as HTTP 400).
"""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import random
import time
import json as json_module
from typing import Optional

import requests

from call_event_logger import log_event, utc_now_iso


RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class HttpCallFailed(RuntimeError):
    """Raised when an HTTP request fails."""
    pass


def _infer_provider(url: str) -> str:
    if "tavily.com" in url:
        return "tavily"

    if "openrouter.ai" in url:
        return "openrouter"

    return "unknown"


def _extract_error_details(response: requests.Response) -> str:
    """
    Extract the complete provider error response.

    Preserve metadata fields such as:
    - error.message
    - error.code
    - error.metadata
    - provider_name
    - provider-specific error information
    """

    try:
        error_payload = response.json()

        return json_module.dumps(
            error_payload,
            ensure_ascii=False,
            indent=2
        )

    except (ValueError, TypeError):
        return response.text or response.reason or "No error details returned."


def _get_request_id(response: requests.Response) -> str:
    """Return a provider request/generation ID when available."""

    possible_headers = [
        "x-generation-id",
        "x-request-id",
        "request-id",
        "x-amzn-requestid",
    ]

    for header in possible_headers:
        value = response.headers.get(header)

        if value:
            return value

    return "Not provided"


def _get_retry_after_seconds(response: requests.Response) -> Optional[float]:
    """
    Read the provider's retry instruction.

    Checks:
    1. HTTP Retry-After response header.
    2. error.metadata.retry_after_seconds.
    3. error.metadata.retry_after_seconds_raw.
    4. Retry-After nested inside metadata.headers.
    """

    # First: actual HTTP response header.
    header = response.headers.get("Retry-After")

    if header:
        try:
            return max(0.0, float(header))
        except ValueError:
            try:
                retry_date = parsedate_to_datetime(header)

                if retry_date.tzinfo is None:
                    retry_date = retry_date.replace(
                        tzinfo=timezone.utc
                    )

                seconds = (
                    retry_date - datetime.now(timezone.utc)
                ).total_seconds()

                return max(0.0, seconds)

            except (ValueError, TypeError, OverflowError):
                pass

    # Second: provider's JSON metadata.
    try:
        payload = response.json()
        error = payload.get("error", {})
        metadata = error.get("metadata", {})

        candidates = [
            metadata.get("retry_after_seconds"),
            metadata.get("retry_after_seconds_raw"),
            metadata.get("headers", {}).get("Retry-After"),
        ]

        for value in candidates:
            if value is not None:
                try:
                    return max(0.0, float(value))
                except (TypeError, ValueError):
                    continue

    except (ValueError, AttributeError, TypeError):
        pass

    return None



def post_json_with_retry(
    url: str,
    *,
    json: dict,
    headers: Optional[dict] = None,
    timeout: int = 60,
    max_retries: int = 3,
    base_delay: float = 1.5,
    run_id: Optional[str] = None,
    operation: str = "unknown",
) -> dict:

    """
    POST JSON with retry and exponential backoff.

    Every actual HTTP attempt is logged to:
        outputs/api_call_events.csv

    Retries:
        - Connection errors
        - Request timeouts
        - HTTP 429
        - HTTP 500, 502, 503, 504

    Non-retryable HTTP errors (including HTTP 400) are logged
    and raised immediately with the provider's complete response.
    """

    provider = _infer_provider(url)

    last_error: Exception = RuntimeError("No attempt made")

    for attempt in range(1, max_retries + 1):

        timestamp = utc_now_iso()
        retry_after_seconds = None

        try:

            response = requests.post(
                url,
                json=json,
                headers=headers,
                timeout=timeout,
            )

        except (requests.ConnectionError, requests.Timeout) as e:

            last_error = e

            log_event({
                "run_id": run_id,
                "provider": provider,
                "operation": operation,
                "endpoint": url,
                "attempt_number": attempt,
                "success": False,
                "status_code": "",
                "error": str(e)[:3000],
                "timestamp": timestamp,
            })

        else:

            # --------------------------------------------------
            # Non-retryable HTTP errors (e.g. HTTP 400)
            # --------------------------------------------------

            if response.status_code >= 400 and (
                response.status_code not in RETRYABLE_STATUS
            ):

                detail = _extract_error_details(response)
                retry_after_seconds = _get_retry_after_seconds(response)
                request_id = _get_request_id(response)

                # Keep the full response available for debugging.
                detail = detail[:3000]

                error_message = (
                    f"HTTP {response.status_code} from {provider} "
                    f"({url})\n"
                    f"Request/Generation ID: {request_id}\n"
                    f"Provider response:\n{detail}"
                )

                log_event({
                    "run_id": run_id,
                    "provider": provider,
                    "operation": operation,
                    "endpoint": url,
                    "attempt_number": attempt,
                    "success": False,
                    "status_code": response.status_code,
                    "error": error_message[:3000],
                    "timestamp": timestamp,
                })

                raise HttpCallFailed(error_message)

            # --------------------------------------------------
            # Successful HTTP response
            # --------------------------------------------------

            if response.status_code < 400:

                try:
                    result = response.json()

                except ValueError as e:

                    error_message = (
                        f"HTTP {response.status_code} from {provider}, "
                        f"but the response was not valid JSON: {str(e)}"
                    )

                    log_event({
                        "run_id": run_id,
                        "provider": provider,
                        "operation": operation,
                        "endpoint": url,
                        "attempt_number": attempt,
                        "success": False,
                        "status_code": response.status_code,
                        "error": error_message[:3000],
                        "timestamp": timestamp,
                    })

                    raise HttpCallFailed(error_message) from e

                log_event({
                    "run_id": run_id,
                    "provider": provider,
                    "operation": operation,
                    "endpoint": url,
                    "attempt_number": attempt,
                    "success": True,
                    "status_code": response.status_code,
                    "error": "",
                    "timestamp": timestamp,
                })

                return result

            # --------------------------------------------------
            # Retryable HTTP errors (429 / 5xx)
            # --------------------------------------------------

            detail = _extract_error_details(response)

            # Read Retry-After for retryable responses too (especially 429).
            # OpenRouter may provide this in the JSON error metadata even when
            # the HTTP response header itself is absent.
            retry_after_seconds = _get_retry_after_seconds(response)

            request_id = _get_request_id(response)

            last_error = RuntimeError(
                f"HTTP {response.status_code} from {provider}: "
                f"{detail[:1000]} "
                f"(Request ID: {request_id})"
            )

            log_event({
                "run_id": run_id,
                "provider": provider,
                "operation": operation,
                "endpoint": url,
                "attempt_number": attempt,
                "success": False,
                "status_code": response.status_code,
                "error": str(last_error)[:3000],
                "timestamp": timestamp,
            })

        # ------------------------------------------------------
        # Retry with exponential backoff
        # ------------------------------------------------------

        if attempt < max_retries:

            if retry_after_seconds is not None:
                # Never retry earlier than the provider requests.
                delay = retry_after_seconds + random.uniform(0.25, 0.75)
            else:
                # Use exponential backoff when no retry instruction exists.
                delay = (
                    base_delay * (2 ** (attempt - 1))
                    + random.uniform(0, 0.5)
                )

            print(
                f"   [retry {attempt}/{max_retries - 1}] "
                f"{last_error} -- retrying in {delay:.1f}s"
            )

            time.sleep(delay)

    raise HttpCallFailed(
        f"Gave up after {max_retries} attempts calling {url}: "
        f"{last_error}"
    )
