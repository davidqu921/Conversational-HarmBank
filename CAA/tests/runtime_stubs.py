"""Lightweight runtime substitutes for CPU-only tests."""
import contextlib
import sys
import types


# Keep structural tests runnable in lightweight environments without the live
# CUDA/Transformers stack used on the experiment host.
if "torch" not in sys.modules:
    torch = types.ModuleType("torch")
    torch.device = object
    torch.inference_mode = contextlib.nullcontext
    torch.cuda = types.SimpleNamespace(
        is_available=lambda: False,
        empty_cache=lambda: None,
        memory_allocated=lambda: 0,
        memory_reserved=lambda: 0,
        device_count=lambda: 0,
    )
    torch.version = types.SimpleNamespace(cuda=None)
    torch.__version__ = "test-stub"
    sys.modules["torch"] = torch

if "transformers" not in sys.modules:
    transformers = types.ModuleType("transformers")
    transformers.AutoModelForCausalLM = object
    transformers.AutoTokenizer = object
    sys.modules["transformers"] = transformers

if "rich" not in sys.modules:
    rich = types.ModuleType("rich")
    rich_progress = types.ModuleType("rich.progress")
    rich_progress.track = lambda iterable, **_: iterable
    rich.progress = rich_progress
    sys.modules["rich"] = rich
    sys.modules["rich.progress"] = rich_progress
