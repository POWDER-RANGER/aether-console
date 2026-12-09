"""Official NitroGen in-process smoke test. No input, capture, network listener or recording."""

import argparse
import hashlib
import json
import os
import statistics
import time
from pathlib import Path
from unittest.mock import patch

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import numpy as np
import torch
from nitrogen.inference_session import InferenceSession
from PIL import Image, ImageDraw

SHA = "a266f5fb9c7dbdcdf97216558d2d82075a9a994b824cda69afa9fd3280260a81"


def fixture(angle):
    im = Image.new("RGB", (256, 256), (42, 51, 72))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 126, 256, 255), fill=(113, 126, 120))
    d.polygon(((int(128 + angle * 18), 126), (5, 255), (250, 255)), fill=(74, 80, 83))
    d.line((128 + angle * 18, 128, 127, 253), fill=(231, 211, 97), width=2)
    d.ellipse((104, 180, 152, 228), fill=(170, 93, 60))
    d.rectangle((112 + angle * 10, 95, 144 + angle * 10, 126), fill=(235, 183, 64))
    return im


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("report", type=Path)
    a = p.parse_args()
    with a.weights.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    if sha != SHA:
        raise RuntimeError("Official checkpoint checksum mismatch")
    checked = torch.serialization.get_unsafe_globals_in_checkpoint(a.weights)
    if checked:
        raise RuntimeError(f"Checkpoint requires disallowed pickle globals: {checked}")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA not available")
    original = torch.load

    def load_only(file, *args, **kwargs):
        if not isinstance(file, (str, Path)) or Path(file).resolve() != a.weights.resolve():
            raise RuntimeError("Unexpected torch checkpoint path")
        kwargs.update(weights_only=True, mmap=True)
        return original(file, *args, **kwargs)

    torch.manual_seed(611)
    torch.cuda.reset_peak_memory_stats()
    t = time.perf_counter()
    with patch("torch.load", side_effect=load_only), patch("builtins.input", return_value=""):
        s = InferenceSession.from_ckpt(str(a.weights), context_length=1)
    loading = (time.perf_counter() - t) * 1000
    out = []
    cases = [0, -2, 0, 2, -2, 2]
    with torch.inference_mode():
        for i, angle in enumerate(cases):
            img = fixture(angle)
            s.reset()
            t = time.perf_counter()
            result = s.predict(img)
            elapsed = (time.perf_counter() - t) * 1000
            summaries = {}
            for key in ("buttons", "j_left", "j_right"):
                arr = np.asarray(result[key])
                assert arr.size > 0 and np.isfinite(arr).all(), key
                summaries[key] = {"shape": arr.shape, "first": arr[0].tolist()}
            out.append({"case": i, "view": angle, "elapsed_ms": elapsed, "output": summaries})
    warm = [o["elapsed_ms"] for o in out[1:]]
    report = {
        "checkpoint_sha256": sha,
        "gpu": torch.cuda.get_device_name(0),
        "load_ms": loading,
        "warm_median_ms": statistics.median(warm),
        "warm_max_ms": max(warm),
        "peak_torch_allocated_mib": torch.cuda.max_memory_allocated() / 1048576,
        "results": out,
    }
    a.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}))


if __name__ == "__main__":
    main()
