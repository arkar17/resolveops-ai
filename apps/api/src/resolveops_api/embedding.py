"""Turn text into vectors with the pinned local model. No text leaves this computer."""

import json
import os
from collections.abc import Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime
from tokenizers import Padding, Tokenizer, Truncation

from resolveops_api.fetch_model import matches

MANIFEST: dict[str, Any] = json.loads(
    (files("resolveops_api") / "embedding_model.json").read_text()
)
MODEL_NAME = f"{MANIFEST['repository']}@{MANIFEST['revision']}"
DIMENSIONS = 384
MAX_TOKENS = 512
# From the model card: only queries get this instruction, passages never do.
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
BATCH = 16


class ModelUnavailable(Exception):
    """The model files are missing or are not the pinned ones."""


class Embedder:
    def __init__(self, directory: Path) -> None:
        for name, expected in MANIFEST["files"].items():
            if not matches(directory / name, expected):
                raise ModelUnavailable(f"{name} is missing or does not match its recorded hash")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        self._session = onnxruntime.InferenceSession(
            directory / "model.onnx", options, providers=["CPUExecutionProvider"]
        )
        self._tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json")).compile()

    def query(self, text: str) -> list[float]:
        return self._embed([QUERY_INSTRUCTION + text])[0]

    def passages(self, texts: Sequence[str]) -> tuple[list[list[float]], int]:
        """Return the vectors, and how many texts were longer than the model can read."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            vectors += self._embed(texts[start : start + BATCH])
        full = self._tokenizer.encode_batch(texts, truncation=None, padding=None)
        return vectors, sum(len(e) > MAX_TOKENS for e in full)

    def _embed(self, texts: Sequence[str]) -> list[list[float]]:
        encoded = self._tokenizer.encode_batch(
            texts, truncation=Truncation(MAX_TOKENS), padding=Padding()
        )
        inputs = {
            "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
            "token_type_ids": np.array([e.type_ids for e in encoded], dtype=np.int64),
        }
        hidden: Any = self._session.run(None, inputs)[0]
        first = hidden[:, 0]  # The model card specifies the first token as the text's vector.
        vectors = first / np.linalg.norm(first, axis=1, keepdims=True)
        result: list[list[float]] = vectors.tolist()
        return result
