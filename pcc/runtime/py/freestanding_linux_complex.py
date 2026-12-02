"""Owned double-complex component ABI (Linux x64/ARM64)."""

from pcc.extern import c_abi_typed_export
from pcc import i64
from pcc.unsafe import (f64_pair_first, f64_pair_second, f64_pair_make,
                        f64_bits, stack_alloc, store_i64, load_f64)

__pcc_freestanding__ = True


@c_abi_typed_export("creal", "f64", ("{f64,f64}",))
def pcc_creal(value: complex) -> float:
    return f64_pair_first(value)


@c_abi_typed_export("cimag", "f64", ("{f64,f64}",))
def pcc_cimag(value: complex) -> float:
    return f64_pair_second(value)


@c_abi_typed_export("conj", "{f64,f64}", ("{f64,f64}",))
def pcc_conj(value: complex) -> complex:
    # C conjugation changes the imaginary sign, including signed zero
    # and NaN payloads, without an FP arithmetic side effect.
    bits: i64 = f64_bits(f64_pair_second(value)) ^ -9223372036854775808
    slot = stack_alloc(8)
    store_i64(slot, 0, bits)
    return f64_pair_make(f64_pair_first(value), load_f64(slot, 0))
