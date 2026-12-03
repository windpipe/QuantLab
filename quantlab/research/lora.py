"""Lightweight pure-PyTorch LoRA & scale-aware Projection Head for KronosPatternEncoder."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Sequence

import torch
import torch.nn as nn
import torch.nn.functional as F
from safetensors.torch import load_file, save_file

DEFAULT_LORA_TARGETS = ("q_proj", "k_proj", "v_proj", "out_proj")


class LoRALinear(nn.Module):
    """Wraps a frozen nn.Linear with trainable low-rank adaptation matrices."""

    def __init__(self, base: nn.Linear, r: int = 16, alpha: float = 32.0, dropout: float = 0.05):
        super().__init__()
        self.base = base
        for p in self.base.parameters():
            p.requires_grad = False
        self.r = r
        self.alpha = alpha
        self.scale = alpha / float(r)
        self.drop = nn.Dropout(dropout) if dropout > 0 else nn.Identity()
        self.lora_A = nn.Parameter(torch.empty((r, base.in_features), dtype=base.weight.dtype, device=base.weight.device))
        self.lora_B = nn.Parameter(torch.zeros((base.out_features, r), dtype=base.weight.dtype, device=base.weight.device))
        nn.init.kaiming_uniform_(self.lora_A, a=math.sqrt(5))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        base_out = self.base(x)
        delta = F.linear(F.linear(self.drop(x), self.lora_A), self.lora_B) * self.scale
        return base_out + delta


class PatternProjectionHead(nn.Module):
    """Scale-aware pooling + projection head mapping Kronos hidden states (B, W, d_model) -> unit (B, dim)."""

    def __init__(self, d_model: int = 512, dim: int = 256):
        super().__init__()
        self.d_model = d_model
        self.dim = dim
        self.short_proj = nn.Sequential(
            nn.Linear(d_model * 2, d_model),
            nn.LayerNorm(d_model),
            nn.GELU(),
            nn.Linear(d_model, dim),
        )
        self.chart_proj = nn.Sequential(
            nn.Linear(d_model * 2, d_model),
            nn.LayerNorm(d_model),
            nn.GELU(),
            nn.Linear(d_model, dim),
        )

    def forward(self, hidden: torch.Tensor, scale: str) -> torch.Tensor:
        # hidden: (B, W, d_model)
        w = hidden.size(1)
        ctx_mean = hidden.mean(dim=1)
        if scale == "short":
            if w >= 3:
                recent = hidden[:, -3, :] * 0.15 + hidden[:, -2, :] * 0.25 + hidden[:, -1, :] * 0.60
            else:
                recent = hidden[:, -1, :]
            feat = torch.cat([recent, ctx_mean], dim=-1)
            out = self.short_proj(feat)
        else:
            tail_mean = hidden[:, max(0, w // 2) :, :].mean(dim=1)
            feat = torch.cat([ctx_mean, tail_mean], dim=-1)
            out = self.chart_proj(feat)
        return F.normalize(out, p=2, dim=-1)


def inject_kronos_lora(
    backbone: nn.Module,
    target_names: Sequence[str] = DEFAULT_LORA_TARGETS,
    r: int = 16,
    alpha: float = 32.0,
    dropout: float = 0.05,
) -> list[str]:
    """Freeze backbone and replace matching nn.Linear layers inside transformer blocks with LoRALinear."""
    for p in backbone.parameters():
        p.requires_grad = False
    replaced: list[str] = []
    targets = set(target_names)
    for parent_name, parent in list(backbone.named_modules()):
        for child_name, child in list(parent.named_children()):
            if child_name in targets and isinstance(child, nn.Linear):
                setattr(parent, child_name, LoRALinear(child, r=r, alpha=alpha, dropout=dropout))
                replaced.append(f"{parent_name}.{child_name}" if parent_name else child_name)
    return replaced


def collect_adapter_state(backbone: nn.Module, proj_head: PatternProjectionHead) -> dict[str, torch.Tensor]:
    state: dict[str, torch.Tensor] = {}
    for name, param in backbone.named_parameters():
        if "lora_A" in name or "lora_B" in name:
            state[f"backbone.{name}"] = param.detach().cpu().contiguous()
    for name, tensor in proj_head.state_dict().items():
        state[f"proj.{name}"] = tensor.detach().cpu().contiguous()
    return state


def save_lora_bundle(
    folder: Path,
    backbone: nn.Module,
    proj_head: PatternProjectionHead,
    lora_config: dict[str, Any],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    weights_path = folder / "adapter_model.safetensors"
    state = collect_adapter_state(backbone, proj_head)
    save_file(state, str(weights_path))

    cfg_path = folder / "adapter_config.json"
    cfg_path.write_text(json.dumps(lora_config, indent=2), encoding="utf-8")

    manifest = dict(manifest)
    manifest["sha256"] = {
        "adapter_model.safetensors": hashlib.sha256(weights_path.read_bytes()).hexdigest(),
        "adapter_config.json": hashlib.sha256(cfg_path.read_bytes()).hexdigest(),
    }
    (folder / "model_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load_lora_bundle(
    folder: Path,
    backbone: nn.Module,
    device: str = "cpu",
) -> tuple[PatternProjectionHead, dict[str, Any]]:
    folder = Path(folder)
    cfg = json.loads((folder / "adapter_config.json").read_text(encoding="utf-8"))
    manifest_path = folder / "model_manifest.json"
    weights_path = folder / "adapter_model.safetensors"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected = manifest.get("sha256", {}).get("adapter_model.safetensors")
        if expected and hashlib.sha256(weights_path.read_bytes()).hexdigest() != expected:
            raise ValueError("LoRA adapter checksum mismatch")

    inject_kronos_lora(
        backbone,
        target_names=cfg.get("target_names", DEFAULT_LORA_TARGETS),
        r=int(cfg["r"]),
        alpha=float(cfg["alpha"]),
        dropout=0.0,
    )
    proj_head = PatternProjectionHead(d_model=int(cfg["d_model"]), dim=int(cfg["dim"])).to(device).eval()

    state = load_file(str(weights_path), device=device)
    backbone_params = dict(backbone.named_parameters())
    proj_state = {}
    for k, v in state.items():
        if k.startswith("backbone."):
            pname = k[len("backbone.") :]
            if pname in backbone_params:
                backbone_params[pname].data.copy_(v)
        elif k.startswith("proj."):
            proj_state[k[len("proj.") :]] = v
    proj_head.load_state_dict(proj_state)
    backbone.to(device).eval()
    return proj_head, cfg
