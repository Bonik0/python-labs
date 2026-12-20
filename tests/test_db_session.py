from unittest.mock import AsyncMock, Mock

import pytest

from school_lab.db import session


@pytest.mark.asyncio
async def test_async_pool_closed_when_sync_setup_fails(monkeypatch):
    engine = AsyncMock()
    monkeypatch.setattr(session, "connect", Mock(return_value=(engine, Mock())))
    monkeypatch.setattr(session, "connect_sync", Mock(side_effect=ConnectionError))

    with pytest.raises(ConnectionError):
        async with session.database_sessions("test"):
            pytest.fail("Запуск должен прерваться до входа в контекст")

    engine.dispose.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_both_pools_closed_on_startup_error(monkeypatch):
    engine = AsyncMock()
    sync_engine = Mock()
    monkeypatch.setattr(session, "connect", Mock(return_value=(engine, Mock())))
    monkeypatch.setattr(
        session, "connect_sync", Mock(return_value=(sync_engine, Mock()))
    )

    with pytest.raises(RuntimeError, match="startup"):
        async with session.database_sessions("test"):
            raise RuntimeError("startup")

    sync_engine.dispose.assert_called_once_with()
    engine.dispose.assert_awaited_once_with()
