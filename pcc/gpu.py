from __future__ import annotations

"""User-facing markers for pcc GPU kernels.

These objects are compile-time markers.  Host CPython can import them so source
files remain inspectable, but pcc lowers ``@gpu.kernel`` functions only when a
device backend such as ``--gpu-backend=metal`` is selected.

A kernel runs once per thread id::

    @gpu.kernel
    def add(a: gpu.ptr_f32, b: gpu.ptr_f32, out: gpu.ptr_f32, n: gpu.u32):
        i = gpu.thread_id_x()
        if i < n:
            out[i] = a[i] + b[i]

    gpu.launch(add, a, b, out, n, count=n)

``gpu.launch`` takes the kernel, one argument per kernel parameter and the
number of thread ids as ``count``. A ``ptr_f32``, ``ptr_i32`` or ``ptr_u32``
argument is ``bytes`` or ``bytearray`` holding little-endian f32, i32 or u32
elements; a buffer the kernel writes must be a ``bytearray`` and is updated in
place when the launch has completed. In the kernel a buffer behaves as
``array.array`` with type code ``'f'``, ``'i'`` or ``'I'``: a negative index
counts from the end, an index out of range raises ``IndexError``, and storing
a value outside the element type raises ``OverflowError``.
Passing the same buffer to multiple parameters is rejected if any of those
parameters is written: the current copy-based launch packet cannot preserve
writable aliases. Reusing a buffer for read-only parameters is allowed.
Exactly ``count`` threads run, with thread ids 0 to ``count - 1``.

Arithmetic has Python's meaning, with binary32 floats (subnormal values
included, although the device's own float arithmetic flushes them) and
i32/u32 integers of a fixed type. An operation for which Python raises (a
division by zero, ``int()`` of NaN) raises the same exception from
``gpu.launch``, and an integer result outside its type raises
``OverflowError``. The exception of the lowest failing thread is raised, and
the caller's buffers are left unchanged.

A tensor keeps its elements on the device between launches::

    x = gpu.tensor(gpu.f32, data)     # a copy of bytes-like data
    y = gpu.zeros(gpu.f32, n)         # n zero elements
    gpu.launch(scale, x, y, n, count=n)
    gpu.launch(shift, y, y, n, count=n)
    result = y.read()                 # bytes, copied from the device
    x.release()

A launch binds a tensor's own device buffer, so nothing is copied between
the host and the device for it, and the same tensor may be passed for more
than one parameter, written ones included; a thread that reads an element
another thread of the same launch writes may see either value. ``len()`` of
a tensor is its number of elements, and a tensor of one element type cannot
be passed for a buffer of another. Buffers and tensors may be mixed in one
launch. When a thread raises, the tensors the kernel writes are left as they
were before the launch, as buffers are. ``release()`` gives the device memory
back once no launch or read that uses the tensor is still running; afterwards
a launch or ``read()`` with it raises ``ValueError``. Collecting a tensor
releases it the same way.

Weights can stay in a file::

    weights = gpu.map_file(path)                 # the whole file, no copy
    w = weights.tensor(gpu.f32, offset, count)   # count elements at offset
    gpu.launch(matvec, w, x, y, n, count=n)
    weights.release()

``gpu.map_file`` opens ``path`` as ``open(path, "rb")`` does, with its
exceptions, and maps the whole file read-only and shared: the device reads
the file's own pages, so a later write to the file is what the next launch or
``read()`` sees. The file must not shrink while it is mapped. ``len()`` of the
mapping is the file's size. A tensor over the file starts at a byte offset
that is a multiple of 4 and is read-only: a launch whose kernel writes it
raises ``TypeError``. The mapping is covered by device buffers of at most
``chunk_bytes`` bytes (by default the device's largest buffer), consecutive
ones sharing half of that, in whole pages; a tensor of at most that half
always lies in one of them, and a larger one that does not raises
``ValueError``. The mapping and every tensor made from it keep the file
mapped: it is unmapped once all of them are released or collected and no
launch or read that uses them is still running.

A module that imports ``math`` may call ``math.sqrt(x)`` and ``math.exp(x)``
in a kernel. The operand is converted to binary32. The square root is
correctly rounded and raises ``ValueError`` naming a negative operand. The
exponential is a fixed sequence of binary32 operations
(``pcc/kernel_ir/binary32.py``), at most 0.7943 binary32 steps from
``math.exp`` for a normal result and 0.8019 for a subnormal one; it raises
``OverflowError`` when a finite operand's result overflows binary32.

Kernels may be defined in any module of a program. A kernel is launched from
the module that defines it, and only such a module may import ``pcc.gpu``:
a module that names another module's kernel, or imports ``pcc.gpu`` and
defines no kernel, is refused when it is compiled. A tensor or mapping works
only with launches in the module that made it; a launch in another module
raises ``TypeError`` for it.
"""


class _GpuType:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return "gpu." + self.name


ptr_f32 = _GpuType("ptr_f32")
ptr_i32 = _GpuType("ptr_i32")
ptr_u32 = _GpuType("ptr_u32")
i32 = _GpuType("i32")
u32 = _GpuType("u32")
f32 = _GpuType("f32")


def kernel(fn):
    fn.__pcc_kernel_ir_entry__ = True
    return fn


def thread_id_x() -> int:
    raise RuntimeError("pcc.gpu.thread_id_x() is only valid inside a GPU kernel")


def launch(kernel, *args, count: int) -> None:
    raise RuntimeError(
        "pcc.gpu.launch() must be lowered by pcc --gpu-backend=metal"
    )


def tensor(dtype, data):
    raise RuntimeError(
        "pcc.gpu.tensor() must be lowered by pcc --gpu-backend=metal"
    )


def zeros(dtype, count: int):
    raise RuntimeError(
        "pcc.gpu.zeros() must be lowered by pcc --gpu-backend=metal"
    )


def map_file(path, chunk_bytes=None):
    raise RuntimeError(
        "pcc.gpu.map_file() must be lowered by pcc --gpu-backend=metal"
    )


def run_add_f32_demo() -> int:
    raise RuntimeError(
        "pcc.gpu.run_add_f32_demo() must be lowered by pcc --gpu-backend=metal"
    )
