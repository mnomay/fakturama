"""CLI: extract, run the Order-first flow, dump the accessibility tree, generate the sample PO."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fakturama-itc",
        description="Turn one order image into a verified Fakturama Order + linked Invoice.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_extract = sub.add_parser("extract", help="Extract and validate structured data from an order image")
    p_extract.add_argument("image", type=Path)
    p_extract.add_argument("--from-json", type=Path, default=None)
    p_extract.add_argument("-o", "--output", type=Path, default=None)

    p_run = sub.add_parser("run", help="Extract, then drive Fakturama Order-first through Invoice")
    p_run.add_argument("image", type=Path)
    p_run.add_argument("--from-json", type=Path, default=None)
    p_run.add_argument("--dry-run", action="store_true", help="Extract and write the audit record only")

    p_dump = sub.add_parser("dump-ui", help="Dump Fakturama's accessibility tree")
    p_dump.add_argument("-o", "--output", type=Path, default=ROOT / "screenshots" / "ax-tree.txt")

    sub.add_parser("generate-sample", help="Write samples/sample_order.png and sample_order.json")

    args = parser.parse_args(argv)

    if args.cmd == "generate-sample":
        from fakturama_itc.sample_image import write_sample

        png, js = write_sample(ROOT / "samples")
        print(f"Wrote {png}")
        print(f"Wrote {js}")
        return 0

    if args.cmd == "dump-ui":
        from fakturama_itc.uia import dump_ui

        text = dump_ui(args.output)
        print(text[:4000])
        print(f"\nWrote {args.output}")
        return 0

    if args.cmd == "extract":
        from fakturama_itc.extract import extract_order

        order = extract_order(args.image, extracted_json=args.from_json)
        payload = order.model_dump(mode="json")
        text = json.dumps(payload, indent=2, ensure_ascii=False)
        if args.output:
            args.output.write_text(text, encoding="utf-8")
            print(f"Wrote {args.output}")
        else:
            print(text)
        return 0

    if args.cmd == "run":
        from fakturama_itc.exceptions import ImageToCashError
        from fakturama_itc.flow import run

        try:
            record = run(args.image, from_json=args.from_json, dry_run=args.dry_run)
        except ImageToCashError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(record.model_dump(mode="json"), indent=2, default=str)[:4000])
        print("success" if record.success else f"stopped: {record.stopped_reason}")
        return 0 if record.success or args.dry_run else 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
