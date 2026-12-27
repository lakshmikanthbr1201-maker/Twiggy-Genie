"""PostgreSQL engine and request-scoped sessions."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import Session


def make_engine(url: URL, *, connect_args: dict | None = None) -> Engine:
    return create_engine(
        url, pool_pre_ping=True, pool_timeout=5, hide_parameters=True,
        connect_args={"connect_timeout": 5, **(connect_args or {})},
    )


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


DatabaseSession = Annotated[Session, Depends(get_session)]
