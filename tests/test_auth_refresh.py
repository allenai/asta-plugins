"""Tests for refreshing rotating authentication tokens."""

import logging
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from asta.auth.exceptions import AuthenticationError
from asta.auth.storage import TokenStorage
from asta.auth.token_manager import TokenManager


def make_manager():
    storage = MagicMock(spec=TokenStorage)
    storage.load_tokens.return_value = {
        "access_token": "old-access",
        "refresh_token": "old-refresh",
        "expires_at": 0,
    }
    return TokenManager(
        "test.auth0.com", "test-client", "test-audience", storage=storage
    )


def mock_transport(monkeypatch, handler):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "asta.auth.device_flow.httpx.AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    sleep = AsyncMock()
    monkeypatch.setattr("asta.auth.token_manager.asyncio.sleep", sleep)
    return sleep


def success():
    return httpx.Response(
        200,
        json={
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "token_type": "Bearer",
            "expires_in": 3600,
        },
    )


async def test_refresh_allows_slow_token_endpoint(monkeypatch):
    timeouts = []

    def handler(request):
        timeouts.append(request.extensions["timeout"])
        return success()

    mock_transport(monkeypatch, handler)
    manager = make_manager()

    assert await manager.get_valid_access_token() == "new-access"
    assert timeouts[0]["read"] == 30.0
    assert timeouts[0]["connect"] == 5.0
    assert (
        manager.storage.save_tokens.call_args.args[0]["refresh_token"] == "new-refresh"
    )


async def test_failed_save_does_not_resend_rotated_refresh_token(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return success()

    sleep = mock_transport(monkeypatch, handler)
    manager = make_manager()
    error = OSError("disk full")
    manager.storage.save_tokens.side_effect = error

    with pytest.raises(
        AuthenticationError, match="Could not save refreshed tokens"
    ) as exc:
        await manager.get_valid_access_token()

    assert exc.value.__cause__ is error
    assert len(requests) == 1
    assert manager.storage.save_tokens.call_count == 1
    sleep.assert_not_awaited()


async def test_refresh_retries_connection_errors(monkeypatch, caplog):
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            raise httpx.ConnectTimeout("", request=request)
        return success()

    mock_transport(monkeypatch, handler)
    manager = make_manager()

    with caplog.at_level(logging.WARNING):
        assert await manager.get_valid_access_token() == "new-access"

    assert len(requests) == 2
    assert "ConnectTimeout" in caplog.text
    manager.storage.save_tokens.assert_called_once()


async def test_refresh_invalid_grant_is_not_retried(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(403, json={"error": "invalid_grant"})

    mock_transport(monkeypatch, handler)
    manager = make_manager()

    with pytest.raises(AuthenticationError, match="invalid_grant"):
        await manager.get_valid_access_token()

    assert len(requests) == 1
    manager.storage.save_tokens.assert_not_called()
