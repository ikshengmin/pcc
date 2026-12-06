"""llama2.c checkpoints and the binary32 oracle of the model they store (M5, E3).

A checkpoint has llama2.c's layout, the one ``read_checkpoint`` in its
``run.c`` reads: seven little-endian int32 header words (``dim``,
``hidden_dim``, ``n_layers``, ``n_heads``, ``n_kv_heads``, ``vocab_size``,
``seq_len``), then little-endian binary32 tensors in the order of
``weight_layout``. A negative ``vocab_size`` means the classifier has its own
weights after the rotary tables; otherwise it shares the token embedding.

The two rotary tables (``freq_cis_real`` and ``freq_cis_imag``, one row of
``head_size / 2`` values per position) are the host tables a kernel reads, so
no kernel computes a cosine or a sine. ``run.c`` skips them and computes the
rotation itself; this oracle, like the kernels, reads them from the file.
``rope_tables`` gives the values ``synthetic_checkpoint`` stores: the cosine
and sine of ``pos * 10000 ** (-2 j / head_size)``, computed in binary64 and
rounded once to binary32.

The oracle runs the model as the kernels do, and every operation rounds once
to binary32, in the order written here (``run.c``'s order, with no fused
multiply-add):

- a matrix-vector product accumulates each row from 0.0, column by column:
  ``acc = acc + w[i * n + j] * x[j]``;
- RMSNorm: ``ss`` accumulates ``x[j] * x[j]`` from 0.0, then
  ``ss = ss / dim``, ``ss = ss + 1e-5``, ``ss = 1.0 / math.sqrt(ss)`` and
  ``out[j] = w[j] * (ss * x[j])``;
- the rotation of the pair ``(v0, v1)`` at even ``i`` of q (and of k while
  ``i < kv_dim``), with ``c`` and ``s`` from the tables at row ``pos`` and
  column ``(i % head_size) / 2``: ``v0 * c - v1 * s`` and ``v0 * s + v1 * c``;
- attention: for head ``h`` and key head ``h // (n_heads / n_kv_heads)``, a
  score accumulates ``q[i] * k[i]`` from 0.0 and is divided by
  ``math.sqrt(head_size)``; the softmax takes the first largest score, then
  ``e = math.exp(score - largest)``, sums the ``e`` from 0.0 in position
  order and divides each by the sum; each output element accumulates
  ``a[t] * v[t]`` from 0.0 in position order;
- the residual adds ``x[i] + y[i]``;
- SwiGLU: ``v = v * (1.0 / (1.0 + math.exp(-v)))``, then ``v = v * g``;
- greedy decoding takes the first index of the largest logit.

``math.sqrt`` is the correctly rounded square root and ``math.exp`` the fixed
sequence of ``pcc/kernel_ir/binary32.py``, as in a ``@gpu.kernel``. An
operation for which a kernel raises raises the same exception here (a
negative pre-activation below about -88.7 makes ``math.exp(-v)`` overflow).
"""

from __future__ import annotations

import math
import random
import struct

from pcc.kernel_ir.binary32 import exp_f32, f32, sqrt_f32

HEADER_WORDS = 7
HEADER_BYTES = HEADER_WORDS * 4
FLOAT_BYTES = 4
BOS = 1
"""Token 1 begins a sequence; llama2.c's generation stops when it is next."""
RMS_EPS = f32(1e-5)
ROPE_THETA = 10000.0
SYNTHETIC_SEED = 20261206
"""The seed of the E3 model's weights."""


class Config:
    """The seven header words and the sizes derived from them."""

    def __init__(
        self, dim: int, hidden_dim: int, n_layers: int, n_heads: int,
        n_kv_heads: int, vocab_size: int, seq_len: int, shared_classifier: bool = True,
    ) -> None:
        for name, value in (
            ("dim", dim), ("hidden_dim", hidden_dim), ("n_layers", n_layers),
            ("n_heads", n_heads), ("n_kv_heads", n_kv_heads),
            ("vocab_size", vocab_size), ("seq_len", seq_len),
        ):
            if not isinstance(value, int) or value < 1 or value > 2**31 - 1:
                raise ValueError(f"llama2.c config: {name} must be from 1 to 2**31 - 1, not {value!r}")
        if dim % n_heads != 0:
            raise ValueError(f"llama2.c config: dim {dim} is not a multiple of n_heads {n_heads}")
        if n_heads % n_kv_heads != 0:
            raise ValueError(
                f"llama2.c config: n_heads {n_heads} is not a multiple of n_kv_heads {n_kv_heads}"
            )
        if (dim // n_heads) % 2 != 0:
            raise ValueError(f"llama2.c config: head size {dim // n_heads} is odd")
        self.dim = dim
        self.hidden_dim = hidden_dim
        self.n_layers = n_layers
        self.n_heads = n_heads
        self.n_kv_heads = n_kv_heads
        self.vocab_size = vocab_size
        self.seq_len = seq_len
        self.shared_classifier = shared_classifier
        self.head_size = dim // n_heads
        self.kv_dim = n_kv_heads * self.head_size
        self.kv_mul = n_heads // n_kv_heads

    def header(self) -> bytes:
        vocab = self.vocab_size if self.shared_classifier else -self.vocab_size
        return struct.pack(
            "<7i", self.dim, self.hidden_dim, self.n_layers, self.n_heads,
            self.n_kv_heads, vocab, self.seq_len,
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Config) and self.header() == other.header()

    def __repr__(self) -> str:
        return (
            f"Config(dim={self.dim}, hidden_dim={self.hidden_dim}, n_layers={self.n_layers}, "
            f"n_heads={self.n_heads}, n_kv_heads={self.n_kv_heads}, "
            f"vocab_size={self.vocab_size}, seq_len={self.seq_len}, "
            f"shared_classifier={self.shared_classifier})"
        )


def synthetic_config(shared_classifier: bool = False) -> Config:
    """The E3 model: two layers of width 48, six query heads sharing two key
    and value heads (head size 8), a hidden width of 128, 96 tokens and a
    context of 32 positions. Its classifier has its own weights: with random
    weights, a classifier shared with the embedding makes the model repeat
    its input token."""
    return Config(48, 128, 2, 6, 2, 96, 32, shared_classifier)


def parse_header(data) -> Config:
    """The config of a checkpoint from its first ``HEADER_BYTES`` bytes."""
    if len(data) < HEADER_BYTES:
        raise ValueError(
            f"llama2.c checkpoint: {len(data)} bytes is shorter than the {HEADER_BYTES}-byte header"
        )
    dim, hidden, layers, heads, kv_heads, vocab, seq_len = struct.unpack_from("<7i", data, 0)
    return Config(dim, hidden, layers, heads, kv_heads, abs(vocab), seq_len, vocab > 0)


def weight_layout(config: Config) -> list[tuple[str, int, int]]:
    """``(name, byte offset, element count)`` of each tensor, in file order.

    Layer tensors hold every layer, layer after layer; a matrix of ``d`` rows
    and ``n`` columns is row-major, ``w[i * n + j]``.
    """
    c = config
    layers = c.n_layers
    entries = [
        ("token_embedding_table", c.vocab_size * c.dim),
        ("rms_att_weight", layers * c.dim),
        ("wq", layers * c.dim * c.dim),
        ("wk", layers * c.dim * c.kv_dim),
        ("wv", layers * c.dim * c.kv_dim),
        ("wo", layers * c.dim * c.dim),
        ("rms_ffn_weight", layers * c.dim),
        ("w1", layers * c.hidden_dim * c.dim),
        ("w2", layers * c.dim * c.hidden_dim),
        ("w3", layers * c.hidden_dim * c.dim),
        ("rms_final_weight", c.dim),
        ("freq_cis_real", c.seq_len * (c.head_size // 2)),
        ("freq_cis_imag", c.seq_len * (c.head_size // 2)),
    ]
    if not c.shared_classifier:
        entries.append(("wcls", c.vocab_size * c.dim))
    layout = []
    offset = HEADER_BYTES
    for name, count in entries:
        layout.append((name, offset, count))
        offset += count * FLOAT_BYTES
    return layout


def checkpoint_bytes(config: Config) -> int:
    name, offset, count = weight_layout(config)[-1]
    return offset + count * FLOAT_BYTES


def rope_tables(config: Config) -> tuple[list[float], list[float]]:
    """The cosine and sine tables, ``seq_len`` rows of ``head_size / 2``."""
    half = config.head_size // 2
    cosines = []
    sines = []
    for pos in range(config.seq_len):
        for j in range(half):
            angle = pos * ROPE_THETA ** (-(2 * j) / config.head_size)
            cosines.append(f32(math.cos(angle)))
            sines.append(f32(math.sin(angle)))
    return cosines, sines


def synthetic_checkpoint(config: Config, seed: int) -> bytes:
    """A checkpoint of ``config`` whose weights come from ``random.Random(seed)``.

    A matrix with ``n`` columns is uniform in ``[-1/sqrt(n), 1/sqrt(n)]``, the
    embedding uniform in ``[-1, 1]`` and each RMSNorm weight uniform in
    ``[0.5, 1.5]``, all rounded to binary32; the rotary tables are
    ``rope_tables``.
    """
    generator = random.Random(seed)
    c = config
    columns = {
        "wq": c.dim, "wk": c.dim, "wv": c.dim, "wo": c.dim,
        "w1": c.dim, "w2": c.hidden_dim, "w3": c.dim, "wcls": c.dim,
    }
    cosines, sines = rope_tables(config)
    parts = [config.header()]
    for name, offset, count in weight_layout(config):
        if name == "freq_cis_real":
            values = cosines
        elif name == "freq_cis_imag":
            values = sines
        elif name.startswith("rms_"):
            values = [f32(generator.uniform(0.5, 1.5)) for _ in range(count)]
        elif name == "token_embedding_table":
            values = [f32(generator.uniform(-1.0, 1.0)) for _ in range(count)]
        else:
            bound = 1.0 / math.sqrt(columns[name])
            values = [f32(generator.uniform(-bound, bound)) for _ in range(count)]
        parts.append(struct.pack(f"<{count}f", *values))
    return b"".join(parts)


def read_checkpoint(data) -> tuple[Config, dict[str, tuple[float, ...]]]:
    """The config and every tensor of a checkpoint held in ``data``."""
    config = parse_header(data)
    size = checkpoint_bytes(config)
    if len(data) < size:
        raise ValueError(
            f"llama2.c checkpoint: {len(data)} bytes, but {config!r} needs {size}"
        )
    tensors = {}
    for name, offset, count in weight_layout(config):
        tensors[name] = struct.unpack_from(f"<{count}f", data, offset)
    if config.shared_classifier:
        tensors["wcls"] = tensors["token_embedding_table"]
    return config, tensors


def matmul(x, w, base: int, n: int, d: int) -> list[float]:
    """``d`` rows of ``n`` columns of ``w`` from ``base``, times ``x``."""
    out = [0.0] * d
    for i in range(d):
        row = base + i * n
        acc = 0.0
        for j in range(n):
            acc = f32(acc + f32(w[row + j] * x[j]))
        out[i] = acc
    return out


def rmsnorm(x, w, base: int) -> list[float]:
    size = len(x)
    ss = 0.0
    for value in x:
        ss = f32(ss + f32(value * value))
    ss = f32(ss / float(size))
    ss = f32(ss + RMS_EPS)
    ss = f32(1.0 / sqrt_f32(ss))
    return [f32(w[base + j] * f32(ss * x[j])) for j in range(size)]


def softmax(x) -> list[float]:
    largest = x[0]
    for value in x[1:]:
        if value > largest:
            largest = value
    exps = [exp_f32(f32(value - largest)) for value in x]
    total = 0.0
    for value in exps:
        total = f32(total + value)
    return [f32(value / total) for value in exps]


def argmax(logits) -> int:
    """The first index of the largest logit."""
    best = 0
    for index in range(1, len(logits)):
        if logits[index] > logits[best]:
            best = index
    return best


def _rotate(vec, i: int, c: float, s: float) -> None:
    v0 = vec[i]
    v1 = vec[i + 1]
    vec[i] = f32(f32(v0 * c) - f32(v1 * s))
    vec[i + 1] = f32(f32(v0 * s) + f32(v1 * c))


def rope(q, k, cosines, sines, pos: int, head_size: int) -> None:
    """Rotate ``q`` and ``k`` in place with the tables' row ``pos``."""
    half = head_size // 2
    for i in range(0, len(q), 2):
        column = pos * half + (i % head_size) // 2
        c = cosines[column]
        s = sines[column]
        _rotate(q, i, c, s)
        if i < len(k):
            _rotate(k, i, c, s)


def attention(q, keys, values, pos: int, config: Config) -> list[float]:
    """Every query head over the cached positions ``0`` to ``pos``."""
    hs = config.head_size
    kv_dim = config.kv_dim
    root = sqrt_f32(float(hs))
    out = [0.0] * config.dim
    for h in range(config.n_heads):
        qh = h * hs
        kvh = (h // config.kv_mul) * hs
        scores = []
        for t in range(pos + 1):
            kt = t * kv_dim + kvh
            score = 0.0
            for i in range(hs):
                score = f32(score + f32(q[qh + i] * keys[kt + i]))
            scores.append(f32(score / root))
        att = softmax(scores)
        for i in range(hs):
            acc = 0.0
            for t in range(pos + 1):
                acc = f32(acc + f32(att[t] * values[t * kv_dim + kvh + i]))
            out[qh + i] = acc
    return out


def swiglu(hb, hb2) -> list[float]:
    """``silu(hb[i]) * hb2[i]``, the gate written as llama2.c writes it."""
    out = []
    for i in range(len(hb)):
        value = hb[i]
        value = f32(value * f32(1.0 / f32(1.0 + exp_f32(-value))))
        out.append(f32(value * hb2[i]))
    return out


class Oracle:
    """The model of a checkpoint, run token by token with a KV cache."""

    def __init__(self, config: Config, tensors: dict[str, tuple[float, ...]]) -> None:
        self.config = config
        self.w = tensors
        cache = config.seq_len * config.kv_dim
        self.key_cache = [[0.0] * cache for _ in range(config.n_layers)]
        self.value_cache = [[0.0] * cache for _ in range(config.n_layers)]

    @classmethod
    def from_bytes(cls, data) -> "Oracle":
        config, tensors = read_checkpoint(data)
        return cls(config, tensors)

    def forward(self, token: int, pos: int) -> list[float]:
        """The logits after ``token`` at position ``pos``; positions before
        ``pos`` must have been run, in order."""
        c = self.config
        w = self.w
        if not 0 <= token < c.vocab_size:
            raise ValueError(
                f"llama2.c oracle: token {token} is outside the vocabulary of {c.vocab_size}"
            )
        if not 0 <= pos < c.seq_len:
            raise ValueError(
                f"llama2.c oracle: position {pos} is outside the context of {c.seq_len}"
            )
        dim, kv_dim, hidden = c.dim, c.kv_dim, c.hidden_dim
        x = list(w["token_embedding_table"][token * dim:(token + 1) * dim])
        for layer in range(c.n_layers):
            xb = rmsnorm(x, w["rms_att_weight"], layer * dim)
            q = matmul(xb, w["wq"], layer * dim * dim, dim, dim)
            k = matmul(xb, w["wk"], layer * kv_dim * dim, dim, kv_dim)
            v = matmul(xb, w["wv"], layer * kv_dim * dim, dim, kv_dim)
            rope(q, k, w["freq_cis_real"], w["freq_cis_imag"], pos, c.head_size)
            keys = self.key_cache[layer]
            values = self.value_cache[layer]
            keys[pos * kv_dim:(pos + 1) * kv_dim] = k
            values[pos * kv_dim:(pos + 1) * kv_dim] = v
            xb = attention(q, keys, values, pos, c)
            out = matmul(xb, w["wo"], layer * dim * dim, dim, dim)
            x = [f32(x[i] + out[i]) for i in range(dim)]
            xb = rmsnorm(x, w["rms_ffn_weight"], layer * dim)
            hb = matmul(xb, w["w1"], layer * hidden * dim, dim, hidden)
            hb2 = matmul(xb, w["w3"], layer * hidden * dim, dim, hidden)
            out = matmul(swiglu(hb, hb2), w["w2"], layer * dim * hidden, hidden, dim)
            x = [f32(x[i] + out[i]) for i in range(dim)]
        x = rmsnorm(x, w["rms_final_weight"], 0)
        return matmul(x, w["wcls"], 0, dim, c.vocab_size)

    def generate(self, prompt: list[int], steps: int) -> tuple[list[int], list[list[float]]]:
        """llama2.c's greedy generation: the prompt is fed token by token, then
        each next token is the argmax of the logits, for at most ``steps``
        positions or until the next token is ``BOS``. Returns the tokens
        produced after the prompt and the logits of every position run."""
        if not prompt:
            raise ValueError("llama2.c oracle: the prompt is empty")
        if steps > self.config.seq_len:
            raise ValueError(
                f"llama2.c oracle: {steps} steps exceed the context of {self.config.seq_len}"
            )
        produced = []
        rows = []
        token = prompt[0]
        pos = 0
        while pos < steps:
            logits = self.forward(token, pos)
            rows.append(logits)
            if pos < len(prompt) - 1:
                following = prompt[pos + 1]
            else:
                following = argmax(logits)
                produced.append(following)
            pos += 1
            if following == BOS:
                break
            token = following
        return produced, rows
