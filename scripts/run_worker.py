"""Drain the database-backed pipeline queue.

Usage::

    python -m scripts.run_worker          # process until the queue is empty
    python -m scripts.run_worker --limit 5
"""

from __future__ import annotations

import argparse
import asyncio

from app.db.session import AsyncSessionLocal, engine
from app.pipeline.runner import default_ocr_engine, run_all
from app.policy.loader import get_active_policy


async def _main(limit: int | None) -> int:
    policy = get_active_policy()
    engine_ = default_ocr_engine()
    processed = 0
    async with AsyncSessionLocal() as session:
        outcomes = await run_all(session, policy, ocr_engine=engine_, limit=limit)
        processed = len(outcomes)
        for outcome in outcomes:
            print(f"{outcome.stage}: {outcome.status} ({outcome.invoice_id})")
    await engine.dispose()
    return processed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)
    asyncio.run(_main(args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
