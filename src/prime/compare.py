"""python -m prime.compare --variant 53 --engine pg: один процесс = одна база, иначе память врет."""
from __future__ import annotations

import argparse
import platform
import statistics
import sys
import time

from .sources import get_ch_client, get_pg_engine, run_week_query
from .mem import peak_mib
from .week import variant_from_db, week_for_variant


def main() -> None:
    ap = argparse.ArgumentParser(description="Замер времени и пика памяти по одной базе")
    ap.add_argument("--variant", type=int, default=None)
    ap.add_argument("--engine", choices=["pg", "ch"], required=True,
                    help="pg или ch, два движка в одном процессе не мешаются")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--warmup", type=int, default=1, help="прогрев: соединение, план, кэш")
    ap.add_argument("--out", default=None, help="записать тот же вывод в файл UTF-8, минуя консоль")
    args = ap.parse_args()

    engine_or_client = get_pg_engine() if args.engine == "pg" else get_ch_client()
    kind = args.engine
    variant = args.variant if args.variant is not None else variant_from_db(get_pg_engine())
    week = week_for_variant(variant)
    title = "PostgreSQL" if kind == "pg" else "ClickHouse"

    warm = [run_week_query(engine_or_client, week, kind) for _ in range(args.warmup)]
    timings_ms = []
    rows = 0
    for _ in range(args.repeats):
        t0 = time.perf_counter()
        rows = run_week_query(engine_or_client, week, kind)   # от отправки SQL до всех строк в Python
        timings_ms.append((time.perf_counter() - t0) * 1000)

    lines = [
        f"движок: {title}; вариант {week.variant}; окно {week.utc_start} .. {week.utc_after_end} UTC",
        f"строк за неделю в Python: {rows}; прогрев {args.warmup} запросов ({warm[0]} строк) в замер не входит",
        *[f"  повтор {i}: {ms:.1f} мс" for i, ms in enumerate(timings_ms, start=1)],
        f"медиана: {statistics.median(timings_ms):.1f} мс; мин {min(timings_ms):.1f}; "
        f"макс {max(timings_ms):.1f}; разброс {max(timings_ms) - min(timings_ms):.1f} мс",
        f"пик памяти клиента: {peak_mib():.1f} МиБ (peak_wset всего процесса)",
        f"среда: {platform.platform()}; Python {sys.version.split()[0]}; "
        f"клиент на этой машине, база - учебная (сеть)",
    ]
    print("\n".join(lines))
    if args.out:
        from pathlib import Path
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"файл записан: {args.out}")
    if kind == "pg":
        engine_or_client.dispose()      # как в db.py: соединение не держим


if __name__ == "__main__":
    main()