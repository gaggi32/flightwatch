"""Test data for the screen tests."""

from collections.abc import Sequence
from typing import Any


def seed_watch(
    store: Any, *, prices: Sequence[int] = (900, 880, 850), pairs: int = 1, **kw: Any
) -> Any:
    """A watch with future date pairs and a few successful checks on the first pair."""
    from datetime import UTC, date, datetime, timedelta

    from flightwatch import db

    start = date.today() + timedelta(days=60)
    watch = db.Watch(
        name=kw.pop("name", "Ecuador"),
        origins=kw.pop("origins", ["ZRH"]),
        destinations=kw.pop("destinations", ["UIO", "GYE"]),
        date_pairs=[
            db.DatePair(
                outbound=start + timedelta(days=7 * i),
                return_date=start + timedelta(days=7 * i + 21),
            )
            for i in range(pairs)
        ],
        **kw,
    )
    store.save_watch(watch)
    assert watch.id is not None and watch.date_pairs[0].id is not None
    now = datetime.now(UTC)
    for n, price in enumerate(prices):
        db.add_check(
            store.conn,
            db.Check(
                watch_id=watch.id,
                date_pair_id=watch.date_pairs[0].id,
                checked_at=now - timedelta(hours=(len(prices) - n) * 6),
                price=price,
                price_level="low" if price == min(prices) else "typical",
                typical_low=800,
                typical_high=1000,
                airlines=["Iberia"],
                stops=1,
                duration_minutes=890,
                booking_url="https://www.google.com/travel/flights?q=test",
            ),
        )
    return watch
