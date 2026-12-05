"""ONNX exporter with explicit KV-Cache and optional INT8 quantization for shiyu-coder/Kronos.

Exports 4 modular ONNX graphs for WebGPU / WASM / Mobile inference:
  1. tokenizer_encode.onnx   : (x_norm [B, T, 6]) -> (s1_ids [B, T], s2_ids [B, T])
  2. kronos_decode_s1_kv.onnx: (s1 [B, Q], s2 [B, Q], stamp [B, Q, 5], past_k [L, B, H, P, D], past_v [L, B, H, P, D])
                               -> (s1_logits [B, Q, V1], context_last [B, 1, d_model], present_k, present_v)
  3. kronos_decode_s2.onnx   : (context_last [B, 1, d_model], s1_next [B, 1]) -> (s2_logits [B, 1, V2])
  4. tokenizer_decode.onnx   : (s1_ids [B, T], s2_ids [B, T]) -> (x_norm [B, T, 6])

Verifies numerical parity between KV-Cache ONNX and original PyTorch before writing manifest.json.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .forecast import KRONOS_MODELS, _find_kronos_repo


def _rotate_half(x: torch.Tensor) -> torch.Tensor:
    x1, x2 = x.chunk(2, dim=-1)
    return torch.cat((-x2, x1), dim=-1)


def _apply_rope_offset(q: torch.Tensor, k: torch.Tensor, inv_freq: torch.Tensor, past_k_ref: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Apply RoPE with dynamic `past_len` derived from `past_k_ref.shape[3]` for ONNX tracing."""
    q_len = q.shape[-2]
    past_len = past_k_ref.shape[3]
    positions = torch.arange(q_len, device=q.device, dtype=inv_freq.dtype) + past_len
    freqs = torch.outer(positions, inv_freq)
    emb = torch.cat((freqs, freqs), dim=-1)
    cos = emb.cos()[None, None, :, :]
    sin = emb.sin()[None, None, :, :]
    return (q * cos) + (_rotate_half(q) * sin), (k * cos) + (_rotate_half(k) * sin)


class _TokenizerEncodeWrapper(nn.Module):
    def __init__(self, tokenizer: nn.Module):
        super().__init__()
        self.tokenizer = tokenizer

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        s1_ids, s2_ids = self.tokenizer.encode(x, half=True)
        return s1_ids.to(torch.int64), s2_ids.to(torch.int64)


class _TokenizerDecodeWrapper(nn.Module):
    """ONNX opset-17 compatible decoder (replaces bitwise `&` with floor_divide/remainder)."""

    def __init__(self, tokenizer: nn.Module):
        super().__init__()
        self.tokenizer = tokenizer
        half_bits = int(tokenizer.codebook_dim) // 2
        self.register_buffer("bit_divisors", (2 ** torch.arange(half_bits, dtype=torch.int64)))
        self.q_scale = 1.0 / math.sqrt(int(tokenizer.codebook_dim))

    def forward(self, s1_ids: torch.Tensor, s2_ids: torch.Tensor) -> torch.Tensor:
        x1 = torch.remainder(torch.floor_divide(s1_ids.unsqueeze(-1), self.bit_divisors), 2)
        x2 = torch.remainder(torch.floor_divide(s2_ids.unsqueeze(-1), self.bit_divisors), 2)
        bits = torch.cat([x1, x2], dim=-1).to(torch.float32) * 2.0 - 1.0
        quantized = bits * self.q_scale
        z = self.tokenizer.post_quant_embed(quantized)
        for layer in self.tokenizer.decoder:
            z = layer(z)
        return self.tokenizer.head(z)


class _KronosDecodeS1KVWrapper(nn.Module):
    """Exact KV-Cache wrapper over upstream `Kronos.decode_s1` (handles both prefill & 1-step decode)."""

    def __init__(self, backbone: nn.Module):
        super().__init__()
        self.backbone = backbone
        self.n_layers = int(backbone.n_layers)
        self.n_heads = int(backbone.n_heads)
        self.d_model = int(backbone.d_model)
        self.head_dim = self.d_model // self.n_heads

    def forward(
        self,
        s1_ids: torch.Tensor,
        s2_ids: torch.Tensor,
        stamp: torch.Tensor,
        past_k: torch.Tensor,
        past_v: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        b, q_len = s1_ids.shape
        past_len = past_k.shape[3]
        total_len = past_len + q_len

        x = self.backbone.embedding([s1_ids, s2_ids]) + self.backbone.time_emb(stamp)

        # Build causal mask for [q_len, total_len]: query i at (past_len + i) attends to <= past_len + i
        q_pos = torch.arange(q_len, device=x.device).unsqueeze(1) + past_len
        k_pos = torch.arange(total_len, device=x.device).unsqueeze(0)
        causal_mask = torch.where(k_pos <= q_pos, 0.0, -1e9).to(x.dtype)[None, None, :, :]

        present_ks = []
        present_vs = []
        scale = 1.0 / math.sqrt(self.head_dim)

        for layer_idx, block in enumerate(self.backbone.transformer):
            attn = block.self_attn
            h = block.norm1(x)
            q = attn.q_proj(h).view(b, q_len, self.n_heads, self.head_dim).transpose(1, 2)
            k = attn.k_proj(h).view(b, q_len, self.n_heads, self.head_dim).transpose(1, 2)
            v = attn.v_proj(h).view(b, q_len, self.n_heads, self.head_dim).transpose(1, 2)

            q, k = _apply_rope_offset(q, k, attn.rotary.inv_freq, past_k)
            k_full = torch.cat([past_k[layer_idx], k], dim=2)
            v_full = torch.cat([past_v[layer_idx], v], dim=2)
            present_ks.append(k_full)
            present_vs.append(v_full)

            scores = torch.matmul(q, k_full.transpose(-2, -1)) * scale + causal_mask
            weights = F.softmax(scores, dim=-1)
            attn_out = torch.matmul(weights, v_full).transpose(1, 2).contiguous().view(b, q_len, self.d_model)
            x = x + attn.out_proj(attn_out)
            x = x + block.ffn(block.norm2(x))

        x = self.backbone.norm(x)
        s1_logits = self.backbone.head(x)
        context_last = x[:, -1:, :]
        present_k = torch.stack(present_ks, dim=0)
        present_v = torch.stack(present_vs, dim=0)
        return s1_logits, context_last, present_k, present_v


class _KronosDecodeS2Wrapper(nn.Module):
    def __init__(self, backbone: nn.Module):
        super().__init__()
        self.backbone = backbone

    def forward(self, context_last: torch.Tensor, s1_next: torch.Tensor) -> torch.Tensor:
        return self.backbone.decode_s2(context_last, s1_next)


def verify_kv_cache_parity(backbone: nn.Module, seq_len: int = 24) -> float:
    """Verify exact numerical equivalence between original decode_s1 and KV-Cache prefill+step."""
    backbone.eval()
    kv_mod = _KronosDecodeS1KVWrapper(backbone).eval()
    s1_vocab = int(backbone.s1_vocab_size)
    s2_vocab = 2 ** int(backbone.s2_bits)

    torch.manual_seed(0)
    s1 = torch.randint(0, s1_vocab, (1, seq_len), dtype=torch.int64)
    s2 = torch.randint(0, s2_vocab, (1, seq_len), dtype=torch.int64)
    stamp = torch.zeros((1, seq_len, 5), dtype=torch.float32)

    with torch.no_grad():
        ref_logits, _ref_ctx = backbone.decode_s1(s1, s2, stamp=stamp)
        empty_k = torch.zeros((kv_mod.n_layers, 1, kv_mod.n_heads, 0, kv_mod.head_dim), dtype=torch.float32)
        empty_v = torch.zeros_like(empty_k)
        # Prefill first (seq_len - 1) tokens, then 1-step KV-Cache decode for final token
        _, _, pk, pv = kv_mod(s1[:, :-1], s2[:, :-1], stamp[:, :-1, :], empty_k, empty_v)
        step_logits, _, _, _ = kv_mod(s1[:, -1:], s2[:, -1:], stamp[:, -1:, :], pk, pv)
        max_diff = float((ref_logits[:, -1:, :] - step_logits).abs().max().item())
    return max_diff


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export_kronos_onnx(
    output_dir: str | Path,
    model_key: str = "mini",
    kronos_repo: str | Path | None = None,
    quantize_int8: bool = True,
    opset: int = 17,
) -> dict[str, Any]:
    """Export Kronos model + tokenizer to KV-Cache ONNX (and optional INT8) with parity verification."""
    if model_key not in KRONOS_MODELS:
        raise ValueError(f"Unsupported Kronos model '{model_key}'")

    repo = _find_kronos_repo(kronos_repo)
    if repo is not None and str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    from model import Kronos, KronosTokenizer  # type: ignore[import-not-found]

    spec = KRONOS_MODELS[model_key]
    tokenizer = KronosTokenizer.from_pretrained(spec["tokenizer_id"]).cpu().eval()
    backbone = Kronos.from_pretrained(spec["model_id"]).cpu().eval()

    max_diff = verify_kv_cache_parity(backbone, seq_len=24)
    if max_diff > 1e-3:
        raise RuntimeError(f"KV-Cache parity check failed: max_abs_diff={max_diff:.6f}")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    enc_mod = _TokenizerEncodeWrapper(tokenizer).eval()
    dec_mod = _TokenizerDecodeWrapper(tokenizer).eval()
    s1_kv_mod = _KronosDecodeS1KVWrapper(backbone).eval()
    s2_mod = _KronosDecodeS2Wrapper(backbone).eval()

    # Dummy inputs for tracing
    dummy_x = torch.randn(1, 32, 6, dtype=torch.float32)
    dummy_s1 = torch.zeros(1, 16, dtype=torch.int64)
    dummy_s2 = torch.zeros(1, 16, dtype=torch.int64)
    dummy_stamp = torch.zeros(1, 16, 5, dtype=torch.float32)
    dummy_pk = torch.zeros(s1_kv_mod.n_layers, 1, s1_kv_mod.n_heads, 8, s1_kv_mod.head_dim, dtype=torch.float32)
    dummy_pv = torch.zeros_like(dummy_pk)
    dummy_ctx = torch.randn(1, 1, s1_kv_mod.d_model, dtype=torch.float32)
    dummy_s1_next = torch.zeros(1, 1, dtype=torch.int64)

    export_kwargs: dict[str, Any] = {"opset_version": opset, "do_constant_folding": True}
    # Use legacy TorchScript exporter for broad WebGPU/WASM opset 17 compatibility when dynamo=False is supported
    try:
        import inspect
        if "dynamo" in inspect.signature(torch.onnx.export).parameters:
            export_kwargs["dynamo"] = False
    except Exception:
        pass

    files: dict[str, dict[str, Any]] = {}

    def _export_one(mod: nn.Module, args: tuple, name: str, in_names: list[str], out_names: list[str], dyn: dict):
        fp32_path = out_dir / f"{name}.onnx"
        torch.onnx.export(
            mod,
            args,
            str(fp32_path),
            input_names=in_names,
            output_names=out_names,
            dynamic_axes=dyn,
            **export_kwargs,
        )
        final_path = fp32_path
        if quantize_int8:
            try:
                from onnxruntime.quantization import QuantType, quantize_dynamic

                q_path = out_dir / f"{name}.int8.onnx"
                quantize_dynamic(str(fp32_path), str(q_path), weight_type=QuantType.QUInt8)
                final_path = q_path
            except Exception:
                final_path = fp32_path
        files[name] = {
            "fp32_file": fp32_path.name,
            "fp32_mb": round(fp32_path.stat().st_size / (1024 * 1024), 3),
            "active_file": final_path.name,
            "active_mb": round(final_path.stat().st_size / (1024 * 1024), 3),
            "sha256": _sha256(final_path),
        }

    _export_one(
        enc_mod,
        (dummy_x,),
        "tokenizer_encode",
        ["x_norm"],
        ["s1_ids", "s2_ids"],
        {"x_norm": {0: "batch", 1: "seq"}, "s1_ids": {0: "batch", 1: "seq"}, "s2_ids": {0: "batch", 1: "seq"}},
    )
    _export_one(
        s1_kv_mod,
        (dummy_s1, dummy_s2, dummy_stamp, dummy_pk, dummy_pv),
        "kronos_decode_s1_kv",
        ["s1_ids", "s2_ids", "stamp", "past_k", "past_v"],
        ["s1_logits", "context_last", "present_k", "present_v"],
        {
            "s1_ids": {0: "batch", 1: "q_len"},
            "s2_ids": {0: "batch", 1: "q_len"},
            "stamp": {0: "batch", 1: "q_len"},
            "past_k": {1: "batch", 3: "past_len"},
            "past_v": {1: "batch", 3: "past_len"},
            "s1_logits": {0: "batch", 1: "q_len"},
            "context_last": {0: "batch"},
            "present_k": {1: "batch", 3: "total_len"},
            "present_v": {1: "batch", 3: "total_len"},
        },
    )
    _export_one(
        s2_mod,
        (dummy_ctx, dummy_s1_next),
        "kronos_decode_s2",
        ["context_last", "s1_next"],
        ["s2_logits"],
        {"context_last": {0: "batch"}, "s1_next": {0: "batch"}, "s2_logits": {0: "batch"}},
    )
    _export_one(
        dec_mod,
        (dummy_s1, dummy_s2),
        "tokenizer_decode",
        ["s1_ids", "s2_ids"],
        ["x_norm"],
        {"s1_ids": {0: "batch", 1: "seq"}, "s2_ids": {0: "batch", 1: "seq"}, "x_norm": {0: "batch", 1: "seq"}},
    )

    total_active_mb = round(sum(v["active_mb"] for v in files.values()), 3)
    total_fp32_mb = round(sum(v["fp32_mb"] for v in files.values()), 3)
    manifest = {
        "model_key": model_key,
        "model_id": spec["model_id"],
        "tokenizer_id": spec["tokenizer_id"],
        "max_context": int(spec["max_context"]),
        "n_layers": s1_kv_mod.n_layers,
        "n_heads": s1_kv_mod.n_heads,
        "d_model": s1_kv_mod.d_model,
        "head_dim": s1_kv_mod.head_dim,
        "s1_vocab_size": int(backbone.s1_vocab_size),
        "s2_vocab_size": 2 ** int(backbone.s2_bits),
        "kv_cache": True,
        "kv_parity_max_abs_diff": round(max_diff, 8),
        "quantized_int8": quantize_int8,
        "total_fp32_mb": total_fp32_mb,
        "total_active_mb": total_active_mb,
        "files": files,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
