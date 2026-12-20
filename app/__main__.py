import json
import logging
from argparse import ArgumentParser
from datetime import date
from pathlib import Path
from app.analytics import report, reconcile, csv_report
from app.generator import generate, Config
from app.importer import import_file


def main() -> None:
    parser = ArgumentParser(prog="python -m app")
    sub = parser.add_subparsers(dest="action", required=True)
    load = sub.add_parser("import")
    load.add_argument("file", type=Path)
    load.add_argument("--resume", action="store_true")
    load.add_argument("--dry-run", action="store_true")
    load.add_argument("--batch-size", type=int, default=10000)
    show = sub.add_parser("report")
    for p in (load, show):
        p.add_argument("--start", type=date.fromisoformat)
        p.add_argument("--end", type=date.fromisoformat)
    show.add_argument("--date", type=date.fromisoformat)
    show.add_argument("--grouping", choices=["all", "source", "account"], default="all")
    show.add_argument("--csv", type=Path)
    sub.add_parser("reconcile").add_argument("--expected", type=Path)
    gen = sub.add_parser("generate")
    gen.add_argument("--output", type=Path, default=Path("generated"))
    for name, value in Config().model_dump().items():
        gen.add_argument(
            "--" + name,
            default=value,
            type=date.fromisoformat if isinstance(value, date) else type(value),
        )
    sub.add_parser("benchmark")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    result: object
    match args.action:
        case "import":
            result = import_file(
                args.file,
                resume=args.resume,
                dry_run=args.dry_run,
                batch_size=args.batch_size,
                start=args.start,
                end=args.end,
            )
        case "report":
            if (
                args.date
                and (args.start or args.end)
                or not args.date
                and not (args.start and args.end)
            ):
                parser.error("Укажите --date или --start и --end")
            rows = report(args.date or args.start, args.date or args.end, args.grouping)
            if args.csv:
                args.csv.write_bytes(csv_report(rows))
            result = rows
        case "generate":
            cfg = Config(**{k: getattr(args, k) for k in Config.model_fields})
            generate(args.output, cfg)
            result = {"folder": args.output, "parameters": cfg.model_dump()}
        case "benchmark":
            from app.benchmark import benchmark

            benchmark()
            return
        case _:
            result = reconcile(
                json.loads(args.expected.read_text()) if args.expected else None
            )
            if result["differences"]:
                print(json.dumps(result, default=str))
                raise SystemExit(1)
    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
