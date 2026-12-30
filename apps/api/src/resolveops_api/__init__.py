"""ResolveOps AI API."""

import os

# ONNX Runtime sends usage events to Microsoft unless this is set before it is imported.
# It is here because every part of the application imports this package first.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"
