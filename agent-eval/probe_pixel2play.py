"""Pixel2Play checkpoint/vision-only smoke on the MSI, not policy or gameplay."""

import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np
import torch
from probe_nitrogen import fixture
from torch import nn
from torchvision.models import efficientnet_b0

SHA = "2a3b43121144ca2d9c2b8aa605e313184c98ac5ef6d2c3b530c2d353d886c5bc"


class Vision(nn.Module):
    # Pinned 150M config uses 192x192 and one 1024-dimensional vision token.
    def __init__(self):
        super().__init__()
        self.efficientnet_preprocess = efficientnet_b0(weights=None, dropout=0.2).features[:6]
        self.mlp = nn.Sequential(nn.Linear(112 * 12 * 12, 1024), nn.LayerNorm(1024))

    def forward(self, x):
        return self.mlp(self.efficientnet_preprocess(x).flatten(1))


def main(checkpoint, output):
    with checkpoint.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    if sha != SHA:
        raise RuntimeError("Checkpoint hash did not match")
    if torch.serialization.get_unsafe_globals_in_checkpoint(checkpoint):
        raise RuntimeError("Refusing unexpected pickle globals")
    checkpoint_dict = torch.load(checkpoint, map_location="cpu", weights_only=True, mmap=True)
    state = checkpoint_dict["state_dict"]
    layers = {k.removeprefix("image_tokenizer."): v for k, v in state.items() if k.startswith("image_tokenizer.")}
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    net = Vision()
    net.load_state_dict(layers, strict=True)
    net = net.to(dev).eval()

    def sync():
        if dev == "cuda":
            torch.cuda.synchronize()

    result = []
    same = []
    with torch.inference_mode():
        for angle in [0, -2, 0, 2, -2, 2]:
            # Synthetic input only; no game capture or policy.
            x = (
                torch.from_numpy(np.array(fixture(angle).resize((192, 192)))).permute(2, 0, 1)[None].float().to(dev)
                / 255.0
            )
            sync()
            t = time.perf_counter()
            y = net(x)
            sync()
            ms = (time.perf_counter() - t) * 1000
            assert y.shape == (1, 1024) and torch.isfinite(y).all()
            same.append(y.cpu())
            result.append({"angle": angle, "vision_ms": ms, "shape": list(y.shape), "norm": float(y.norm())})
    assert torch.equal(same[0], same[2])
    assert not torch.equal(same[0], same[1])
    report = dict(
        scope="vision encoder only, no policy or live input",
        checkpoint_sha256=sha,
        device=dev,
        checkpoint_state_tensors=len(state),
        strict_vision_tensors=len(layers),
        warm_median_ms=statistics.median(x["vision_ms"] for x in result[1:]),
        distinct_input_delta_l2=float((same[0] - same[1]).norm()),
        frames=result,
    )
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
