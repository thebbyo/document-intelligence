"""ONNX Runtime with its usage reporting switched off. Import it from here, before any model is loaded."""

import os

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

import onnxruntime  # noqa: E402

onnxruntime.disable_telemetry_events()
