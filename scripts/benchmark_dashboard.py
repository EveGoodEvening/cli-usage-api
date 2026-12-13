"""Benchmark one dashboard refresh, using only synthetic demo snapshots.

Run with "uv run python scripts/benchmark_dashboard.py". The measurement includes
layout, prompt formatting and Textual widget updates. It excludes event-loop
scheduling, terminal painting, data acquisition and startup. Compare medians on
the same idle machine. This is intentionally separate from correctness tests.
"""

import asyncio
import statistics
import time
from dataclasses import replace
from uuid import UUID

from cli_usage_api.app import UsageApp
from cli_usage_api.demo import DEMO_NOW


async def benchmark() -> None:
    app = UsageApp(mode="demo")
    app.now = lambda: DEMO_NOW
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.set_reactive(UsageApp.language, "zh")
        templates = app.accounts
        snapshots = app.snapshots.copy()
        print("accounts  rows  median_ms")
        for count in (5, 20, 50):
            sources = [templates[i % len(templates)] for i in range(count)]
            app.accounts = tuple(
                replace(source, id=str(UUID(int=i, version=4)))
                for i, source in enumerate(sources, start=1)
            )
            app.snapshots = {
                account.id: replace(snapshots[source.id], account_id=account.id)
                for account, source in zip(app.accounts, sources, strict=True)
            }
            app._rebuild()
            app._render_rows()  # warm caches before sampling steady-state clock ticks
            samples = []
            for _ in range(7):
                start = time.perf_counter()
                app._render_rows()
                samples.append(1000 * (time.perf_counter() - start))
            print(f"{count:>8}  {len(app.rows):>4}  {statistics.median(samples):>9.2f}")


if __name__ == "__main__":
    asyncio.run(benchmark())
