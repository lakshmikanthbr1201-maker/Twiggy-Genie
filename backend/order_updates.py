"""Record genuine fulfilment information using the configured operator database connection."""

import argparse
from datetime import datetime
from typing import get_args
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.config import Settings, postgres_url
from backend.database import make_engine
from backend.order_lifecycle import update_order_tracking
from backend.schemas import OrderStatus
from backend.services import CommerceError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order-id", type=UUID, required=True)
    parser.add_argument("--status", choices=get_args(OrderStatus))
    parser.add_argument("--estimated-preparation-minutes", type=int)
    parser.add_argument("--estimated-packing-at", type=datetime.fromisoformat)
    parser.add_argument("--estimated-arrival-at", type=datetime.fromisoformat)
    parser.add_argument("--reason", help="Reason for a cancellation")
    args = parser.parse_args()
    try:
        engine = make_engine(postgres_url(Settings().database_url))
        try:
            with Session(engine) as session, session.begin():
                order = update_order_tracking(session, **vars(args))
        finally:
            engine.dispose()
    except CommerceError as exc:
        parser.exit(1, f"{exc}\n")
    except (SQLAlchemyError, ValueError):
        parser.exit(1, "Order update could not be saved. Check the database configuration and migrations.\n")
    print(f"Order {order.order_id} · {order.status} · updated {order.last_updated_at.isoformat()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
