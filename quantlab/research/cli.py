"""CLI for QuantLab pattern research (index, query, scan)."""
from __future__ import annotations

import argparse
import json
import os

from ..store import Store
from .service import PatternService


def main():
    parser = argparse.ArgumentParser(description="QuantLab pattern research CLI (CPU baseline / Kronos + FAISS)")
    parser.add_argument("--data-root", default=os.environ.get("QUANTLAB_DATA_ROOT", "E:/QuantLabData"))
    sub = parser.add_subparsers(dest="command", required=True)

    idx = sub.add_parser("index", help="Build and persist a pattern similarity index for a validated snapshot")
    idx.add_argument("--symbol", default="BTCUSDT")
    idx.add_argument("--timeframe", default="5m")
    idx.add_argument("--scale", choices=("short", "mid", "long"), default="mid")
    idx.add_argument("--window", type=int, default=None)
    idx.add_argument("--stride", type=int, default=1)

    qry = sub.add_parser("query", help="Search similar historical windows and forward outcome distributions")
    qry.add_argument("--symbol", default="BTCUSDT")
    qry.add_argument("--timeframe", default="5m")
    qry.add_argument("--start", type=int, required=True)
    qry.add_argument("--end", type=int, required=True)
    qry.add_argument("--scale", choices=("short", "mid", "long"), default="mid")
    qry.add_argument("--top-k", type=int, default=20)

    scn = sub.add_parser("scan", help="Scan registered multi-prototype patterns across a range")
    scn.add_argument("--symbol", default="BTCUSDT")
    scn.add_argument("--timeframe", default="5m")
    scn.add_argument("--start", type=int, default=None)
    scn.add_argument("--end", type=int, default=None)
    scn.add_argument("--min-sim", type=float, default=0.80)
    scn.add_argument("--limit", type=int, default=50)

    ev = sub.add_parser("eval", help="Run Phase A benchmark evaluation on a validated snapshot")
    ev.add_argument("--symbol", default="BTCUSDT")
    ev.add_argument("--timeframe", default="5m")
    ev.add_argument("--top-k", type=int, default=20)

    args = parser.parse_args()
    store = Store(args.data_root)
    if args.command == "eval":
        from .eval import evaluate_encoder
        result = evaluate_encoder(store, args.symbol, args.timeframe, top_k=args.top_k)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    svc = PatternService(store)

    if args.command == "index":
        result = svc.build_index(
            args.symbol, args.timeframe, scale=args.scale, window_bars=args.window, stride=args.stride
        )
    elif args.command == "query":
        result = svc.query(
            args.symbol, args.timeframe, args.start, args.end, scale=args.scale, top_k=args.top_k
        ).to_dict()
    else:
        result = svc.scan(
            args.symbol, args.timeframe, start=args.start, end=args.end, min_similarity=args.min_sim, limit=args.limit
        ).to_dict()

    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
