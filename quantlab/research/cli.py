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
    ev.add_argument("--encoder", choices=("cpu", "kronos"), default="cpu")
    ev.add_argument("--kronos-repo", default=os.environ.get("KRONOS_REPO_PATH"))
    ev.add_argument("--lora-path", default=None)
    ev.add_argument("--device", default="auto")
    ev.add_argument("--batch-size", type=int, default=64)

    tr = sub.add_parser("train-lora", help="Train Phase B Contrastive LoRA adapter (supports multi-symbol/timeframe & feedback)")
    tr.add_argument("--symbol", default="BTCUSDT")
    tr.add_argument("--timeframe", default="5m")
    tr.add_argument("--symbols", default=None, help="Comma-separated symbols, e.g. BTCUSDT,ETHUSDT,SOLUSDT")
    tr.add_argument("--timeframes", default=None, help="Comma-separated timeframes, e.g. 5m,15m,1h")
    tr.add_argument("--all-stored", action="store_true", help="Train across all validated series in Store")
    tr.add_argument("--kronos-repo", required=True)
    tr.add_argument("--output-name", default="kronos-small-lora-v1")
    tr.add_argument("--epochs", type=int, default=8)
    tr.add_argument("--batch-size", type=int, default=64)
    tr.add_argument("--lr", type=float, default=3e-4)
    tr.add_argument("--device", default="cuda:0")

    ex = sub.add_parser("export-onnx", help="Export Kronos (mini/small/base) with KV-Cache + INT8 to ONNX for WebGPU/WASM")
    ex.add_argument("--model", choices=("mini", "small", "base"), default="mini")
    ex.add_argument("--output-dir", default=None)
    ex.add_argument("--kronos-repo", default=os.environ.get("KRONOS_REPO_PATH"))
    ex.add_argument("--no-int8", action="store_true")

    args = parser.parse_args()
    store = Store(args.data_root)
    if args.command == "export-onnx":
        from pathlib import Path
        from .export_onnx import export_kronos_onnx
        out_dir = args.output_dir or str(Path(args.data_root) / "pattern_research" / "onnx" / f"kronos-{args.model}")
        result = export_kronos_onnx(
            output_dir=out_dir,
            model_key=args.model,
            kronos_repo=args.kronos_repo,
            quantize_int8=not args.no_int8,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    if args.command == "train-lora":
        from .train_lora import train_kronos_lora
        sym_list = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
        tf_list = [t.strip() for t in args.timeframes.split(",") if t.strip()] if args.timeframes else None
        result = train_kronos_lora(
            store,
            kronos_repo=args.kronos_repo,
            symbol=args.symbol,
            timeframe=args.timeframe,
            symbols=sym_list,
            timeframes=tf_list,
            all_stored=args.all_stored,
            output_name=args.output_name,
            device=args.device,
            epochs=args.epochs,
            batch_size=args.batch_size,
            lr=args.lr,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    if args.command == "eval":
        from .eval import evaluate_encoder
        enc = None
        if args.encoder == "kronos":
            from .kronos_encoder import KronosPatternEncoder
            dev = args.device
            if dev == "auto":
                import torch
                dev = "cuda:0" if torch.cuda.is_available() else "cpu"
            enc = KronosPatternEncoder(
                kronos_repo=args.kronos_repo,
                lora_path=args.lora_path,
                device=dev,
                batch_size=args.batch_size,
            )
        result = evaluate_encoder(store, args.symbol, args.timeframe, encoder=enc, top_k=args.top_k)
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
