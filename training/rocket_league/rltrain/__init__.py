"""Train a Rocket League bot in simulation, on rewards you set, for offline play."""

import os

# Many simulator processes run side by side; one maths thread each keeps them out of each other's way.
# Must be set before numpy loads. PyTorch's own threads are not affected.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__version__ = "0.1.0"
