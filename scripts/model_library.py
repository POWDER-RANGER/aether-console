"""Every GGUF chat model on this PC, found by reading folders. Nothing is copied, changed or downloaded.

LM Studio keeps plain .gguf files. Ollama keeps the same format under a hash, named by a small manifest, so its models
load here without Ollama running. AETHER_MODEL_DIRS adds folders (separated by ;).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

APP = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AetherGameCompanion"
OLLAMA_MODEL = "application/vnd.ollama.image.model"
OLLAMA_PROJECTOR = "application/vnd.ollama.image.projector"


@dataclass(frozen=True)
class Model:
    id: str  # stable for a given file, so a saved choice survives a restart
    name: str
    path: Path
    mmproj: Path | None
    size: int
    source: str

    def public(self):
        return {"id": self.id, "name": self.name, "size": self.size, "source": self.source, "vision": bool(self.mmproj)}


def _id(path):
    return hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()[:16]


def is_gguf(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"GGUF"
    except OSError:
        return False


def _is_embedding(name):
    return "embed" in name.casefold()


def folder_models(folder, source):
    """A projector (mmproj-*.gguf) belongs to the models beside it; it is not a model by itself."""
    found = []
    for path in sorted(Path(folder).rglob("*.gguf")):
        name = path.stem
        if name.casefold().startswith("mmproj") or _is_embedding(name) or not is_gguf(path):
            continue
        part = name.rsplit("-of-", 1)
        if len(part) == 2 and part[1].isdigit() and not part[0].endswith("-00001"):
            continue  # a split model is opened by its first part
        projector = next(iter(sorted(path.parent.glob("mmproj*.gguf"))), None)
        found.append(Model(_id(path), name, path, projector, path.stat().st_size, source))
    return found


def ollama_models(root):
    found = []
    manifests = Path(root) / "manifests"
    if not manifests.is_dir():
        return found
    for path in sorted(p for p in manifests.rglob("*") if p.is_file()):
        try:
            layers = json.loads(path.read_text(encoding="utf-8")).get("layers", [])
            blobs = {x["mediaType"]: Path(root) / "blobs" / x["digest"].replace(":", "-") for x in layers}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        model, projector = blobs.get(OLLAMA_MODEL), blobs.get(OLLAMA_PROJECTOR)
        parts = path.relative_to(manifests).parts
        name = f"{'/'.join(parts[1:-1]).removeprefix('library/')}:{parts[-1]}"
        if not model or _is_embedding(name) or not is_gguf(model):
            continue
        projector = projector if projector and is_gguf(projector) else None
        found.append(Model(_id(model), name, model, projector, model.stat().st_size, "Ollama files"))
    return found


def discover(home=None, extra=None):
    """All models, smallest first, one entry per file."""
    home = Path(home or Path.home())
    extra = os.environ.get("AETHER_MODEL_DIRS", "") if extra is None else extra
    models = folder_models(APP / "models", "Æther") if home == Path.home() else []
    for folder in filter(None, extra.split(";")):
        models += folder_models(folder, "Added folder")
    models += folder_models(home / ".lmstudio" / "models", "LM Studio files")
    models += ollama_models(home / ".ollama" / "models")
    unique = {}
    for model in models:
        unique.setdefault(model.id, model)
    return tuple(sorted(unique.values(), key=lambda m: (m.size, m.name)))
