"""The local-model engine: a llama2.c model run by ``@gpu.kernel`` code (M5, E4).

``engine_open`` maps a checkpoint (``llama2c``) read-only with
``gpu.map_file`` and binds every weight tensor where it lies in the file,
with no copy. The activations and the KV cache are device tensors. One
position runs as a chain of kernel launches over them, and every operation
rounds to binary32 in the order ``llama2c_oracle`` documents, so the logits
equal the oracle's bit for bit. Each kernel has one thread per output
element; a sum a thread needs (RMSNorm, the softmax) runs in that thread in
index order. Only the logits are read back, for greedy decoding on the host.
The engine owner label is ``pcc-inprocess``: it runs in the process that
imports it.

The interface is L3's (docs/design/pcc-local-model-architecture.md):

- ``engine_open(model_path, record_logits=False)`` opens a checkpoint. The
  file's exceptions are ``open()``'s; a short or malformed file raises
  ``ValueError``.
- ``engine_limits(engine)`` reports the context window (the checkpoint's
  ``seq_len``), the largest output budget (one position less, for the
  prompt's first token) and one slot.
- ``engine_tokenize(engine, text)`` raises ``NoTokenizer``: a llama2.c
  checkpoint has no tokenizer, and E6 adds one.
- ``engine_prefill(engine, tokens, max_tokens)`` starts a sequence and runs
  the prompt. A prompt whose tokens and output budget exceed the window
  raises ``ContextExceeded`` before anything runs; the prompt is never
  truncated.
- ``engine_decode(engine, sampling="greedy")`` returns the next token, the
  first index of the largest logit, or None at the end: when that token is
  BOS, when ``max_tokens`` tokens have been returned, or after
  ``engine_cancel``. A returned token is run at the next call, so the last
  one is never run, as in llama2.c's generation.
- ``engine_cancel(engine)`` ends the current sequence; the engine stays open.
- ``engine_close(engine)`` releases the device tensors and the mapping. A
  later call other than ``engine_close`` raises ``ValueError``.

With ``record_logits``, the engine keeps the logits of every position it ran
in ``engine.rows``, as the little-endian binary32 bytes the device wrote.
"""

from __future__ import annotations

import math
import struct
from typing import Optional

from pcc import gpu
from pcc.local_model import llama2c

ENGINE_OWNER = "pcc-inprocess"


class ContextExceeded(ValueError):
    """A prompt that, with its output budget, does not fit the window."""

    def __init__(self, tokens: int, max_tokens: int, window: int) -> None:
        super().__init__(
            f"{tokens} prompt tokens and an output budget of {max_tokens} "
            f"exceed the context window of {window}"
        )
        self.tokens = tokens
        self.max_tokens = max_tokens
        self.window = window


class NoTokenizer(ValueError):
    """The model has no tokenizer."""


class Limits:
    """What the engine can hold: tokens in its window, tokens it may
    generate for a one-token prompt, and sequences at a time."""

    def __init__(self, context_window: int, output_budget: int, slots: int) -> None:
        self.context_window = context_window
        self.output_budget = output_budget
        self.slots = slots


@gpu.kernel
def _embed(table: gpu.ptr_f32, x: gpu.ptr_f32, row: gpu.u32):
    i = gpu.thread_id_x()
    x[i] = table[row + i]


@gpu.kernel
def _rmsnorm(x: gpu.ptr_f32, w: gpu.ptr_f32, out: gpu.ptr_f32, size: gpu.u32):
    i = gpu.thread_id_x()
    ss = 0.0
    for j in range(size):
        ss = ss + x[j] * x[j]
    ss = ss / float(size)
    ss = ss + 1e-5
    ss = 1.0 / math.sqrt(ss)
    out[i] = w[i] * (ss * x[i])


@gpu.kernel
def _matmul(x: gpu.ptr_f32, w: gpu.ptr_f32, out: gpu.ptr_f32, n: gpu.u32, at: gpu.u32):
    i = gpu.thread_id_x()
    row = i * n
    acc = 0.0
    for j in range(n):
        acc = acc + w[row + j] * x[j]
    out[at + i] = acc


@gpu.kernel
def _rope(
    q: gpu.ptr_f32, k: gpu.ptr_f32, cosines: gpu.ptr_f32, sines: gpu.ptr_f32,
    row: gpu.u32, head_size: gpu.u32, kv_dim: gpu.u32, k_at: gpu.u32,
):
    i = gpu.thread_id_x() * 2
    column = row + (i % head_size) // 2
    c = cosines[column]
    s = sines[column]
    v0 = q[i]
    v1 = q[i + 1]
    q[i] = v0 * c - v1 * s
    q[i + 1] = v0 * s + v1 * c
    if i < kv_dim:
        v0 = k[k_at + i]
        v1 = k[k_at + i + 1]
        k[k_at + i] = v0 * c - v1 * s
        k[k_at + i + 1] = v0 * s + v1 * c


@gpu.kernel
def _scores(
    q: gpu.ptr_f32, keys: gpu.ptr_f32, att: gpu.ptr_f32, positions: gpu.u32,
    head_size: gpu.u32, kv_dim: gpu.u32, kv_mul: gpu.u32, seq_len: gpu.u32,
):
    index = gpu.thread_id_x()
    h = index // positions
    t = index % positions
    qh = h * head_size
    kt = t * kv_dim + (h // kv_mul) * head_size
    score = 0.0
    for i in range(head_size):
        score = score + q[qh + i] * keys[kt + i]
    att[h * seq_len + t] = score / math.sqrt(float(head_size))


@gpu.kernel
def _softmax(att: gpu.ptr_f32, positions: gpu.u32, seq_len: gpu.u32):
    base = gpu.thread_id_x() * seq_len
    largest = att[base]
    for t in range(1, positions):
        if att[base + t] > largest:
            largest = att[base + t]
    total = 0.0
    for t in range(positions):
        e = math.exp(att[base + t] - largest)
        att[base + t] = e
        total = total + e
    for t in range(positions):
        att[base + t] = att[base + t] / total


@gpu.kernel
def _attend(
    att: gpu.ptr_f32, values: gpu.ptr_f32, out: gpu.ptr_f32, positions: gpu.u32,
    head_size: gpu.u32, kv_dim: gpu.u32, kv_mul: gpu.u32, seq_len: gpu.u32,
):
    index = gpu.thread_id_x()
    h = index // head_size
    vh = (h // kv_mul) * head_size + index % head_size
    base = h * seq_len
    acc = 0.0
    for t in range(positions):
        acc = acc + att[base + t] * values[t * kv_dim + vh]
    out[index] = acc


@gpu.kernel
def _add(x: gpu.ptr_f32, y: gpu.ptr_f32):
    i = gpu.thread_id_x()
    x[i] = x[i] + y[i]


@gpu.kernel
def _swiglu(hb: gpu.ptr_f32, hb2: gpu.ptr_f32):
    i = gpu.thread_id_x()
    value = hb[i]
    value = value * (1.0 / (1.0 + math.exp(-value)))
    hb[i] = value * hb2[i]


def _argmax(data: bytes, count: int) -> int:
    """The first index of the largest of ``count`` binary32 values."""
    best = 0
    best_value = struct.unpack_from("<f", data, 0)[0]
    for index in range(1, count):
        value = struct.unpack_from("<f", data, index * 4)[0]
        if value > best_value:
            best = index
            best_value = value
    return best


class Engine:
    """One llama2.c model on the device, with one sequence at a time."""

    def __init__(self, model_path: str, record_logits: bool) -> None:
        with open(model_path, "rb") as f:
            header = f.read(llama2c.HEADER_BYTES)
        config = llama2c.parse_header(header)
        mapping = gpu.map_file(model_path)
        size = llama2c.checkpoint_bytes(config)
        if len(mapping) < size:
            mapping.release()
            raise ValueError(
                f"llama2.c checkpoint: {len(mapping)} bytes, but {config!r} needs {size}"
            )
        self.config = config
        self.owner = ENGINE_OWNER
        self.record_logits = record_logits
        self.rows: list[bytes] = []
        self._mapping = mapping
        self._open = True
        self._tensors: list = []
        offsets: dict[str, int] = {}
        for name, offset, count in llama2c.weight_layout(config):
            offsets[name] = offset
        c = config
        dim = c.dim
        kv_dim = c.kv_dim
        hidden = c.hidden_dim
        half = c.head_size // 2
        self._embedding = self._weights(offsets, "token_embedding_table", 0, c.vocab_size * dim)
        self._rms_att = self._layers(offsets, "rms_att_weight", dim)
        self._wq = self._layers(offsets, "wq", dim * dim)
        self._wk = self._layers(offsets, "wk", kv_dim * dim)
        self._wv = self._layers(offsets, "wv", kv_dim * dim)
        self._wo = self._layers(offsets, "wo", dim * dim)
        self._rms_ffn = self._layers(offsets, "rms_ffn_weight", dim)
        self._w1 = self._layers(offsets, "w1", hidden * dim)
        self._w2 = self._layers(offsets, "w2", dim * hidden)
        self._w3 = self._layers(offsets, "w3", hidden * dim)
        self._rms_final = self._weights(offsets, "rms_final_weight", 0, dim)
        self._cosines = self._weights(offsets, "freq_cis_real", 0, c.seq_len * half)
        self._sines = self._weights(offsets, "freq_cis_imag", 0, c.seq_len * half)
        if c.shared_classifier:
            self._wcls = self._embedding
        else:
            self._wcls = self._weights(offsets, "wcls", 0, c.vocab_size * dim)
        self._x = self._zeros(dim)
        self._xb = self._zeros(dim)
        self._xb2 = self._zeros(dim)
        self._q = self._zeros(dim)
        self._hb = self._zeros(hidden)
        self._hb2 = self._zeros(hidden)
        self._att = self._zeros(c.n_heads * c.seq_len)
        self._logits = self._zeros(c.vocab_size)
        self._key_cache: list = []
        self._value_cache: list = []
        for layer in range(c.n_layers):
            self._key_cache.append(self._zeros(c.seq_len * kv_dim))
            self._value_cache.append(self._zeros(c.seq_len * kv_dim))
        self._pos = 0
        self._last: Optional[bytes] = None
        self._pending = -1
        self._remaining = 0

    def _weights(self, offsets: dict[str, int], name: str, first: int, count: int):
        tensor = self._mapping.tensor(gpu.f32, offsets[name] + first * 4, count)
        self._tensors.append(tensor)
        return tensor

    def _layers(self, offsets: dict[str, int], name: str, per_layer: int) -> list:
        out = []
        for layer in range(self.config.n_layers):
            out.append(self._weights(offsets, name, layer * per_layer, per_layer))
        return out

    def _zeros(self, count: int):
        tensor = gpu.zeros(gpu.f32, count)
        self._tensors.append(tensor)
        return tensor

    def _check_open(self) -> None:
        if not self._open:
            raise ValueError("the engine is closed")

    def limits(self) -> Limits:
        self._check_open()
        return Limits(self.config.seq_len, self.config.seq_len - 1, 1)

    def prefill(self, tokens: list[int], max_tokens: int) -> None:
        self._check_open()
        c = self.config
        if len(tokens) == 0:
            raise ValueError("the prompt is empty")
        if max_tokens < 1:
            raise ValueError(f"the output budget must be at least 1, not {max_tokens}")
        for token in tokens:
            if token < 0 or token >= c.vocab_size:
                raise ValueError(
                    f"token {token} is outside the vocabulary of {c.vocab_size}"
                )
        if len(tokens) + max_tokens > c.seq_len:
            raise ContextExceeded(len(tokens), max_tokens, c.seq_len)
        self.rows = []
        self._pos = 0
        self._last = None
        self._pending = -1
        self._remaining = max_tokens
        for token in tokens:
            self._run(token)

    def decode(self, sampling: str) -> Optional[int]:
        self._check_open()
        if sampling != "greedy":
            raise ValueError(f"sampling {sampling!r} is not supported; use 'greedy'")
        last = self._last
        if last is None:
            raise ValueError("no sequence: engine_prefill starts one")
        if self._remaining == 0:
            return None
        if self._pending >= 0:
            self._run(self._pending)
            last = self._last
        token = _argmax(last, self.config.vocab_size)
        if token == llama2c.BOS:
            self._remaining = 0
            self._pending = -1
            return None
        self._pending = token
        self._remaining = self._remaining - 1
        return token

    def cancel(self) -> None:
        self._check_open()
        self._remaining = 0
        self._pending = -1

    def close(self) -> None:
        if not self._open:
            return
        self._open = False
        for tensor in self._tensors:
            tensor.release()
        self._tensors = []
        self._mapping.release()

    def _run(self, token: int) -> None:
        logits = self._forward(token, self._pos)
        self._pos = self._pos + 1
        self._last = logits
        if self.record_logits:
            self.rows.append(logits)

    def _forward(self, token: int, pos: int) -> bytes:
        c = self.config
        dim = c.dim
        kv_dim = c.kv_dim
        hs = c.head_size
        hidden = c.hidden_dim
        positions = pos + 1
        at = pos * kv_dim
        gpu.launch(_embed, self._embedding, self._x, token * dim, count=dim)
        for layer in range(c.n_layers):
            keys = self._key_cache[layer]
            values = self._value_cache[layer]
            gpu.launch(_rmsnorm, self._x, self._rms_att[layer], self._xb, dim, count=dim)
            gpu.launch(_matmul, self._xb, self._wq[layer], self._q, dim, 0, count=dim)
            gpu.launch(_matmul, self._xb, self._wk[layer], keys, dim, at, count=kv_dim)
            gpu.launch(_matmul, self._xb, self._wv[layer], values, dim, at, count=kv_dim)
            gpu.launch(
                _rope, self._q, keys, self._cosines, self._sines,
                pos * (hs // 2), hs, kv_dim, at, count=dim // 2,
            )
            gpu.launch(
                _scores, self._q, keys, self._att, positions, hs, kv_dim,
                c.kv_mul, c.seq_len, count=c.n_heads * positions,
            )
            gpu.launch(_softmax, self._att, positions, c.seq_len, count=c.n_heads)
            gpu.launch(
                _attend, self._att, values, self._xb, positions, hs, kv_dim,
                c.kv_mul, c.seq_len, count=dim,
            )
            gpu.launch(_matmul, self._xb, self._wo[layer], self._xb2, dim, 0, count=dim)
            gpu.launch(_add, self._x, self._xb2, count=dim)
            gpu.launch(_rmsnorm, self._x, self._rms_ffn[layer], self._xb, dim, count=dim)
            gpu.launch(_matmul, self._xb, self._w1[layer], self._hb, dim, 0, count=hidden)
            gpu.launch(_matmul, self._xb, self._w3[layer], self._hb2, dim, 0, count=hidden)
            gpu.launch(_swiglu, self._hb, self._hb2, count=hidden)
            gpu.launch(_matmul, self._hb, self._w2[layer], self._xb2, hidden, 0, count=dim)
            gpu.launch(_add, self._x, self._xb2, count=dim)
        gpu.launch(_rmsnorm, self._x, self._rms_final, self._xb, dim, count=dim)
        gpu.launch(_matmul, self._xb, self._wcls, self._logits, dim, 0, count=c.vocab_size)
        return self._logits.read()


def engine_open(model_path: str, record_logits: bool = False) -> Engine:
    return Engine(model_path, record_logits)


def engine_limits(engine: Engine) -> Limits:
    return engine.limits()


def engine_tokenize(engine: Engine, text: str) -> list[int]:
    engine._check_open()
    raise NoTokenizer("a llama2.c checkpoint has no tokenizer")


def engine_prefill(engine: Engine, tokens: list[int], max_tokens: int) -> None:
    engine.prefill(tokens, max_tokens)


def engine_decode(engine: Engine, sampling: str = "greedy") -> Optional[int]:
    return engine.decode(sampling)


def engine_cancel(engine: Engine) -> None:
    engine.cancel()


def engine_close(engine: Engine) -> None:
    engine.close()
