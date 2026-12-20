"""Pinned Model2Vec weights and a small, offline text-similarity runtime."""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
from functools import lru_cache
from itertools import islice
import json
import math
import mmap
from pathlib import Path
import struct
import sys
import unicodedata


MODEL_ASSET_DIR = "models/interest-model2vec"
MODEL_FILES = {
    "model.safetensors": (10765400, "219ee3b05001236fd533ac80d392b5fb1e24fbca1f3af513723b97ff89cc8bd8"),
    "tokenizer.json": (435066, "fb76c4de11718af89987af8263ebd7254cc1fc1da6db3b21e9dcb4cc5bf47dc9"),
}
_VECTOR = struct.Struct("<256e")
_COUNT = 21026


def verify_model(open_file):
    """Validate the pinned release in a source tree, a packaged app.zip or a local cache."""
    for name, (_, expected) in MODEL_FILES.items():
        with open_file(name) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Invalid bundled recommendation model: " + name)


def _model_directory(root, *, verify=False):
    # A signed hot slot owns its assets. The APK location also works when an
    # older overlay omitted these files. Older installations may have a verified download.
    import jimi_update_boot
    locations = [Path(jimi_update_boot.asset_path(MODEL_ASSET_DIR)),
                 Path(jimi_update_boot.__file__).resolve().parent / "assets" / MODEL_ASSET_DIR]
    if root is not None:
        locations.append(Path(root) / MODEL_ASSET_DIR)
    for directory in dict.fromkeys(locations):
        try:
            stamps = []
            for name, (length, _) in MODEL_FILES.items():
                info = (directory / name).stat()
                if info.st_size != length:
                    break
                stamps.append((info.st_ino, info.st_mtime_ns))
            else:
                if verify and not _verify_for_scoring(directory, tuple(stamps)):
                    continue
                return directory
        except OSError:
            continue
    return None


def model_ready(root):
    return _model_directory(root) is not None


@lru_cache(maxsize=4)
def _verify_for_scoring(directory, timestamps):
    # Called on the inference worker. The inexpensive cache key notices file
    # replacement without hashing 11 MB on every search-page paint.
    try:
        verify_model(lambda name: (directory / name).open("rb"))
        return True
    except (OSError, ValueError):
        return False


def _pieces(text, vocab):
    # The pinned tokenizer is lowercased BERT WordPiece. Segment Han
    # characters individually before applying the longest-match word pieces.
    tokens, pending = [], []
    for character in unicodedata.normalize("NFD", text[:240].lower()):
        category = unicodedata.category(character)
        if category == "Mn":
            continue
        if character.isspace() or category.startswith("C"):
            if pending:
                tokens.append("".join(pending))
                pending.clear()
            continue
        value = ord(character)
        cjk = 0x3400 <= value <= 0x9FFF or 0x20000 <= value <= 0x2FA1F or 0xF900 <= value <= 0xFAFF
        if cjk or category.startswith("P") or 33 <= value <= 47 or 58 <= value <= 64 or 91 <= value <= 96 or 123 <= value <= 126:
            if pending:
                tokens.append("".join(pending))
                pending.clear()
            tokens.append(character)
        else:
            pending.append(character)
    if pending:
        tokens.append("".join(pending))
    ids = []
    for word in tokens[:64]:
        if len(word) > 100:
            continue
        offset, pieces = 0, []
        while offset < len(word):
            for end in range(len(word), offset, -1):
                piece = ("##" if offset else "") + word[offset:end]
                token = vocab.get(piece)
                if type(token) is int and 0 <= token < _COUNT:
                    pieces.append(token)
                    offset = end
                    break
            else:
                pieces = []
                break
        ids.extend(pieces)
    return ids[:64]


def _vector(data, start, ids):
    values = [0.0] * 256
    for token in ids:
        row = _VECTOR.unpack_from(data, start + _VECTOR.size * token)
        for i, weight in enumerate(row):
            values[i] += weight
    norm = math.sqrt(sum(weight * weight for weight in values))
    return [weight / norm for weight in values] if norm and math.isfinite(norm) else ()


@lru_cache(maxsize=1)
def _verified_vocab(directory):
    # The loader has checked both asset digests. The pinned tokenizer
    # is identical across accounts and contains no user vocabulary.
    with (directory / "tokenizer.json").open("rb") as file:
        vocab = json.loads(file.read(MODEL_FILES["tokenizer.json"][0]))["model"]["vocab"]
    if not isinstance(vocab, dict) or len(vocab) != _COUNT:
        raise ValueError("Invalid model vocabulary")
    return vocab


@contextmanager
def _embeddings(directory):
    vocab = _verified_vocab(directory)
    with (directory / "model.safetensors").open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        length, = struct.unpack_from("<Q", data)
        if not 0 < length <= 4096:
            raise ValueError("Invalid embedding header length")
        start = 8 + length
        header = json.loads(data[8:start]).get("embeddings")
        if (header != {"dtype": "F16", "shape": [_COUNT, 256], "data_offsets": [0, _COUNT * _VECTOR.size]}
                or len(data) != start + _COUNT * _VECTOR.size):
            raise ValueError("Invalid embedding matrix")
        yield lambda text: _vector(data, start, _pieces(text, vocab))


def _cosine(left, right):
    return max(-1.0, min(1.0, sum(a * b for a, b in zip(left, right))))


def score_texts(root, context, candidates):
    # 排序只接收有限个候选；上游先保证每个主题有代表项，再用余量放同题变体。
    # 空字典表示这轮没有可用的语义加分，调用者仍能用行为分排序。
    directory = _model_directory(root, verify=True)
    if directory is None:
        return {}
    try:
        with _embeddings(directory) as encode:
            query = encode(context)
            if not query:
                return {}
            return {text: _cosine(query, encode(text)) for text in candidates[:48]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error):
        return {}


@lru_cache(maxsize=2)
def _public_prototypes(directory, anchors):
    # Anchors describe fixed recommendation topics shipped by JIMI. User
    # evidence is encoded separately and must never be passed to this cache.
    with _embeddings(directory) as encode:
        return tuple((key, vector) for key, description in anchors if (vector := encode(description)))


def portrait_affinities(root, evidence, anchors):
    """Cosines between a personal weighted centroid and public Chinese topic prototypes.

    Both inputs are bounded. The evidence comes from the caller's current
    account and grants. Scores describe semantic similarity, not probabilities.
    """
    if not isinstance(evidence, (tuple, list)) or not isinstance(anchors, dict):
        return {}
    weighted = []
    for row in evidence[:96]:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            continue
        text, weight = row
        if (isinstance(text, str) and text[:240].strip() and type(weight) in (float, int)
                and 0 < weight <= sys.float_info.max):
            weighted.append((text[:240], weight))
    public = tuple((key, description[:240]) for key, description in islice(anchors.items(), 96)
                   if isinstance(key, str) and 0 < len(key) <= 96
                   and isinstance(description, str) and description[:240].strip())
    if not weighted or not public or (directory := _model_directory(root, verify=True)) is None:
        return {}
    try:
        with _embeddings(directory) as encode:
            # Length-normalize each row before mixing so verbose titles cannot
            # drown out repeated use of another app or deliberate interactions.
            centre = [0.0] * 256
            scale = 0.0
            for text, weight in weighted:
                row = encode(text)
                if not row:
                    continue
                if weight > scale:
                    centre = [value * (scale / weight) for value in centre]
                    scale = weight
                strength = weight / scale
                for index, value in enumerate(row):
                    centre[index] += strength * value
        length = math.hypot(*centre)
        if not length:
            return {}
        centre = [value / length for value in centre]
        return {key: _cosine(centre, vector) for key, vector in _public_prototypes(directory, public)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error):
        return {}
