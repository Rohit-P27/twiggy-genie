"""Local CLI utility for deterministically advancing persisted orders in Twiggy Genie.

SIMULATOR NOTICE:
This tool is strictly for local development and testing. It does NOT represent
real restaurant acceptance or courier delivery updates and never creates fake orders.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_API_ROOT = _REPO_ROOT / "services" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.db.session import create_db_engine, create_session_factory  # noqa: E402
from app.services.order_service import OrderNotFoundError  # noqa: E402
from app.services.order_simulator import (  # noqa: E402
    advance_all_active_orders,
    advance_order_once,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically advance persisted orders through the lifecycle "
            "(local simulator only; never creates fake orders)."
        )
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="SQLAlchemy database URL (defaults to DATABASE_URL env var).",
    )
    parser.add_argument(
        "--order-id",
        default=None,
        help="Optional single order ID to advance; omits to advance all active orders.",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=1,
        help="Number of deterministic progression steps to execute (>= 1).",
    )
    args = parser.parse_args(argv)

    if not args.database_url:
        print("ERROR: --database-url or DATABASE_URL is required.", file=sys.stderr)
        return 1
    if args.steps < 1:
        print("ERROR: --steps must be >= 1.", file=sys.stderr)
        return 1

    engine = create_db_engine(args.database_url)
    factory = create_session_factory(engine)
    try:
        for step in range(1, args.steps + 1):
            with factory() as session:
                try:
                    if args.order_id is not None:
                        results = [advance_order_once(session, order_id=args.order_id)]
                    else:
                        results = advance_all_active_orders(session)
                except OrderNotFoundError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    return 1

            print(f"[SIMULATOR step={step}] processed={len(results)}")
            for res in results:
                state = "ADVANCED" if res.advanced else "UNCHANGED_TERMINAL"
                print(f"  {res.order_id}: {res.previous_status} -> {res.new_status} ({state})")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
