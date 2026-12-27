"""Explicitly run a bounded number of demo order-simulator ticks."""

import argparse
from datetime import datetime, timedelta
from math import isfinite
from time import sleep

from pydantic import ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.config import OrderSimulatorSettings, Settings, postgres_url
from backend.database import make_engine
from backend.models import Order
from backend.order_lifecycle import NEXT_STATUS, record_transition
from backend.orders import database_time


def advance_due_orders(
    session: Session, settings: OrderSimulatorSettings, *, as_of: datetime, batch_size: int = 50,
) -> int:
    """Advance each selected order one stage in the caller's transaction."""
    if as_of.utcoffset() is None or batch_size < 1:
        raise ValueError("A timezone-aware tick time and positive batch size are required.")
    delay_by_status = {
        "placed": settings.order_simulator_accept_seconds,
        "accepted": settings.order_simulator_prepare_seconds,
        "preparing": settings.order_simulator_dispatch_seconds,
        "out_for_delivery": settings.order_simulator_deliver_seconds,
    }
    due = [
        and_(Order.status == status, Order.status_updated_at <= as_of - timedelta(seconds=seconds))
        for status, seconds in delay_by_status.items()
    ]
    query = (
        select(Order).where(or_(*due))
        .order_by(Order.status_updated_at, Order.id)
        .limit(batch_size).with_for_update(skip_locked=True)
    )
    orders = session.scalars(query).all()
    for order in orders:
        record_transition(session, order, NEXT_STATUS[order.status], source="simulator", changed_at=as_of)
    return len(orders)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticks", type=int, default=1, help="number of sweeps before stopping")
    parser.add_argument("--poll-seconds", type=float, default=2.0, help="seconds between sweeps")
    parser.add_argument("--batch-size", type=int, default=50, help="maximum orders advanced per sweep")
    args = parser.parse_args()
    if args.ticks < 1 or args.batch_size < 1 or not isfinite(args.poll_seconds) or args.poll_seconds <= 0:
        parser.error("ticks, batch size and poll seconds must all be positive")

    try:
        settings = OrderSimulatorSettings()
        engine = make_engine(postgres_url(Settings().database_url))
        try:
            for tick in range(1, args.ticks + 1):
                with Session(engine) as session, session.begin():
                    advanced = advance_due_orders(
                        session, settings, as_of=database_time(session), batch_size=args.batch_size,
                    )
                print(f"Tick {tick}/{args.ticks}: advanced {advanced} orders.", flush=True)
                if tick < args.ticks:
                    sleep(args.poll_seconds)
        finally:
            engine.dispose()
    except KeyboardInterrupt:
        print("Simulator stopped.")
    except (SQLAlchemyError, ValidationError, ValueError):
        parser.exit(1, "Simulator stopped. Check the database configuration, migrations, and interval settings.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
