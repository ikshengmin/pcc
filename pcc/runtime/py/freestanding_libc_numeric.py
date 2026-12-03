"""Freestanding pcc-Python definitions for the residual numeric libc ABI.

These symbols are called by existing pcc-Python runtime modules and the
transitional C-API shim.  Keeping their definitions here removes the vendored
musl object closure from the production archive.  The implementation uses no
managed Python objects and is safe during runtime bootstrap.
"""

from pcc import i64
from pcc.extern import (
    c_abi_export,
    c_abi_typed_export,
    c_int32,
    c_void,
    extern,
)
from pcc.unsafe import (
    cstr,
    define_global_i64_array,
    f64_div,
    f64_bits,
    f64_signbit,
    float_to_i64,
    global_addr,
    i64_to_float,
    load_f64,
    load_i64,
    load_i8,
    logical_shift_left_i64,
    logical_shift_right_i64,
    null,
    ptr_add,
    ptr_is_null,
    stack_alloc,
    store_f64,
    store_i32,
    store_i64,
    store_ptr,
    unsigned_div_i64,
    unsigned_greater_i64,
    unsigned_rem_i64,
    wrapping_mul_i64,
)

__pcc_freestanding__ = True


pcc_errno_set = extern("pcc_errno_set", (c_int32,), c_void)


@c_abi_typed_export("toupper", "i32", ("i32",))
def pcc_toupper(value: i64) -> i64:
    # The owned runtime currently uses the fixed C locale. Valid inputs are
    # unsigned-char values or EOF; bytes outside ASCII lowercase stay intact.
    if value >= 97 and value <= 122:
        return value - 32
    return value


@c_abi_export("pcc_numeric_ascii_lower")
def _ascii_lower(value: i64) -> i64:
    if value >= 65 and value <= 90:
        return value + 32
    return value


@c_abi_export("pcc_numeric_is_space")
def _is_space(value: i64) -> bool:
    return (
        value == 32
        or value == 9
        or value == 10
        or value == 13
        or value == 11
        or value == 12
    )


@c_abi_typed_export("atoi", "i32", ("ptr",))
def atoi(text) -> i64:
    # The runtime's fixed C locale. ISO C leaves out-of-int-range inputs
    # undefined; accumulate negatively so INT_MIN itself never overflows.
    # This function deliberately does not promise strtol's errno behavior.
    offset: i64 = 0
    byte: i64 = load_i8(text, offset) & 255
    while _is_space(byte):
        offset = offset + 1
        byte = load_i8(text, offset) & 255
    negative: i64 = 0
    if byte == 45 or byte == 43:
        negative = 1 if byte == 45 else 0
        offset = offset + 1
        byte = load_i8(text, offset) & 255
    value: i64 = 0
    while byte >= 48 and byte <= 57:
        value = value * 10 - (byte - 48)
        offset = offset + 1
        byte = load_i8(text, offset) & 255
    if negative != 0:
        return value
    return 0 - value


@c_abi_export("pcc_numeric_match_word")
def _match_word(text, word, length: i64) -> bool:
    index: i64 = 0
    while index < length:
        if _ascii_lower(load_i8(text, index) & 255) != load_i8(word, index):
            return False
        index = index + 1
    return True


@c_abi_export("pcc_numeric_float_from_bits")
def _float_from_bits(bits: i64) -> float:
    slot = stack_alloc(8)
    store_i64(slot, 0, bits)
    return load_f64(slot, 0)


@c_abi_export("pcc_numeric_positive_infinity")
def _positive_infinity() -> float:
    return _float_from_bits(9218868437227405312)


@c_abi_export("pcc_numeric_not_a_number")
def _not_a_number() -> float:
    return _float_from_bits(9221120237041090560)


@c_abi_export("pcc_numeric_nan_result")
def _nan_result(value: float) -> float:
    # Arithmetic propagation preserves a quiet payload and makes a signaling
    # NaN quiet while raising FE_INVALID, as the libm entrypoints require.
    return value + value


@c_abi_export("pcc_numeric_math_invalid")
def _math_invalid(value: float) -> float:
    pcc_errno_set(33)  # EDOM
    zero: float = value - value
    return f64_div(zero, zero)


@c_abi_export("pcc_numeric_math_divzero")
def _math_divzero(negative: i64) -> float:
    pcc_errno_set(34)  # ERANGE
    numerator: float = 1.0
    if negative != 0:
        numerator = -1.0
    return f64_div(numerator, 0.0)


@c_abi_export("pcc_numeric_math_overflow")
def _math_overflow(negative: i64) -> float:
    pcc_errno_set(34)  # ERANGE
    return _math_overflow_value(negative)


@c_abi_export("pcc_numeric_math_overflow_value")
def _math_overflow_value(negative: i64) -> float:
    factor: float = _float_from_bits((1023 + 769) * 4503599627370496)
    if negative != 0:
        factor = 0.0 - factor
    return factor * _float_from_bits((1023 + 769) * 4503599627370496)


@c_abi_export("pcc_numeric_math_underflow")
def _math_underflow(negative: i64) -> float:
    pcc_errno_set(34)  # ERANGE
    return _math_underflow_value(negative)


@c_abi_export("pcc_numeric_math_underflow_value")
def _math_underflow_value(negative: i64) -> float:
    factor: float = _float_from_bits((1023 - 767) * 4503599627370496)
    if negative != 0:
        factor = 0.0 - factor
    return factor * _float_from_bits((1023 - 767) * 4503599627370496)


@c_abi_export("pcc_numeric_is_nan")
def _is_nan(value: float) -> bool:
    bits: i64 = f64_bits(value)
    exponent: i64 = logical_shift_right_i64(bits, 52) & 2047
    fraction: i64 = bits & 4503599627370495
    return exponent == 2047 and fraction != 0


@c_abi_export("pcc_numeric_is_signaling_nan")
def _is_signaling_nan(value: float) -> bool:
    bits: i64 = f64_bits(value)
    exponent: i64 = logical_shift_right_i64(bits, 52) & 2047
    fraction: i64 = bits & 4503599627370495
    return (
        exponent == 2047
        and fraction != 0
        and (fraction & 2251799813685248) == 0
    )


@c_abi_export("pcc_numeric_is_infinite")
def _is_infinite(value: float) -> bool:
    bits: i64 = f64_bits(value)
    exponent: i64 = logical_shift_right_i64(bits, 52) & 2047
    fraction: i64 = bits & 4503599627370495
    return exponent == 2047 and fraction == 0


@c_abi_export("pcc_numeric_absolute")
def _absolute(value: float) -> float:
    bits: i64 = f64_bits(value) & 9223372036854775807
    slot = stack_alloc(8)
    store_i64(slot, 0, bits)
    return load_f64(slot, 0)


@c_abi_export("pcc_numeric_digit_value")
def _digit_value(value: i64) -> i64:
    value = value & 255
    if value >= 48 and value <= 57:
        return value - 48
    if value >= 65 and value <= 70:
        return value - 55
    if value >= 97 and value <= 102:
        return value - 87
    return -1


@c_abi_export("pcc_numeric_small_power10")
def _small_power10(exponent: i64) -> i64:
    value: i64 = 1
    while exponent > 0:
        value = value * 10
        exponent = exponent - 1
    return value


@c_abi_export("pcc_numeric_small_power2")
def _small_power2(exponent: i64) -> i64:
    value: i64 = 1
    while exponent > 0:
        value = value * 2
        exponent = exponent - 1
    return value


@c_abi_export("pcc_numeric_floor_div_positive")
def _floor_div_positive(value: i64, divisor: i64) -> i64:
    if value >= 0:
        return unsigned_div_i64(value, divisor)
    absolute: i64 = 0 - value
    quotient: i64 = unsigned_div_i64(absolute, divisor)
    if unsigned_rem_i64(absolute, divisor) != 0:
        quotient = quotient + 1
    return 0 - quotient


# Unrounded scaling, after Russ Cox, "Floating-Point Printing and Parsing Can
# Be Simple And Fast" (https://research.swtch.com/fp).  An unrounded value u
# stands for a real v >= 0 as floor(4 v), with bit 0 also set when any bit
# below v's half bit is set: u >> 2 is floor(v), bit 1 is the half bit and
# bit 0 is sticky, so floor, ceiling and round-half-even of v are all exact
# from u.  One 64 x 128-bit product against pcc_numeric_pow10_table (defined
# at the end of this module) gives u for x * 2**e * 10**p.


@c_abi_export("pcc_numeric_bit_length")
def _bit_length(value: i64) -> i64:
    # Bits in a positive signed lane: floor(log2 value) + 1.
    length: i64 = 0
    if value >= 4294967296:
        value = logical_shift_right_i64(value, 32)
        length = length + 32
    if value >= 65536:
        value = logical_shift_right_i64(value, 16)
        length = length + 16
    if value >= 256:
        value = logical_shift_right_i64(value, 8)
        length = length + 8
    if value >= 16:
        value = logical_shift_right_i64(value, 4)
        length = length + 4
    if value >= 4:
        value = logical_shift_right_i64(value, 2)
        length = length + 2
    if value >= 2:
        value = logical_shift_right_i64(value, 1)
        length = length + 1
    return length + value


@c_abi_export("pcc_numeric_mul_high")
def _mul_high(left: i64, right: i64) -> i64:
    # High 64 bits of the 128-bit product of two unsigned 64-bit lanes.
    left_low: i64 = left & 4294967295
    left_high: i64 = logical_shift_right_i64(left, 32)
    right_low: i64 = right & 4294967295
    right_high: i64 = logical_shift_right_i64(right, 32)
    low_low: i64 = wrapping_mul_i64(left_low, right_low)
    low_high: i64 = wrapping_mul_i64(left_low, right_high)
    high_low: i64 = wrapping_mul_i64(left_high, right_low)
    high_high: i64 = wrapping_mul_i64(left_high, right_high)
    middle: i64 = (
        logical_shift_right_i64(low_low, 32)
        + (low_high & 4294967295)
        + (high_low & 4294967295)
    )
    return (
        high_high
        + logical_shift_right_i64(low_high, 32)
        + logical_shift_right_i64(high_low, 32)
        + logical_shift_right_i64(middle, 32)
    )


@c_abi_export("pcc_numeric_uscale")
def _uscale(value: i64, binary_exponent: i64, power: i64) -> i64:
    # The unrounded value of value * 2**binary_exponent * 10**power for an
    # unsigned 64-bit ``value`` at (or near) full width, or -1 when the
    # product cannot decide the sticky bit.  The table entry for ``power`` is
    # pm = ceil(10**power / 2**pe), pe = floor(log2 10**power) - 127, so the
    # 192-bit product value * pm exceeds the exact value * 10**power / 2**pe
    # by less than 2**64; callers keep power in [-343, 341].
    log2_power: i64 = (power * 108853) >> 15
    shift: i64 = 0 - (binary_exponent + log2_power + 3)
    entry = ptr_add(global_addr("pcc_numeric_pow10_table"), (power + 343) * 16)
    power_high: i64 = load_i64(entry, 0)
    power_low: i64 = load_i64(entry, 8)
    top: i64 = _mul_high(value, power_high)
    middle: i64 = wrapping_mul_i64(value, power_high)
    middle_sum: i64 = middle + _mul_high(value, power_low)
    if unsigned_greater_i64(middle, middle_sum):
        top = top + 1
    floor4: i64 = logical_shift_right_i64(top, shift)
    if (top & (logical_shift_left_i64(1, shift) - 1)) != 0 or middle_sum != 0:
        # At least 2**64 below the quarter unit outweighs the error: the
        # exact value has the same floor and is inexact.
        return floor4 | 1
    if power >= 0 and power <= 55:
        # pm is exactly 10**power, so the product is exact.
        if wrapping_mul_i64(value, power_low) != 0:
            return floor4 | 1
        return floor4
    if power < 0 and power >= -27:
        # value * 2**e / 10**-power is dyadic exactly when 5**-power
        # divides value; 5**27 still fits a signed lane.
        five: i64 = 1
        count: i64 = 0 - power
        while count > 0:
            five = five * 5
            count = count - 1
        if unsigned_rem_i64(value, five) == 0:
            quotient: i64 = unsigned_div_i64(value, five)
            scale: i64 = binary_exponent + 2 + power
            if scale >= 0:
                return logical_shift_left_i64(quotient, scale)
            scale = 0 - scale
            if scale >= 64:
                return 1
            exact: i64 = logical_shift_right_i64(quotient, scale)
            if (quotient & (logical_shift_left_i64(1, scale) - 1)) != 0:
                return exact | 1
            return exact
    return -1


@c_abi_export("pcc_numeric_shortest_f64")
def _shortest_f64(bits: i64, exponent_out) -> i64:
    # Shortest decimal digits that read back as the finite nonzero double
    # with these bits (sign ignored), nearest to it when several are equally
    # short and even on an exact tie: CPython's repr (David Gay's mode 0).
    # Returns the digits and stores the decimal exponent, so the value is
    # digits * 10**exponent, or returns -1 if uscale declines, which Cox's
    # proof rules out for these inputs.
    biased: i64 = logical_shift_right_i64(bits, 52) & 2047
    fraction: i64 = bits & 4503599627370495
    significand: i64 = fraction
    ulp_exponent: i64 = -1074
    if biased != 0:
        significand = fraction | 4503599627370496
        ulp_exponent = biased - 1075
    zeros: i64 = 64 - _bit_length(significand)
    mantissa: i64 = logical_shift_left_i64(significand, zeros)
    binary_exponent: i64 = ulp_exponent - zeros
    # 10**power times the rounding interval's width lies in [1, 10): the
    # interval holds at most one multiple of ten and at least one integer.
    power: i64 = 0
    lower: i64 = 0
    if fraction == 0 and biased > 1:
        # A power of two: the gap below is half the gap above, and the
        # interval is three quarters of an ulp wide.
        power = 0 - ((ulp_exponent * 631305 - 261663) >> 21)
        lower = mantissa - logical_shift_left_i64(1, zeros - 2)
    else:
        power = 0 - ((ulp_exponent * 78913) >> 18)
        lower = mantissa - logical_shift_left_i64(1, zeros - 1)
    upper: i64 = mantissa + logical_shift_left_i64(1, zeros - 1)
    lower_unrounded: i64 = _uscale(lower, binary_exponent, power)
    upper_unrounded: i64 = _uscale(upper, binary_exponent, power)
    if lower_unrounded < 0 or upper_unrounded < 0:
        return -1
    # Reading rounds a midpoint to the even neighbour, so the interval is
    # closed for an even significand and open for an odd one.
    odd: i64 = significand & 1
    smallest: i64 = (lower_unrounded + odd + 3) >> 2
    largest: i64 = (upper_unrounded - odd) >> 2
    tens: i64 = unsigned_div_i64(largest, 10)
    if tens * 10 >= smallest:
        exponent: i64 = 1 - power
        while unsigned_rem_i64(tens, 10) == 0:
            tens = unsigned_div_i64(tens, 10)
            exponent = exponent + 1
        store_i64(exponent_out, 0, exponent)
        return tens
    digits: i64 = smallest
    if smallest < largest:
        nearest: i64 = _uscale(mantissa, binary_exponent, power)
        if nearest < 0:
            return -1
        digits = (nearest + 1 + (logical_shift_right_i64(nearest, 2) & 1)) >> 2
    store_i64(exponent_out, 0, 0 - power)
    return digits


@c_abi_export("pcc_numeric_decimal_fast")
def _decimal_fast(text, end_pointer, negative: i64, result) -> i64:
    # Read at most 19 significant digits d < 2**63 and an exponent p, and
    # round d * 10**p with one uscale.  Returns 1 after storing the double
    # at ``result`` and the end pointer, or 0 without touching either (or
    # errno) for anything else: more digits, no digits, an exact value below
    # DBL_MIN or a result past DBL_MAX, where the bignum scanner applies
    # ERANGE and subnormal rounding.
    cursor = text
    significand: i64 = 0
    digit_count: i64 = 0
    decimal_exponent: i64 = 0
    got_digit: i64 = 0
    character: i64 = load_i8(cursor, 0) & 255
    while character == 48:
        got_digit = 1
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
    while character >= 48 and character <= 57:
        if digit_count == 19:
            return 0
        got_digit = 1
        significand = significand * 10 + character - 48
        digit_count = digit_count + 1
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
    if character == 46:
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
        if digit_count == 0:
            while character == 48:
                got_digit = 1
                decimal_exponent = decimal_exponent - 1
                cursor = ptr_add(cursor, 1)
                character = load_i8(cursor, 0) & 255
        while character >= 48 and character <= 57:
            if digit_count == 19:
                return 0
            got_digit = 1
            significand = significand * 10 + character - 48
            digit_count = digit_count + 1
            decimal_exponent = decimal_exponent - 1
            cursor = ptr_add(cursor, 1)
            character = load_i8(cursor, 0) & 255
    if got_digit == 0 or significand < 0:
        # No digits, or 19 digits at or above 2**63 (the lane wrapped).
        return 0
    if character == 101 or character == 69:
        exponent_cursor = ptr_add(cursor, 1)
        exponent_negative: i64 = 0
        character = load_i8(exponent_cursor, 0) & 255
        if character == 45:
            exponent_negative = 1
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        elif character == 43:
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        exponent_value: i64 = 0
        exponent_digits: i64 = 0
        while character >= 48 and character <= 57:
            exponent_digits = exponent_digits + 1
            if exponent_value < 100000:
                exponent_value = exponent_value * 10 + character - 48
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        if exponent_digits != 0:
            if exponent_negative != 0:
                exponent_value = 0 - exponent_value
            decimal_exponent = decimal_exponent + exponent_value
            cursor = exponent_cursor
    if significand == 0:
        if ptr_is_null(end_pointer) == 0:
            store_ptr(end_pointer, 0, cursor)
        if negative != 0:
            store_f64(result, 0, -0.0)
        else:
            store_f64(result, 0, 0.0)
        return 1
    if decimal_exponent < -343 or decimal_exponent > 341:
        return 0
    # d * 10**p * 2**exponent lies in [2**52, 2**54).
    length: i64 = _bit_length(significand)
    exponent: i64 = 53 - length - ((decimal_exponent * 108853) >> 15)
    unrounded: i64 = _uscale(
        logical_shift_left_i64(significand, 64 - length),
        exponent - 64 + length,
        decimal_exponent,
    )
    if unrounded < 0:
        return 0
    # The exact value's binade, before rounding: below DBL_MIN, subnormal
    # rounding and the scanner's ERANGE (tininess before rounding) apply
    # even when the result rounds up to DBL_MIN.
    exact_biased: i64 = 1075 - exponent
    if logical_shift_right_i64(unrounded, 2) >= 9007199254740992:
        exact_biased = exact_biased + 1
    if exact_biased < 1:
        return 0
    mantissa: i64 = (unrounded + 1 + (logical_shift_right_i64(unrounded, 2) & 1)) >> 2
    if mantissa >= 9007199254740992:
        # Halve the unrounded value, keeping the dropped bit sticky.
        unrounded = logical_shift_right_i64(unrounded, 1) | (unrounded & 1)
        mantissa = (unrounded + 1 + (logical_shift_right_i64(unrounded, 2) & 1)) >> 2
        exponent = exponent - 1
        if mantissa == 9007199254740992:
            mantissa = 4503599627370496
            exponent = exponent - 1
    biased: i64 = 1075 - exponent
    if biased < 1 or biased > 2046:
        return 0
    bits: i64 = logical_shift_left_i64(biased, 52) | (mantissa - 4503599627370496)
    if negative != 0:
        bits = bits | logical_shift_left_i64(1, 63)
    if ptr_is_null(end_pointer) == 0:
        store_ptr(end_pointer, 0, cursor)
    store_f64(result, 0, _float_from_bits(bits))
    return 1


@c_abi_export("pcc_numeric_decimal")
def _decimal(text, original, end_pointer, negative: i64) -> float:
    # Double-precision specialization of musl's decfloat scanner.  Base-1e9
    # limbs retain the complete significant input (with sticky truncation only
    # after 1116 decimal digits), then binary scaling and an explicit tail
    # choose the correctly rounded binary64 result.
    limbs = stack_alloc(1024)
    cursor = text
    digit_groups: i64 = 0
    group_digits: i64 = 0
    radix_position: i64 = 0
    decimal_digits: i64 = 0
    got_digit: i64 = 0
    got_radix: i64 = 0

    character: i64 = load_i8(cursor, 0) & 255
    while character == 48:
        got_digit: i64 = 1
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
    if character == 46:
        got_radix: i64 = 1
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
        while character == 48:
            got_digit: i64 = 1
            radix_position = radix_position - 1
            cursor = ptr_add(cursor, 1)
            character = load_i8(cursor, 0) & 255

    store_i64(limbs, 0, 0)
    while (character >= 48 and character <= 57) or character == 46:
        if character == 46:
            if got_radix != 0:
                break
            got_radix: i64 = 1
            radix_position = decimal_digits
        elif digit_groups < 125:
            decimal_digits = decimal_digits + 1
            digit: i64 = character - 48
            if group_digits != 0:
                store_i64(
                    limbs,
                    digit_groups * 8,
                    load_i64(limbs, digit_groups * 8) * 10 + digit,
                )
            else:
                store_i64(limbs, digit_groups * 8, digit)
            group_digits = group_digits + 1
            if group_digits == 9:
                digit_groups = digit_groups + 1
                group_digits: i64 = 0
            got_digit: i64 = 1
        else:
            decimal_digits = decimal_digits + 1
            if character != 48:
                store_i64(limbs, 124 * 8, load_i64(limbs, 124 * 8) | 1)
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
    if got_radix == 0:
        radix_position = decimal_digits

    if got_digit != 0 and (character == 101 or character == 69):
        exponent_mark = cursor
        exponent_cursor = ptr_add(cursor, 1)
        exponent_negative: i64 = 0
        character = load_i8(exponent_cursor, 0) & 255
        if character == 45:
            exponent_negative: i64 = 1
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        elif character == 43:
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        exponent_value: i64 = 0
        exponent_digits: i64 = 0
        while character >= 48 and character <= 57:
            exponent_digits = exponent_digits + 1
            if exponent_value < 100000:
                exponent_value = exponent_value * 10 + character - 48
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        if exponent_digits != 0:
            if exponent_negative != 0:
                exponent_value = 0 - exponent_value
            radix_position = radix_position + exponent_value
            cursor = exponent_cursor
        else:
            cursor = exponent_mark

    if got_digit == 0:
        pcc_errno_set(22)  # EINVAL, matching the retained musl oracle.
        if ptr_is_null(end_pointer) == 0:
            store_ptr(end_pointer, 0, original)
        return 0.0
    if ptr_is_null(end_pointer) == 0:
        store_ptr(end_pointer, 0, cursor)
    if load_i64(limbs, 0) == 0:
        if negative != 0:
            return -0.0
        return 0.0
    if radix_position > 537:
        return _math_overflow(negative)
    if radix_position < -1180:
        return _math_underflow(negative)

    if group_digits != 0:
        while group_digits < 9:
            store_i64(
                limbs,
                digit_groups * 8,
                load_i64(limbs, digit_groups * 8) * 10,
            )
            group_digits = group_digits + 1
        digit_groups = digit_groups + 1

    first: i64 = 0
    after_last: i64 = digit_groups
    binary_exponent: i64 = 0
    radix: i64 = radix_position
    while load_i64(limbs, (after_last - 1) * 8) == 0:
        after_last = after_last - 1

    remainder9: i64 = 0
    if radix >= 0:
        remainder9 = unsigned_rem_i64(radix, 9)
    else:
        remainder9 = unsigned_rem_i64(0 - radix, 9)
        if remainder9 != 0:
            remainder9 = 9 - remainder9
    if remainder9 != 0:
        divisor: i64 = _small_power10(9 - remainder9)
        carry: i64 = 0
        index: i64 = first
        while index != after_last:
            limb: i64 = load_i64(limbs, index * 8)
            tail: i64 = unsigned_rem_i64(limb, divisor)
            store_i64(
                limbs,
                index * 8,
                unsigned_div_i64(limb, divisor) + carry,
            )
            carry = unsigned_div_i64(1000000000, divisor) * tail
            if index == first and load_i64(limbs, index * 8) == 0:
                first = (first + 1) & 127
                radix = radix - 9
            index = (index + 1) & 127
        if carry != 0:
            store_i64(limbs, after_last * 8, carry)
            after_last = (after_last + 1) & 127
        radix = radix + 9 - remainder9

    while True:
        leading: i64 = load_i64(limbs, first * 8)
        second: i64 = 0
        if ((first + 1) & 127) != after_last:
            second = load_i64(limbs, ((first + 1) & 127) * 8)
        enough: i64 = 0
        if radix > 18:
            enough: i64 = 1
        elif radix == 18:
            if leading > 9007199 or (
                leading == 9007199 and second >= 254740991
            ):
                enough: i64 = 1
        if enough != 0:
            break
        carry: i64 = 0
        index = (after_last - 1) & 127
        while True:
            limb = load_i64(limbs, index * 8)
            combined: i64 = limb * 536870912 + carry
            if combined > 1000000000:
                carry = unsigned_div_i64(combined, 1000000000)
                store_i64(
                    limbs,
                    index * 8,
                    unsigned_rem_i64(combined, 1000000000),
                )
            else:
                carry: i64 = 0
                store_i64(limbs, index * 8, combined)
            if (
                index == ((after_last - 1) & 127)
                and index != first
                and load_i64(limbs, index * 8) == 0
            ):
                after_last = index
            if index == first:
                break
            index = (index - 1) & 127
        binary_exponent = binary_exponent - 29
        if carry != 0:
            radix = radix + 9
            first = (first - 1) & 127
            if first == after_last:
                after_last = (after_last - 1) & 127
                store_i64(
                    limbs,
                    ((after_last - 1) & 127) * 8,
                    load_i64(limbs, ((after_last - 1) & 127) * 8)
                    | load_i64(limbs, after_last * 8),
                )
            store_i64(limbs, first * 8, carry)

    while True:
        threshold_index: i64 = 0
        while threshold_index < 2:
            index = (first + threshold_index) & 127
            threshold: i64 = 9007199
            if threshold_index == 1:
                threshold: i64 = 254740991
            if index == after_last or load_i64(limbs, index * 8) < threshold:
                threshold_index: i64 = 2
                break
            if load_i64(limbs, index * 8) > threshold:
                break
            threshold_index = threshold_index + 1
        if threshold_index == 2 and radix == 18:
            break
        shift: i64 = 1
        if radix > 27:
            shift: i64 = 9
        binary_exponent = binary_exponent + shift
        carry: i64 = 0
        index = first
        while index != after_last:
            limb = load_i64(limbs, index * 8)
            discarded: i64 = limb & (_small_power2(shift) - 1)
            store_i64(
                limbs,
                index * 8,
                logical_shift_right_i64(limb, shift) + carry,
            )
            carry = logical_shift_right_i64(1000000000, shift) * discarded
            if index == first and load_i64(limbs, index * 8) == 0:
                first = (first + 1) & 127
                radix = radix - 9
            index = (index + 1) & 127
        if carry != 0:
            if ((after_last + 1) & 127) != first:
                store_i64(limbs, after_last * 8, carry)
                after_last = (after_last + 1) & 127
            else:
                store_i64(
                    limbs,
                    ((after_last - 1) & 127) * 8,
                    load_i64(limbs, ((after_last - 1) & 127) * 8) | 1,
                )

    assembled: float = 0.0
    assembled_count: i64 = 0
    while assembled_count < 2:
        index = (first + assembled_count) & 127
        if index == after_last:
            store_i64(limbs, after_last * 8, 0)
            after_last = (after_last + 1) & 127
        assembled = 1000000000.0 * assembled + i64_to_float(
            load_i64(limbs, index * 8)
        )
        assembled_count = assembled_count + 1
    if negative != 0:
        assembled = 0.0 - assembled

    precision_bits: i64 = 53
    denormal: i64 = 0
    available_bits: i64 = 1127 + binary_exponent
    if precision_bits > available_bits:
        precision_bits = available_bits
        if precision_bits < 0:
            precision_bits: i64 = 0
        denormal: i64 = 1

    fraction: float = 0.0
    bias: float = 0.0
    if precision_bits < 53:
        bias = pcc_scalbn(1.0, 105 - precision_bits)
        if negative != 0:
            bias = 0.0 - bias
        fraction = pcc_fmod(assembled, pcc_scalbn(1.0, 53 - precision_bits))
        assembled = assembled - fraction
        assembled = assembled + bias

    tail_index: i64 = (first + 2) & 127
    if tail_index != after_last:
        tail_limb: i64 = load_i64(limbs, tail_index * 8)
        more_tail: i64 = 0
        if ((tail_index + 1) & 127) != after_last:
            more_tail: i64 = 1
        sign_quarter: float = 0.25
        if negative != 0:
            sign_quarter = -0.25
        if tail_limb < 500000000 and (tail_limb != 0 or more_tail != 0):
            fraction = fraction + sign_quarter
        elif tail_limb > 500000000:
            fraction = fraction + 3.0 * sign_quarter
        elif tail_limb == 500000000:
            if more_tail == 0:
                fraction = fraction + 2.0 * sign_quarter
            else:
                fraction = fraction + 3.0 * sign_quarter
        if 53 - precision_bits >= 2 and pcc_fmod(fraction, 1.0) == 0.0:
            fraction = fraction + 1.0

    assembled = assembled + fraction
    assembled = assembled - bias
    if binary_exponent + 53 > 1019:
        if _absolute(assembled) >= 9007199254740992.0:
            if denormal != 0 and precision_bits == 1127 + binary_exponent:
                denormal: i64 = 0
            assembled = assembled * 0.5
            binary_exponent = binary_exponent + 1
    if binary_exponent + 53 > 1024 or (denormal != 0 and fraction != 0.0):
        pcc_errno_set(34)  # ERANGE
    return pcc_scalbn(assembled, binary_exponent)


@c_abi_export("pcc_numeric_hexadecimal")
def _hexadecimal(text, end_pointer, negative: i64) -> float:
    cursor = text
    significand: i64 = 0
    fraction: float = 0.0
    scale: float = 1.0
    got_tail: i64 = 0
    got_radix: i64 = 0
    got_digit: i64 = 0
    radix_position: i64 = 0
    digit_count: i64 = 0
    character: i64 = load_i8(cursor, 0) & 255
    while character == 48:
        got_digit: i64 = 1
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
    if character == 46:
        got_radix: i64 = 1
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
        while character == 48:
            got_digit: i64 = 1
            radix_position = radix_position - 1
            cursor = ptr_add(cursor, 1)
            character = load_i8(cursor, 0) & 255

    digit: i64 = _digit_value(character)
    while digit >= 0 or character == 46:
        if character == 46:
            if got_radix != 0:
                break
            radix_position = digit_count
            got_radix: i64 = 1
        else:
            got_digit: i64 = 1
            if digit_count < 8:
                significand = significand * 16 + digit
            elif digit_count < 14:
                scale = f64_div(scale, 16.0)
                fraction = fraction + i64_to_float(digit) * scale
            elif digit != 0 and got_tail == 0:
                fraction = fraction + 0.5 * scale
                got_tail: i64 = 1
            digit_count = digit_count + 1
        cursor = ptr_add(cursor, 1)
        character = load_i8(cursor, 0) & 255
        digit = _digit_value(character)
    if got_radix == 0:
        radix_position = digit_count
    while digit_count < 8:
        significand = significand * 16
        digit_count = digit_count + 1

    binary_exponent: i64 = 4 * radix_position - 32
    if character == 112 or character == 80:
        exponent_mark = cursor
        exponent_cursor = ptr_add(cursor, 1)
        exponent_negative: i64 = 0
        character = load_i8(exponent_cursor, 0) & 255
        if character == 45:
            exponent_negative: i64 = 1
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        elif character == 43:
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        exponent_value: i64 = 0
        exponent_digits: i64 = 0
        while character >= 48 and character <= 57:
            exponent_digits = exponent_digits + 1
            if exponent_value < 100000:
                exponent_value = exponent_value * 10 + character - 48
            exponent_cursor = ptr_add(exponent_cursor, 1)
            character = load_i8(exponent_cursor, 0) & 255
        if exponent_digits != 0:
            if exponent_negative != 0:
                exponent_value = 0 - exponent_value
            binary_exponent = binary_exponent + exponent_value
            cursor = exponent_cursor
        else:
            cursor = exponent_mark
    if ptr_is_null(end_pointer) == 0:
        store_ptr(end_pointer, 0, cursor)
    if significand == 0:
        if negative != 0:
            return -0.0
        return 0.0
    if binary_exponent > 1074:
        return _math_overflow(negative)
    if binary_exponent < -1180:
        return _math_underflow(negative)

    while significand < 2147483648:
        if fraction >= 0.5:
            significand = significand + significand + 1
            fraction = fraction + fraction - 1.0
        else:
            significand = significand + significand
            fraction = fraction + fraction
        binary_exponent = binary_exponent - 1

    precision_bits: i64 = 53
    available_bits: i64 = 32 + binary_exponent + 1074
    if precision_bits > available_bits:
        precision_bits = available_bits
        if precision_bits < 0:
            precision_bits: i64 = 0
    bias: float = 0.0
    if precision_bits < 53:
        bias = pcc_scalbn(1.0, 84 - precision_bits)
        if negative != 0:
            bias = 0.0 - bias
    if precision_bits < 32 and fraction != 0.0 and (significand & 1) == 0:
        significand = significand + 1
        fraction = 0.0
    sign_value: float = 1.0
    if negative != 0:
        sign_value = -1.0
    result: float = bias + sign_value * i64_to_float(significand)
    result = result + sign_value * fraction
    result = result - bias
    if result == 0.0:
        pcc_errno_set(34)  # ERANGE
    return pcc_scalbn(result, binary_exponent)


@c_abi_export("strtod")
def pcc_strtod(text, end_pointer) -> float:
    original = text
    if ptr_is_null(text) != 0:
        if ptr_is_null(end_pointer) == 0:
            store_ptr(end_pointer, 0, null())
        return 0.0
    while _is_space(load_i8(text, 0) & 255):
        text = ptr_add(text, 1)
    negative: i64 = 0
    if load_i8(text, 0) == 45:
        negative: i64 = 1
        text = ptr_add(text, 1)
    elif load_i8(text, 0) == 43:
        text = ptr_add(text, 1)

    number_start = text
    if _match_word(text, cstr("inf"), 3):
        end = ptr_add(text, 3)
        if _match_word(text, cstr("infinity"), 8):
            end = ptr_add(text, 8)
        if ptr_is_null(end_pointer) == 0:
            store_ptr(end_pointer, 0, end)
        infinity: float = _positive_infinity()
        if negative != 0:
            return 0.0 - infinity
        return infinity
    if _match_word(text, cstr("nan"), 3):
        end = ptr_add(text, 3)
        if load_i8(end, 0) == 40:
            payload = ptr_add(end, 1)
            payload_cursor = payload
            while True:
                character: i64 = load_i8(payload_cursor, 0) & 255
                if (
                    (character >= 48 and character <= 57)
                    or (character >= 65 and character <= 90)
                    or (character >= 97 and character <= 122)
                    or character == 95
                ):
                    payload_cursor = ptr_add(payload_cursor, 1)
                    continue
                if character == 41:
                    end = ptr_add(payload_cursor, 1)
                break
        if ptr_is_null(end_pointer) == 0:
            store_ptr(end_pointer, 0, end)
        return _not_a_number()

    # A hexadecimal prefix is committed only when at least one hexadecimal
    # digit exists on either side of the radix point.  Otherwise decimal
    # scanning consumes the leading zero and leaves the end pointer at 'x'.
    if load_i8(text, 0) == 48 and (
        load_i8(text, 1) == 120 or load_i8(text, 1) == 88
    ):
        hexadecimal_start = ptr_add(text, 2)
        first_hex: i64 = _digit_value(load_i8(hexadecimal_start, 0))
        if first_hex >= 0 or (
            load_i8(hexadecimal_start, 0) == 46
            and _digit_value(load_i8(hexadecimal_start, 1)) >= 0
        ):
            return _hexadecimal(hexadecimal_start, end_pointer, negative)
    fast_result = stack_alloc(8)
    if _decimal_fast(number_start, end_pointer, negative, fast_result) != 0:
        return load_f64(fast_result, 0)
    return _decimal(number_start, original, end_pointer, negative)


@c_abi_export("scalbn")
def pcc_scalbn(value: float, exponent: i64) -> float:
    return _scale_binary64(value, exponent, True)


@c_abi_typed_export("ldexp", "f64", ("f64", "i32"))
def pcc_ldexp(value: float, exponent: i64) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value) or value == 0.0:
        return value
    scaled: float = _scale_binary64(value, exponent, False)
    # Unlike the existing scalbn policy, a finite nonzero result (including
    # a subnormal) does not set errno, even when the scaling rounded.
    if _is_infinite(scaled) or scaled == 0.0:
        pcc_errno_set(34)
    return scaled


@c_abi_export("pcc_numeric_scale_binary64")
def _scale_binary64(value: float, exponent: i64, scalbn_errno: bool) -> float:
    # Native C callers pass the second parameter as i32. On the supported ABIs
    # the argument register is zero-extended; recover negative i32 values when
    # this pcc-Python definition is lowered with its internal i64 integer type.
    if exponent >= 2147483648 and exponent <= 4294967295:
        exponent = exponent - 4294967296
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value) or value == 0.0:
        return value

    absolute_bits: i64 = f64_bits(_absolute(value))
    biased_exponent: i64 = logical_shift_right_i64(absolute_bits, 52) & 2047
    input_exponent: i64 = biased_exponent - 1023
    if biased_exponent == 0:
        fraction_bits: i64 = absolute_bits & 4503599627370495
        highest_bit: i64 = -1
        while fraction_bits != 0:
            fraction_bits = logical_shift_right_i64(fraction_bits, 1)
            highest_bit = highest_bit + 1
        input_exponent = highest_bit - 1074
    target_exponent: i64 = input_exponent + exponent
    if target_exponent > 1023:
        if scalbn_errno:
            return _math_overflow(f64_signbit(value))
        return _math_overflow_value(f64_signbit(value))
    if target_exponent < -1075:
        if scalbn_errno:
            return _math_underflow(f64_signbit(value))
        return _math_underflow_value(f64_signbit(value))

    result: float = value
    # Port of musl scalbn: the 2**-969 pre-scaling keeps the final multiply
    # below 2**-53 in the subnormal range and therefore avoids double rounding.
    if exponent > 1023:
        result = result * 8.98846567431158e307
        exponent = exponent - 1023
        if exponent > 1023:
            result = result * 8.98846567431158e307
            exponent = exponent - 1023
            if exponent > 1023:
                exponent: i64 = 1023
    elif exponent < -1022:
        result = result * 2.004168360008973e-292
        exponent = exponent + 969
        if exponent < -1022:
            result = result * 2.004168360008973e-292
            exponent = exponent + 969
            if exponent < -1022:
                exponent: i64 = -1022
    factor_bits: i64 = (1023 + exponent) * 4503599627370496
    factor_slot = stack_alloc(8)
    store_i64(factor_slot, 0, factor_bits)
    scaled: float = result * load_f64(factor_slot, 0)
    if scalbn_errno and (
        _is_infinite(scaled)
        or scaled == 0.0
        or _absolute(scaled) < 2.2250738585072014e-308
    ):
        pcc_errno_set(34)  # ERANGE; the multiply owns the FP flag.
    return scaled


@c_abi_export("fabs")
def pcc_fabs(value: float) -> float:
    return _absolute(value)


@c_abi_export("copysign")
def pcc_copysign(value: float, sign_source: float) -> float:
    # A binary64 sign transfer is not floating-point arithmetic; keep the
    # magnitude and payload bits, including signaling NaNs, untouched.
    magnitude: i64 = f64_bits(value) & 9223372036854775807
    sign: i64 = f64_bits(sign_source) & -9223372036854775808
    return _float_from_bits(magnitude | sign)


@c_abi_export("nextafter")
def pcc_nextafter(value: float, toward: float) -> float:
    # C11 7.12.11.3/F.9.8.3: the adjacent binary64 value is exact and
    # independent of the current rounding direction.  Range exceptions are
    # still observable.  The errno convention matches the GNU/Linux real
    # provider: an exact zero origin raises underflow but preserves errno.
    if _is_nan(value) or _is_nan(toward):
        return value + toward
    if value == toward:
        return toward  # includes both signs of zero
    value_bits: i64 = f64_bits(value)
    sign: i64 = f64_signbit(value)
    if value == 0.0:
        sign = f64_signbit(toward)
        next_bits: i64 = 1
        if sign != 0:
            next_bits = -9223372036854775807
    else:
        next_bits = value_bits
        if (value < toward) == (sign == 0):
            next_bits = next_bits + 1
        else:
            next_bits = next_bits - 1
    magnitude: i64 = next_bits & 9223372036854775807
    if magnitude == 9218868437227405312 and not _is_infinite(value):
        pcc_errno_set(34)
        # The arithmetic witness raises overflow/inexact in every rounding
        # mode; its numerical result may be max finite in directed modes.
        signal: float = _math_overflow_value(sign)
        observed: i64 = f64_bits(signal) & 9223372036854775807
        if observed == 9218868437227405312 or observed == 9218868437227405311:
            return _float_from_bits(next_bits)
        return signal
    if magnitude < 4503599627370496:
        if value != 0.0:
            pcc_errno_set(34)
        # The witness is tiny and inexact even when the exact adjacent
        # result is nonzero. Its possible rounded magnitude is zero or one.
        signal = _math_underflow_value(sign)
        observed = f64_bits(signal) & 9223372036854775807
        if observed <= 1:
            return _float_from_bits(next_bits)
        return signal
    return _float_from_bits(next_bits)


@c_abi_export("trunc")
def pcc_trunc(value: float) -> float:
    # Clearing fraction bits rounds toward zero independently of the active
    # floating-point rounding mode, and preserves negative zero.
    bits: i64 = f64_bits(value)
    exponent: i64 = logical_shift_right_i64(bits, 52) & 2047
    if exponent == 2047:
        if (bits & 4503599627370495) != 0:
            return _nan_result(value)
        return value
    if exponent < 1023:
        return _float_from_bits(bits & -9223372036854775808)
    if exponent >= 1075:
        return value
    mask: i64 = -1 << (1075 - exponent)
    return _float_from_bits(bits & mask)


@c_abi_export("frexp")
def pcc_frexp(value: float, exponent_output) -> float:
    bits: i64 = f64_bits(value)
    exponent: i64 = logical_shift_right_i64(bits, 52) & 2047
    fraction: i64 = bits & 4503599627370495
    if exponent == 2047:
        store_i32(exponent_output, 0, 0)
        if fraction != 0:
            return _nan_result(value)
        return value
    if exponent == 0:
        if fraction == 0:
            store_i32(exponent_output, 0, 0)
            return value
        # Scaling a nonzero binary64 subnormal by 2**54 is exact. The
        # resulting normal exponent is corrected after extracting its bits.
        scaled: float = value * 18014398509481984.0
        bits = f64_bits(scaled)
        exponent = logical_shift_right_i64(bits, 52) & 2047
        store_i32(exponent_output, 0, exponent - 1076)
    else:
        store_i32(exponent_output, 0, exponent - 1022)
    return _float_from_bits((bits & -9218868437227405313) | 4602678819172646912)


@c_abi_export("modf")
def pcc_modf(value: float, integral_output) -> float:
    bits: i64 = f64_bits(value)
    exponent: i64 = logical_shift_right_i64(bits, 52) & 2047
    signed_zero: float = _float_from_bits(bits & -9223372036854775808)
    if exponent == 2047:
        if (bits & 4503599627370495) != 0:
            quiet: float = _nan_result(value)
            store_f64(integral_output, 0, quiet)
            return quiet
        store_f64(integral_output, 0, value)
        return signed_zero
    if exponent < 1023:
        store_f64(integral_output, 0, signed_zero)
        return value
    if exponent >= 1075:
        store_f64(integral_output, 0, value)
        return signed_zero
    integral: float = pcc_trunc(value)
    store_f64(integral_output, 0, integral)
    if f64_bits(integral) == bits:
        return signed_zero
    # For finite nonintegral |value| >= 1, Sterbenz's lemma guarantees
    # this subtraction is exact in every rounding mode.
    return value - integral


@c_abi_export("floor")
def pcc_floor(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0 or _is_infinite(value):
        return value
    absolute: float = _absolute(value)
    # Every binary64 value at or above 2**52 is already integral.
    if absolute >= 4503599627370496.0:
        return value
    truncated: i64 = float_to_i64(value)
    result: float = i64_to_float(truncated)
    if value < result:
        result = result - 1.0
    return result


@c_abi_export("ceil")
def pcc_ceil(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0 or _is_infinite(value):
        return value
    if _absolute(value) >= 4503599627370496.0:
        return value
    truncated: i64 = float_to_i64(value)
    result: float = i64_to_float(truncated)
    if result < value:
        result = result + 1.0
    if result == 0.0 and f64_signbit(value) != 0:
        return -0.0
    return result


@c_abi_export("pcc_numeric_round_ties_even")
def _round_ties_even(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0 or _is_infinite(value):
        return value
    absolute: float = _absolute(value)
    if absolute >= 4503599627370496.0:
        return value
    lower: float = pcc_floor(value)
    fraction: float = value - lower
    rounded: float = lower
    if fraction > 0.5:
        rounded = lower + 1.0
    elif fraction == 0.5:
        lower_integer: i64 = float_to_i64(lower)
        if (lower_integer & 1) != 0:
            rounded = lower + 1.0
    if rounded == 0.0 and f64_signbit(value) != 0:
        return -0.0
    return rounded


@c_abi_export("rint")
def pcc_rint(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0 or _is_infinite(value):
        return value
    absolute: float = _absolute(value)
    if absolute >= 4503599627370496.0:
        return value
    # musl's add/subtract-toint construction delegates the decision to the
    # active hardware rounding mode and naturally raises FE_INEXACT for a
    # finite non-integral operand.  LLVM's strict (non-fast-math) fadd/fsub
    # preserve these operations in both native backends.
    to_integer: float = 4503599627370496.0
    rounded: float = 0.0
    if f64_signbit(value) != 0:
        rounded = value - to_integer
        rounded = rounded + to_integer
    else:
        rounded = value + to_integer
        rounded = rounded - to_integer
    if rounded == 0.0:
        if f64_signbit(value) != 0:
            return -0.0
        return 0.0
    return rounded


@c_abi_export("sqrt")
def pcc_sqrt(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0:
        return value
    if value < 0.0:
        return _math_invalid(value)
    if _is_infinite(value):
        return value

    # Normalize to [1, 4), solve there, then restore the even binary exponent.
    # This keeps Newton's iteration away from overflow and subnormal underflow.
    scaled: float = value
    scale: float = 1.0
    while scaled >= 4.0:
        scaled = scaled * 0.25
        scale = scale * 2.0
    while scaled < 1.0:
        scaled = scaled * 4.0
        scale = scale * 0.5
    estimate: float = 0.5 * (scaled + 1.0)
    iteration: i64 = 0
    while iteration < 8:
        estimate = 0.5 * (estimate + f64_div(scaled, estimate))
        iteration = iteration + 1

    # Newton converges to one of the two binary64 values around the exact
    # root. Select between adjacent candidates using an error-free split of
    # the lower candidate's square, rather than inheriting the iteration's
    # final rounding direction (sqrt(2) is the canonical counterexample).
    quotient: float = f64_div(scaled, estimate)
    lower: float = estimate
    if quotient < lower:
        lower = quotient
    lower_bits: i64 = f64_bits(lower)
    upper_slot = stack_alloc(8)
    store_i64(upper_slot, 0, lower_bits + 1)
    upper: float = load_f64(upper_slot, 0)
    split: float = 134217729.0 * lower
    large_part: float = split - lower
    lower_high: float = split - large_part
    lower_low: float = lower - lower_high
    product: float = lower * lower
    product_error: float = (
        (lower_high * lower_high - product)
        + 2.0 * lower_high * lower_low
        + lower_low * lower_low
    )
    residual: float = (scaled - product) - product_error
    step: float = upper - lower
    midpoint_delta: float = lower * step + 0.25 * step * step
    if residual > midpoint_delta:
        estimate = upper
    elif residual < midpoint_delta:
        estimate = lower
    elif (lower_bits & 1) != 0:
        estimate = upper
    else:
        estimate = lower
    return estimate * scale


@c_abi_export("hypot")
def pcc_hypot(left: float, right: float) -> float:
    a: float = _absolute(left)
    b: float = _absolute(right)
    if _is_infinite(a) or _is_infinite(b):
        if _is_signaling_nan(left):
            _nan_result(left)
        if _is_signaling_nan(right):
            _nan_result(right)
        return _positive_infinity()
    if _is_nan(a) or _is_nan(b):
        return a + b
    if b > a:
        temporary: float = a
        a = b
        b = temporary
    if a == 0.0:
        return 0.0
    if b == 0.0:
        return a
    ratio: float = f64_div(b, a)
    root: float = pcc_sqrt(1.0 + ratio * ratio)
    maximum: float = _float_from_bits(9218868437227405311)
    if a > f64_div(maximum, root):
        return _math_overflow(0)
    result: float = a * root
    if _is_infinite(result) or (
        result != 0.0 and result < 2.2250738585072014e-308
    ):
        pcc_errno_set(34)  # ERANGE; the arithmetic owns the matching FP flag.
    return result


@c_abi_export("exp")
def pcc_exp(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value):
        if f64_signbit(value) != 0:
            return 0.0
        return value
    if value > 709.782712893384:
        return _math_overflow(0)
    if value < -745.1332191019411:
        return _math_underflow(0)

    # Range reduction is a ties-to-even algorithmic step and must not inherit
    # the caller's directed mode as public rint does.
    nearest: float = _round_ties_even(value * 1.4426950408889634)
    exponent: i64 = float_to_i64(nearest)
    reduced: float = value - nearest * 0.6931471803691238
    reduced = reduced - nearest * 1.9082149292705877e-10

    # exp(reduced), |reduced| <= log(2)/2. Eighteen Taylor terms put the
    # truncation error below binary64 rounding noise on this compact interval.
    term: float = 1.0
    total: float = 1.0
    index: i64 = 1
    while index <= 18:
        term = f64_div(term * reduced, i64_to_float(index))
        total = total + term
        index = index + 1
    result: float = pcc_scalbn(total, exponent)
    if result != 0.0 and _absolute(result) < 2.2250738585072014e-308:
        pcc_errno_set(34)  # ERANGE for a finite subnormal result.
    return result


@c_abi_export("exp2")
def pcc_exp2(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value):
        if f64_signbit(value) != 0:
            return 0.0
        return value
    if value >= 1024.0:
        return _math_overflow(0)
    if value <= -1075.0:
        return _math_underflow(0)
    if _absolute(value) < 5.551115123125783e-17:
        # Same binary64 rounded side of one for |x| < 2**-54, without
        # a spurious underflow from multiplying a tiny x by log(2).
        return 1.0 + value

    nearest: float = _round_ties_even(value)
    exponent: i64 = float_to_i64(nearest)
    fraction: float = value - nearest
    if fraction == 0.0:
        # Exact powers include subnormals down to 2**-1074. IEC 60559
        # default handling requires no underflow/inexact for exact results.
        return _scale_binary64(1.0, exponent, False)

    # Reduce in base two, rather than rounding the full x*log(2) product.
    # Horner form avoids underflowing powers of small nonzero fractions.
    reduced: float = fraction * 0.6931471803691238
    reduced = reduced + fraction * 1.9082149292705877e-10
    series: float = 1.0
    index: i64 = 18
    while index > 0:
        series = 1.0 + f64_div(reduced * series, i64_to_float(index))
        index = index - 1
    result: float = _scale_binary64(series, exponent, False)
    # Linux libm sets errno for a result rounded to zero but not for an
    # inexact finite nonzero subnormal. Actual scaling owns the FP flags.
    if result == 0.0:
        pcc_errno_set(34)
    elif result < 2.2250738585072014e-308:
        # A noninteger exponent cannot have an exact binary64 dyadic
        # result. Rounded mantissa scaling can nevertheless be exact.
        # The probe rounds to zero or one minsubnormal. Subtract and
        # add it on the exact subnormal integer grid, retaining bits.
        probe: float = result * result
        result = (result - probe) + probe
    return result


@c_abi_export("log")
def pcc_log(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0:
        return _math_divzero(1)
    if value < 0.0:
        return _math_invalid(value)
    if _is_infinite(value):
        return value

    # Bring the mantissa close to one. The atanh identity below then has
    # |z| <= 0.172, so a short odd series is accurate over all exponents.
    mantissa: float = value
    exponent: i64 = 0
    while mantissa >= 1.4142135623730951:
        mantissa = mantissa * 0.5
        exponent = exponent + 1
    while mantissa < 0.7071067811865476:
        mantissa = mantissa * 2.0
        exponent = exponent - 1
    z: float = f64_div(mantissa - 1.0, mantissa + 1.0)
    z_squared: float = z * z
    term = z
    series: float = z
    divisor: i64 = 3
    while divisor <= 31:
        term = term * z_squared
        series = series + f64_div(term, i64_to_float(divisor))
        divisor = divisor + 2
    result: float = 2.0 * series
    exponent_float: float = i64_to_float(exponent)
    result = result + exponent_float * 0.6931471803691238
    return result + exponent_float * 1.9082149292705877e-10


@c_abi_export("log2")
def pcc_log2(value: float) -> float:
    # Reuse log's domain/NaN/errno behavior before normalization. Reducing
    # first avoids multiplying a rounded large log and makes powers of two
    # exact, including every subnormal power down to 2**-1074.
    if _is_nan(value) or value <= 0.0 or _is_infinite(value):
        return pcc_log(value)
    mantissa: float = value
    exponent: i64 = 0
    while mantissa >= 1.4142135623730951:
        mantissa = mantissa * 0.5
        exponent = exponent + 1
    while mantissa < 0.7071067811865476:
        mantissa = mantissa * 2.0
        exponent = exponent - 1
    return i64_to_float(exponent) + pcc_log(mantissa) * 1.4426950408889634


@c_abi_export("log10")
def pcc_log10(value: float) -> float:
    if _is_nan(value) or value <= 0.0 or _is_infinite(value):
        return pcc_log(value)
    mantissa: float = value
    exponent: i64 = 0
    while mantissa >= 1.4142135623730951:
        mantissa = mantissa * 0.5
        exponent = exponent + 1
    while mantissa < 0.7071067811865476:
        mantissa = mantissa * 2.0
        exponent = exponent - 1
    # Split log10(2) keeps the exponent contribution's low part through the
    # addition to the reduced logarithm (the fdlibm split constants).
    exponent_float: float = i64_to_float(exponent)
    reduced: float = pcc_log(mantissa) * 0.4342944819032518
    return exponent_float * 0.30102999566361177 + (
        reduced + exponent_float * 3.694239077158931e-13
    )


# The Payne-Hanek reducer below is a freestanding pcc-Python port of fdlibm's
# e_rem_pio2.c and k_rem_pio2.c (also carried by musl/msun).
#
# Copyright (C) 1993 by Sun Microsystems, Inc. All rights reserved.
# Developed at SunSoft, a Sun Microsystems, Inc. business.
# Permission to use, copy, modify, and distribute this software is freely
# granted, provided that this notice is preserved.


@c_abi_export("pcc_numeric_two_over_pi_digit")
def _two_over_pi_digit(index: i64) -> i64:
    # 396 hexadecimal digits (1584 bits) of 2/pi, in 24-bit chunks. Keeping
    # the table as an ASCII C literal avoids managed global list ownership.
    table = cstr("A2F9836E4E441529FC2757D1F534DDC0DB6295993C439041FE5163ABDEBBC561B7246E3A424DD2E006492EEA09D1921CFE1DEB1CB129A73EE88235F52EBB4484E99C7026B45F7E413991D639835339F49C845F8BBDF9283B1FF897FFDE05980FEF2F118B5A0A6D1F6D367ECF27CB09B74F463F669E5FEA2D7527BAC7EBE5F17B3D0739F78A5292EA6BFB5FB11F8D5D0856033046FC7B6BABF0CFBC209AF4361DA9E391615EE61B086599855F14A068408DFFD8804D73273106061556CA73A8C960E27BC08C6B")
    offset: i64 = index * 6
    value: i64 = 0
    cursor: i64 = 0
    while cursor < 6:
        character: i64 = load_i8(table, offset + cursor)
        digit: i64 = character - 48
        if character >= 65:
            digit = character - 55
        value = value * 16 | digit
        cursor = cursor + 1
    return value


@c_abi_export("pcc_numeric_pio2_chunk")
def _pio2_chunk(index: i64) -> float:
    if index == 0:
        return 1.57079625129699707031
    if index == 1:
        return 7.54978941586159635335e-08
    if index == 2:
        return 5.39030252995776476554e-15
    if index == 3:
        return 3.28200341580791294123e-22
    return 1.27065575308067607349e-29


@c_abi_export("pcc_numeric_kernel_rem_pio2")
def _kernel_rem_pio2(x_values, count: i64, exponent: i64, output) -> i64:
    # This is fdlibm's double-precision (prec=2, jk=4) kernel. All scratch
    # arrays are raw stack storage, so argument reduction has no runtime/GC
    # dependency even when called during early bootstrap.
    q_values = stack_alloc(160)
    f_values = stack_alloc(160)
    iq_values = stack_alloc(160)
    fq_values = stack_alloc(160)
    jx: i64 = count - 1
    jk: i64 = 4
    jp: i64 = 4
    jv: i64 = _floor_div_positive(exponent - 3, 24)
    if jv < 0:
        jv: i64 = 0
    q0: i64 = exponent - 24 * (jv + 1)

    table_index: i64 = jv - jx
    maximum: i64 = jx + jk
    index: i64 = 0
    while index <= maximum:
        table_value: float = 0.0
        if table_index >= 0:
            table_value = i64_to_float(_two_over_pi_digit(table_index))
        store_f64(f_values, index * 8, table_value)
        index = index + 1
        table_index = table_index + 1

    index: i64 = 0
    while index <= jk:
        product: float = 0.0
        component: i64 = 0
        while component <= jx:
            product = product + load_f64(x_values, component * 8) * load_f64(
                f_values, (jx + index - component) * 8
            )
            component = component + 1
        store_f64(q_values, index * 8, product)
        index = index + 1

    jz: i64 = jk
    quotient: float = 0.0
    integer_part: i64 = 0
    high_half: i64 = 0
    while True:
        index: i64 = 0
        source_index: i64 = jz
        quotient = load_f64(q_values, jz * 8)
        while source_index > 0:
            carry_float: float = i64_to_float(
                float_to_i64(5.9604644775390625e-08 * quotient)
            )
            chunk: i64 = float_to_i64(
                quotient - 16777216.0 * carry_float
            )
            store_i64(iq_values, index * 8, chunk)
            quotient = load_f64(q_values, (source_index - 1) * 8) + carry_float
            index = index + 1
            source_index = source_index - 1

        quotient = pcc_scalbn(quotient, q0)
        quotient = quotient - 8.0 * pcc_floor(quotient * 0.125)
        integer_part = float_to_i64(quotient)
        quotient = quotient - i64_to_float(integer_part)
        high_half: i64 = 0
        if q0 > 0:
            last_chunk: i64 = load_i64(iq_values, (jz - 1) * 8)
            upper: i64 = logical_shift_right_i64(last_chunk, 24 - q0)
            integer_part = integer_part + upper
            last_chunk = last_chunk - upper * _small_power2(24 - q0)
            store_i64(iq_values, (jz - 1) * 8, last_chunk)
            high_half = logical_shift_right_i64(last_chunk, 23 - q0)
        elif q0 == 0:
            high_half = logical_shift_right_i64(
                load_i64(iq_values, (jz - 1) * 8), 23
            )
        elif quotient >= 0.5:
            high_half: i64 = 2

        if high_half > 0:
            integer_part = integer_part + 1
            carry: i64 = 0
            index: i64 = 0
            while index < jz:
                chunk = load_i64(iq_values, index * 8)
                if carry == 0:
                    if chunk != 0:
                        carry: i64 = 1
                        chunk = 16777216 - chunk
                else:
                    chunk = 16777215 - chunk
                store_i64(iq_values, index * 8, chunk)
                index = index + 1
            if q0 == 1:
                chunk = load_i64(iq_values, (jz - 1) * 8) & 8388607
                store_i64(iq_values, (jz - 1) * 8, chunk)
            elif q0 == 2:
                chunk = load_i64(iq_values, (jz - 1) * 8) & 4194303
                store_i64(iq_values, (jz - 1) * 8, chunk)
            if high_half == 2:
                quotient = 1.0 - quotient
                if carry != 0:
                    quotient = quotient - pcc_scalbn(1.0, q0)

        recompute: i64 = 0
        if quotient == 0.0:
            combined: i64 = 0
            index = jz - 1
            while index >= jk:
                combined = combined | load_i64(iq_values, index * 8)
                index = index - 1
            if combined == 0:
                extra: i64 = 1
                while load_i64(iq_values, (jk - extra) * 8) == 0:
                    extra = extra + 1
                index = jz + 1
                while index <= jz + extra:
                    digit_index: i64 = jv + index
                    store_f64(
                        f_values,
                        (jx + index) * 8,
                        i64_to_float(_two_over_pi_digit(digit_index)),
                    )
                    product = 0.0
                    component: i64 = 0
                    while component <= jx:
                        product = product + load_f64(
                            x_values, component * 8
                        ) * load_f64(
                            f_values, (jx + index - component) * 8
                        )
                        component = component + 1
                    store_f64(q_values, index * 8, product)
                    index = index + 1
                jz = jz + extra
                recompute: i64 = 1
        if recompute != 0:
            continue
        break

    if quotient == 0.0:
        jz = jz - 1
        q0 = q0 - 24
        while load_i64(iq_values, jz * 8) == 0:
            jz = jz - 1
            q0 = q0 - 24
    else:
        quotient = pcc_scalbn(quotient, 0 - q0)
        if quotient >= 16777216.0:
            carry_float = i64_to_float(
                float_to_i64(5.9604644775390625e-08 * quotient)
            )
            store_i64(
                iq_values,
                jz * 8,
                float_to_i64(quotient - 16777216.0 * carry_float),
            )
            jz = jz + 1
            q0 = q0 + 24
            store_i64(iq_values, jz * 8, float_to_i64(carry_float))
        else:
            store_i64(iq_values, jz * 8, float_to_i64(quotient))

    weight: float = pcc_scalbn(1.0, q0)
    index = jz
    while index >= 0:
        store_f64(
            q_values,
            index * 8,
            weight * i64_to_float(load_i64(iq_values, index * 8)),
        )
        weight = weight * 5.9604644775390625e-08
        index = index - 1

    index = jz
    while index >= 0:
        product = 0.0
        component: i64 = 0
        while component <= jp and component <= jz - index:
            product = product + _pio2_chunk(component) * load_f64(
                q_values, (index + component) * 8
            )
            component = component + 1
        store_f64(fq_values, (jz - index) * 8, product)
        index = index - 1

    remainder: float = 0.0
    index = jz
    while index >= 0:
        remainder = remainder + load_f64(fq_values, index * 8)
        index = index - 1
    tail: float = load_f64(fq_values, 0) - remainder
    index: i64 = 1
    while index <= jz:
        tail = tail + load_f64(fq_values, index * 8)
        index = index + 1
    if high_half != 0:
        remainder = 0.0 - remainder
        tail = 0.0 - tail
    store_f64(output, 0, remainder)
    store_f64(output, 8, tail)
    return integer_part & 7


@c_abi_export("pcc_numeric_large_rem_pio2")
def _large_rem_pio2(value: float, output) -> i64:
    absolute: float = _absolute(value)
    bits: i64 = f64_bits(absolute)
    biased_exponent: i64 = logical_shift_right_i64(bits, 52) & 2047
    exponent: i64 = biased_exponent - 1046
    scaled: float = pcc_scalbn(absolute, 0 - exponent)
    pieces = stack_alloc(24)
    index: i64 = 0
    while index < 2:
        piece: float = pcc_floor(scaled)
        store_f64(pieces, index * 8, piece)
        scaled = (scaled - piece) * 16777216.0
        index = index + 1
    store_f64(pieces, 16, scaled)
    count: i64 = 3
    while count > 1 and load_f64(pieces, (count - 1) * 8) == 0.0:
        count = count - 1
    quadrant: i64 = _kernel_rem_pio2(pieces, count, exponent, output)
    if f64_signbit(value) != 0:
        store_f64(output, 0, 0.0 - load_f64(output, 0))
        store_f64(output, 8, 0.0 - load_f64(output, 8))
        return 0 - quadrant
    return quadrant


@c_abi_export("pcc_numeric_trig_reduce")
def _trig_reduce(value: float, output) -> i64:
    absolute: float = _absolute(value)
    if absolute <= 0.7853981633974483:
        store_f64(output, 0, value)
        store_f64(output, 8, 0.0)
        return 0
    if absolute >= 1048576.0:
        return _large_rem_pio2(value, output)

    quadrant_float: float = pcc_floor(
        absolute * 0.6366197723675814 + 0.5
    )
    quadrant: i64 = float_to_i64(quadrant_float)
    remainder: float = absolute - quadrant_float * 1.5707963267341256
    correction: float = quadrant_float * 6.077100506506192e-11
    head: float = remainder - correction
    input_exponent: i64 = (
        logical_shift_right_i64(f64_bits(absolute), 52) & 2047
    )
    head_exponent: i64 = (
        logical_shift_right_i64(f64_bits(_absolute(head)), 52) & 2047
    )
    if input_exponent - head_exponent > 16:
        temporary: float = remainder
        correction = quadrant_float * 6.077100506303966e-11
        remainder = temporary - correction
        correction = (
            quadrant_float * 2.0222662487959506e-21
            - ((temporary - remainder) - correction)
        )
        head = remainder - correction
        head_exponent = (
            logical_shift_right_i64(f64_bits(_absolute(head)), 52) & 2047
        )
        if input_exponent - head_exponent > 49:
            temporary = remainder
            correction = quadrant_float * 2.0222662487111665e-21
            remainder = temporary - correction
            correction = (
                quadrant_float * 8.4784276603689e-32
                - ((temporary - remainder) - correction)
            )
            head = remainder - correction
    tail: float = (remainder - head) - correction
    if f64_signbit(value) != 0:
        head = 0.0 - head
        tail = 0.0 - tail
        quadrant = 0 - quadrant
    store_f64(output, 0, head)
    store_f64(output, 8, tail)
    return quadrant


@c_abi_export("pcc_numeric_kernel_sin")
def _kernel_sin(value: float, tail: float) -> float:
    squared: float = value * value
    fourth: float = squared * squared
    polynomial: float = 8.333333333322489e-03
    polynomial = polynomial + squared * (
        -1.984126982985795e-04 + squared * 2.7557313707070068e-06
    )
    polynomial = polynomial + squared * fourth * (
        -2.5050760253406863e-08 + squared * 1.5896909952115501e-10
    )
    cubic: float = squared * value
    if tail == 0.0:
        return value + cubic * (-1.6666666666666632e-01 + squared * polynomial)
    return value - (
        (squared * (0.5 * tail - cubic * polynomial) - tail)
        - cubic * -1.6666666666666632e-01
    )


@c_abi_export("pcc_numeric_kernel_cos")
def _kernel_cos(value: float, tail: float) -> float:
    squared: float = value * value
    fourth: float = squared * squared
    polynomial: float = squared * (
        4.16666666666666e-02
        + squared * (-1.388888888887411e-03 + squared * 2.480158728947673e-05)
    )
    polynomial = polynomial + fourth * fourth * (
        -2.7557314351390663e-07
        + squared * (2.087572321298175e-09 + squared * -1.1359647557788195e-11)
    )
    half_squared: float = 0.5 * squared
    leading: float = 1.0 - half_squared
    return leading + (
        ((1.0 - leading) - half_squared)
        + (squared * polynomial - value * tail)
    )


@c_abi_export("sin")
def pcc_sin(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value):
        return _math_invalid(value)
    if value == 0.0:
        return value
    reduction = stack_alloc(16)
    quadrant: i64 = _trig_reduce(value, reduction)
    reduced: float = load_f64(reduction, 0)
    tail: float = load_f64(reduction, 8)
    lane: i64 = quadrant & 3
    if lane == 0:
        return _kernel_sin(reduced, tail)
    if lane == 1:
        return _kernel_cos(reduced, tail)
    if lane == 2:
        return 0.0 - _kernel_sin(reduced, tail)
    return 0.0 - _kernel_cos(reduced, tail)


@c_abi_export("cos")
def pcc_cos(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value):
        return _math_invalid(value)
    reduction = stack_alloc(16)
    quadrant: i64 = _trig_reduce(value, reduction)
    reduced: float = load_f64(reduction, 0)
    tail: float = load_f64(reduction, 8)
    lane: i64 = quadrant & 3
    if lane == 0:
        return _kernel_cos(reduced, tail)
    if lane == 1:
        return 0.0 - _kernel_sin(reduced, tail)
    if lane == 2:
        return 0.0 - _kernel_cos(reduced, tail)
    return _kernel_sin(reduced, tail)


@c_abi_export("tan")
def pcc_tan(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value):
        return _math_invalid(value)
    if value == 0.0:
        return value
    reduction = stack_alloc(16)
    quadrant: i64 = _trig_reduce(value, reduction)
    reduced: float = load_f64(reduction, 0)
    tail: float = load_f64(reduction, 8)
    sine: float = _kernel_sin(reduced, tail)
    cosine: float = _kernel_cos(reduced, tail)
    # A single high/low Payne-Hanek reduction retains the tiny remainder
    # near odd multiples of pi/2, unlike reducing two independent calls.
    if (quadrant & 1) != 0:
        return f64_div(0.0 - cosine, sine)
    return f64_div(sine, cosine)


@c_abi_export("pcc_numeric_atan_positive")
def _atan_positive(value: float) -> float:
    identifier: i64 = -1
    transformed: float = value
    if value < 0.4375:
        identifier: i64 = -1
    elif value < 1.1875:
        if value < 0.6875:
            identifier: i64 = 0
            transformed = f64_div(2.0 * value - 1.0, 2.0 + value)
        else:
            identifier: i64 = 1
            transformed = f64_div(value - 1.0, value + 1.0)
    elif value < 2.4375:
        identifier: i64 = 2
        transformed = f64_div(value - 1.5, 1.0 + 1.5 * value)
    else:
        identifier: i64 = 3
        transformed = f64_div(-1.0, value)

    squared: float = transformed * transformed
    fourth: float = squared * squared
    even: float = 1.6285820115365782e-02
    even = 4.976877994615932e-02 + fourth * even
    even = 6.661073137387531e-02 + fourth * even
    even = 9.090887133436507e-02 + fourth * even
    even = 1.4285714272503466e-01 + fourth * even
    even = 3.333333333333293e-01 + fourth * even
    even = squared * even
    odd: float = -3.6531572744216916e-02
    odd = -5.8335701337905735e-02 + fourth * odd
    odd = -7.69187620504483e-02 + fourth * odd
    odd = -1.1111110405462356e-01 + fourth * odd
    odd = -1.9999999999876483e-01 + fourth * odd
    odd = fourth * odd
    correction: float = transformed * (even + odd)
    if identifier < 0:
        return transformed - correction
    high: float = 0.4636476090008061
    low: float = 2.2698777452961687e-17
    if identifier == 1:
        high = 0.7853981633974483
        low = 3.061616997868383e-17
    elif identifier == 2:
        high = 0.982793723247329
        low = 1.3903311031230998e-17
    elif identifier == 3:
        high = 1.5707963267948966
        low = 6.123233995736766e-17
    return high - ((correction - low) - transformed)


@c_abi_export("atan")
def pcc_atan(value: float) -> float:
    # Share the existing fdlibm positive-argument kernel. A signed zero
    # must survive unchanged; NaN arithmetic keeps its payload/invalid flag.
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0:
        return value
    angle: float = _atan_positive(_absolute(value))
    return pcc_copysign(angle, value)


@c_abi_export("asin")
def pcc_asin(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    magnitude: float = _absolute(value)
    if magnitude > 1.0:
        return _math_invalid(value)
    if value == 0.0:
        return value
    if magnitude == 1.0:
        return pcc_copysign(1.5707963267948966, value)
    # Factoring 1-x*x retains the small factor near both endpoints.
    # The finite ratio is bounded even at the nearest in-domain binary64.
    root: float = pcc_sqrt((1.0 - magnitude) * (1.0 + magnitude))
    angle: float = _atan_positive(f64_div(magnitude, root))
    return pcc_copysign(angle, value)


@c_abi_export("acos")
def pcc_acos(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _absolute(value) > 1.0:
        return _math_invalid(value)
    if value == 1.0:
        return 0.0
    if value == -1.0:
        return 3.141592653589793
    if value == 0.0:
        return 1.5707963267948966
    # Half-angle forms avoid subtracting nearly equal angles near +1
    # and avoid atan2(y,x)'s overflowing ratio when x is tiny.
    if value > 0.0:
        root: float = pcc_sqrt(f64_div(1.0 - value, 1.0 + value))
        return 2.0 * _atan_positive(root)
    root = pcc_sqrt(f64_div(1.0 + value, 1.0 - value))
    return 3.141592653589793 - 2.0 * _atan_positive(root)


@c_abi_export("pcc_numeric_acosh_log")
def _acosh_log(value: float) -> float:
    # Private positive normal log kernel for acosh. Normalize as in log,
    # but Horner evaluation avoids forming tiny z**31 intermediates and
    # reduces repeated rounding of the leading full-magnitude sum.
    mantissa: float = value
    exponent: i64 = 0
    while mantissa >= 1.4142135623730951:
        mantissa = mantissa * 0.5
        exponent = exponent + 1
    while mantissa < 0.7071067811865476:
        mantissa = mantissa * 2.0
        exponent = exponent - 1
    z: float = f64_div(mantissa - 1.0, mantissa + 1.0)
    z_squared: float = z * z
    series: float = f64_div(1.0, 31.0)
    divisor: i64 = 29
    while divisor >= 3:
        series = f64_div(1.0, i64_to_float(divisor)) + z_squared * series
        divisor = divisor - 2
    reduced: float = (2.0 * z) * (1.0 + z_squared * series)
    exponent_float: float = i64_to_float(exponent)
    return exponent_float * 0.6931471803691238 + (
        reduced + exponent_float * 1.9082149292705877e-10
    )


@c_abi_export("pcc_numeric_expm1_reduced")
def _expm1_reduced(value: float) -> float:
    # Horner form of expm1(r)/r on |r| <= log(2)/2; eighteen
    # Taylor terms have a truncation bound below binary64 noise.
    polynomial: float = 1.0
    divisor: i64 = 18
    while divisor >= 2:
        polynomial = 1.0 + f64_div(value * polynomial, i64_to_float(divisor))
        divisor = divisor - 1
    return value * polynomial


@c_abi_export("expm1")
def pcc_expm1(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value):
        if f64_signbit(value) != 0:
            return -1.0
        return value
    if value == 0.0:
        return value
    magnitude: float = _absolute(value)
    if magnitude < 2.2250738585072014e-308:
        # The product raises underflow for the inexact tiny result. Under
        # upward rounding it can round to +minsubnormal and cancel the
        # smallest negative input; retain that input's sign/value rather
        # than manufacture a positive zero.
        tiny: float = value + value * value
        if tiny == 0.0:
            return value
        return tiny
    if magnitude < 5.551115123125783e-17:
        return value
    if value < -37.5:
        return -1.0
    if value > 709.782712893384:
        return _math_overflow(0)

    nearest: float = _round_ties_even(value * 1.4426950408889634)
    exponent: i64 = float_to_i64(nearest)
    reduced: float = (value - nearest * 0.6931471803691238) - nearest * 1.9082149292705877e-10
    delta: float = _expm1_reduced(reduced)
    # Reconstruction in the original expm1 domain avoids cancellation
    # around zero and the two adjoining power-of-two intervals.
    if exponent == 0:
        return delta
    if exponent == 1:
        return 1.0 + 2.0 * delta
    if exponent == -1:
        return 0.5 * (delta - 1.0)
    if exponent >= -53 and exponent <= 53:
        factor: float = pcc_scalbn(1.0, exponent)
        return (factor - 1.0) + factor * delta
    return pcc_scalbn(1.0 + delta, exponent) - 1.0


@c_abi_export("pcc_numeric_hyperbolic_overflow")
def _hyperbolic_overflow(negative: i64) -> float:
    # Overflow still raises FE_OVERFLOW/INEXACT under directed rounding,
    # but glibc's sinh/cosh range errno is reported only for an infinity,
    # not a finite saturated result.
    result: float = _math_overflow_value(negative)
    if _is_infinite(result):
        pcc_errno_set(34)
    return result


@c_abi_export("pcc_numeric_hyperbolic_large")
def _hyperbolic_large(magnitude: float) -> float:
    # sinh/cosh are approximately exp(x)/2 here. The squared half
    # argument avoids forming the overflowing exp(x) intermediate.
    half: float = 1.0 + pcc_expm1(0.5 * magnitude)
    return (0.5 * half) * half


@c_abi_export("sinh")
def pcc_sinh(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value) or value == 0.0:
        return value
    magnitude: float = _absolute(value)
    result: float = magnitude
    if magnitude < 2.2250738585072014e-308:
        result = magnitude + magnitude * magnitude
    elif magnitude < 3.725290298461914e-9:
        result = magnitude
    elif magnitude > 710.4758600739439:
        return _hyperbolic_overflow(f64_signbit(value))
    elif magnitude >= 22.0:
        # Keep the signed overflow's rounding direction at the actual multiply.
        half: float = 1.0 + pcc_expm1(0.5 * magnitude)
        result = pcc_copysign(0.5 * half, value) * half
        if _is_infinite(result):
            pcc_errno_set(34)
        return result
    else:
        delta: float = pcc_expm1(magnitude)
        result = 0.5 * (delta + f64_div(delta, 1.0 + delta))
    return pcc_copysign(result, value)


@c_abi_export("cosh")
def pcc_cosh(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    magnitude: float = _absolute(value)
    if _is_infinite(magnitude):
        return magnitude
    if magnitude < 7.450580596923828e-9:
        return 1.0
    if magnitude > 710.4758600739439:
        return _hyperbolic_overflow(0)
    if magnitude >= 22.0:
        result: float = _hyperbolic_large(magnitude)
        if _is_infinite(result):
            pcc_errno_set(34)
        return result
    delta: float = pcc_expm1(magnitude)
    return 1.0 + f64_div(delta * delta, 2.0 * (1.0 + delta))


@c_abi_export("tanh")
def pcc_tanh(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0:
        return value
    magnitude: float = _absolute(value)
    result: float = magnitude
    if magnitude < 2.2250738585072014e-308:
        result = magnitude - magnitude * magnitude
    elif magnitude < 5.551115123125783e-17:
        # A signed tiny multiplication preserves the rounding-dependent
        # underflow at -DBL_MIN; the result differs by at most one ulp.
        return value * (1.0 + value)
    elif magnitude < 3.725290298461914e-9:
        result = magnitude
    elif magnitude >= 20.0:
        result = 1.0
    else:
        delta: float = pcc_expm1(-2.0 * magnitude)
        result = f64_div(0.0 - delta, 2.0 + delta)
    return pcc_copysign(result, value)


@c_abi_export("log1p")
def pcc_log1p(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == -1.0:
        return _math_divzero(1)
    if value < -1.0:
        return _math_invalid(value)
    if _is_infinite(value) or value == 0.0:
        return value

    magnitude: float = _absolute(value)
    if magnitude < 2.2250738585072014e-308:
        # log(1+x) differs from x by less than half a subnormal ulp.
        # The product raises underflow for this inexact tiny result and
        # also preserves the direction of the tiny negative correction.
        return value - value * value
    if magnitude < 5.551115123125783e-17:
        return value
    if magnitude < 1.4901161193847656e-8:
        return value - (0.5 * value) * value

    # Direct atanh identity preserves the leading x for values near zero.
    # |z| <= 1/7 here; Horner evaluation avoids tiny high-power products.
    if magnitude <= 0.25:
        z: float = f64_div(value, 2.0 + value)
        z_squared: float = z * z
        series: float = f64_div(1.0, 31.0)
        divisor: i64 = 29
        while divisor >= 3:
            series = f64_div(1.0, i64_to_float(divisor)) + z_squared * series
            divisor = divisor - 2
        return (2.0 * z) * (1.0 + z_squared * series)

    # Reduce 1+x safely, preserving the rounded addition's correction.
    # At >=2**53 the omitted correction is below a log-result ulp;
    # omitting the addition also avoids overflow under upward rounding.
    if value >= 9007199254740992.0:
        return _acosh_log(value)
    u: float = 1.0 + value
    correction: float = 0.0
    if value >= 1.0:
        correction = f64_div(1.0 - (u - value), u)
    else:
        correction = f64_div(value - (u - 1.0), u)
    return _acosh_log(u) + correction


@c_abi_export("asinh")
def pcc_asinh(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if _is_infinite(value) or value == 0.0:
        return value
    magnitude: float = _absolute(value)
    result: float = magnitude
    if magnitude < 2.2250738585072014e-308:
        # The true correction is far below a subnormal ulp; the inexact
        # product also observes underflow for a nonzero tiny result.
        result = magnitude - magnitude * magnitude
    elif magnitude < 3.725290298461914e-9:
        result = magnitude
    elif magnitude >= 268435456.0:
        # O(x**-2) correction below a result ulp, with no overflowing square.
        result = (_acosh_log(magnitude) + 0.6931471803691238) + 1.9082149292705877e-10
    elif magnitude >= 2.0:
        root: float = pcc_sqrt(1.0 + magnitude * magnitude)
        result = _acosh_log(2.0 * magnitude + f64_div(1.0, root + magnitude))
    else:
        square: float = magnitude * magnitude
        root: float = pcc_sqrt(1.0 + square)
        result = pcc_log1p(magnitude + f64_div(square, 1.0 + root))
    return pcc_copysign(result, value)


@c_abi_export("atanh")
def pcc_atanh(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    magnitude: float = _absolute(value)
    if magnitude > 1.0:
        return _math_invalid(value)
    if magnitude == 1.0:
        return _math_divzero(f64_signbit(value))
    if value == 0.0:
        return value
    result: float = magnitude
    if magnitude < 2.2250738585072014e-308:
        result = magnitude + magnitude * magnitude
    elif magnitude < 3.725290298461914e-9:
        result = magnitude
    elif magnitude < 0.5:
        twice: float = 2.0 * magnitude
        result = 0.5 * pcc_log1p(twice + f64_div(twice * magnitude, 1.0 - magnitude))
    else:
        result = 0.5 * pcc_log1p(f64_div(2.0 * magnitude, 1.0 - magnitude))
    return pcc_copysign(result, value)


@c_abi_export("acosh")
def pcc_acosh(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value < 1.0:
        return _math_invalid(value)
    if value == 1.0:
        return 0.0
    if _is_infinite(value):
        return value

    if value < 2.0:
        # The difference is exact here (Sterbenz); avoid cancellation in
        # log(1+t) by computing its odd atanh series directly, where
        # t=(x-1)+sqrt((x-1)*(x+1)), and 0<z=t/(2+t)<0.578.
        delta: float = value - 1.0
        t: float = delta + pcc_sqrt(delta * (value + 1.0))
        z: float = f64_div(t, 2.0 + t)
        z_squared: float = z * z
        series: float = f64_div(1.0, 63.0)
        divisor: i64 = 61
        while divisor >= 3:
            series = f64_div(1.0, i64_to_float(divisor)) + z_squared * series
            divisor = divisor - 2
        return (2.0 * z) * (1.0 + z_squared * series)
    if value < 268435456.0:
        return _acosh_log(value + pcc_sqrt((value - 1.0) * (value + 1.0)))
    # The omitted correction is O(x**-2), already <2**-57 at this threshold.
    # Avoid overflow of either the product or the sum.
    return (_acosh_log(value) + 0.6931471803691238) + 1.9082149292705877e-10


@c_abi_export("cbrt")
def pcc_cbrt(value: float) -> float:
    if _is_nan(value):
        return _nan_result(value)
    if value == 0.0 or _is_infinite(value):
        return value

    # Normalize the magnitude into [1, 8), with a binary exponent divisible
    # by three. Subnormal input is normalized using an exact power-of-two
    # scale; the output for every finite nonzero binary64 is normal.
    magnitude: float = _absolute(value)
    bits: i64 = f64_bits(magnitude)
    biased: i64 = logical_shift_right_i64(bits, 52) & 2047
    exponent: i64 = biased - 1023
    if biased == 0:
        magnitude = magnitude * 18014398509481984.0
        bits = f64_bits(magnitude)
        biased = logical_shift_right_i64(bits, 52) & 2047
        exponent = biased - 1077
    quotient: i64 = _floor_div_positive(exponent, 3)
    remainder: i64 = exponent - 3 * quotient
    normalized: float = _float_from_bits(
        (bits & 4503599627370495) | ((1023 + remainder) << 52)
    )
    if normalized == 1.0:
        return pcc_copysign(pcc_ldexp(1.0, quotient), value)

    # Newton's cube-root iteration on the bounded interval. The initial
    # estimate is an upper bound by the arithmetic-geometric mean
    # inequality; eight steps are enough to reach binary64 precision in
    # this interval, without overflow/underflow in the intermediates.
    estimate: float = f64_div(normalized + 2.0, 3.0)
    iteration: i64 = 0
    while iteration < 8:
        estimate = f64_div(
            2.0 * estimate + f64_div(normalized, estimate * estimate), 3.0
        )
        iteration = iteration + 1
    return pcc_copysign(pcc_ldexp(estimate, quotient), value)


@c_abi_export("atan2")
def pcc_atan2(y_value: float, x_value: float) -> float:
    if _is_nan(x_value) or _is_nan(y_value):
        return x_value + y_value
    y_negative: i64 = f64_signbit(y_value)
    x_negative: i64 = f64_signbit(x_value)
    if y_value == 0.0:
        if x_negative == 0:
            return y_value
        if y_negative != 0:
            return -3.141592653589793
        return 3.141592653589793
    if x_value == 0.0:
        if y_negative != 0:
            return -1.5707963267948966
        return 1.5707963267948966
    if _is_infinite(x_value) and _is_infinite(y_value):
        angle: float = 0.7853981633974483
        if x_negative != 0:
            angle = 2.356194490192345
        if y_negative != 0:
            return 0.0 - angle
        return angle
    if _is_infinite(y_value):
        if y_negative != 0:
            return -1.5707963267948966
        return 1.5707963267948966
    if _is_infinite(x_value):
        if x_negative == 0:
            return y_value * 0.0
        if y_negative != 0:
            return -3.141592653589793
        return 3.141592653589793

    ratio: float = _absolute(f64_div(y_value, x_value))
    angle = _atan_positive(ratio)
    if x_negative != 0:
        angle = 3.141592653589793 - angle
    if y_negative != 0:
        return 0.0 - angle
    return angle


@c_abi_export("fmod")
def pcc_fmod(left: float, right: float) -> float:
    if _is_nan(left) or _is_nan(right):
        return left + right
    if right == 0.0 or _is_infinite(left):
        return _math_invalid(left)
    if _is_infinite(right):
        return left
    remainder: float = _absolute(left)
    divisor: float = _absolute(right)
    if remainder < divisor:
        return left
    if remainder == divisor:
        return left * 0.0

    # Binary long division avoids converting an unbounded quotient to i64.
    # At most the binary64 exponent range (~2100 iterations) is visited.
    scaled: float = divisor
    while scaled <= remainder * 0.5:
        scaled = scaled * 2.0
    while scaled >= divisor:
        if remainder >= scaled:
            remainder = remainder - scaled
        scaled = scaled * 0.5
    if remainder == 0.0:
        return left * 0.0
    if f64_signbit(left) != 0:
        return 0.0 - remainder
    return remainder


@c_abi_export("pcc_numeric_integer_parity")
def _integer_parity(value: float) -> i64:
    # -1 means non-integral, 0 even, and 1 odd.
    absolute: float = _absolute(value)
    if absolute >= 9007199254740992.0:
        # Binary64 spacing is at least two here, so every finite value is even.
        return 0
    integer: i64 = float_to_i64(value)
    if i64_to_float(integer) != value:
        return -1
    return integer & 1


@c_abi_export("pow")
def pcc_pow(base: float, exponent: float) -> float:
    if exponent == 0.0:
        if _is_signaling_nan(base):
            return base + exponent
        return 1.0
    if base == 1.0:
        if _is_signaling_nan(exponent):
            return base + exponent
        return 1.0
    if _is_nan(base) or _is_nan(exponent):
        return base + exponent

    absolute_base: float = _absolute(base)
    if _is_infinite(exponent):
        if absolute_base == 1.0:
            return 1.0
        if (absolute_base > 1.0) == (exponent > 0.0):
            return _positive_infinity()
        return 0.0

    parity: i64 = _integer_parity(exponent)
    if base == 0.0:
        if exponent < 0.0:
            if f64_signbit(base) != 0 and parity == 1:
                return _math_divzero(1)
            return _math_divzero(0)
        if f64_signbit(base) != 0 and parity == 1:
            return base
        return 0.0
    if _is_infinite(base):
        if exponent > 0.0:
            if f64_signbit(base) != 0 and parity == 1:
                return base
            return absolute_base
        if f64_signbit(base) != 0 and parity == 1:
            return f64_div(1.0, base)
        return 0.0
    # Keep the square-root cases on the direct freestanding implementation.
    # The generic exp(log(x) * y) path loses avoidable precision for +/-0.5.
    if exponent == 0.5:
        return pcc_sqrt(base)
    if exponent == -0.5:
        return f64_div(1.0, pcc_sqrt(base))

    # Avoid fptosi poison for huge finite exponents. Such binary64 values are
    # even integers, and only the overflow/underflow direction remains.
    if _absolute(exponent) >= 9223372036854775808.0:
        if absolute_base == 1.0:
            return 1.0
        if (absolute_base > 1.0) == (exponent > 0.0):
            return _math_overflow(0)
        return _math_underflow(0)

    integer_exponent: i64 = float_to_i64(exponent)
    if parity >= 0:
        factor: float = base
        if integer_exponent < 0:
            integer_exponent = 0 - integer_exponent
            # Invert before exponentiation.  Computing base**abs(y) first can
            # raise a spurious overflow on a result whose only correct event
            # is reciprocal underflow (for example 1e200**-2).
            factor = f64_div(1.0, base)
        result: float = 1.0
        while integer_exponent > 0:
            if (integer_exponent & 1) != 0:
                result = result * factor
            integer_exponent = logical_shift_right_i64(integer_exponent, 1)
            if integer_exponent > 0:
                factor = factor * factor
        if (
            _is_infinite(result)
            or result == 0.0
            or _absolute(result) < 2.2250738585072014e-308
        ):
            pcc_errno_set(34)
        return result
    if base < 0.0:
        return _math_invalid(base)
    return pcc_exp(exponent * pcc_log(base))


# Shared owned raw complex numeric services. The public Linux pair ABI
# calls these two finite caller-buffer boundaries, not public host libm.
@c_abi_export("pcc_numeric_complex_neg")
def _complex_neg(value: float) -> float:
    return _float_from_bits(f64_bits(value) ^ -9223372036854775808)



@c_abi_export("pcc_numeric_complex_invalid")
def _complex_invalid(value: float) -> float:
    # An actual nonfinite operand owns the invalid exception; do not fold
    # a literal zero/zero into a precomputed quiet NaN.
    zero: float = value - value
    return f64_div(zero, zero)



@c_abi_export("pcc_numeric_complex_infinity")
def _complex_infinity(sign: float) -> float:
    return pcc_copysign(_float_from_bits(9218868437227405312), sign)



@c_abi_export("pcc_numeric_complex_sin_component")
def _complex_sin(value: float) -> float:
    # Keep tiny phase components unscaled until the final complex product;
    # the real sin helper's low powers can underflow even when that product
    # is normal (e.g. sin(minsubnormal)*cosh(700)).
    if _absolute(value) < 7.450580596923828e-9:
        return value
    # The nearest binary64 magnitude is exactly one at a trig
    # extremum when |reduced+tail| < 2**-27. Do not introduce a
    # spurious tiny final product by rounding 1-x*x/2 prematurely.
    reduction = stack_alloc(16)
    quadrant: i64 = _trig_reduce(value, reduction)
    reduced: float = load_f64(reduction, 0)
    tail: float = load_f64(reduction, 8)
    lane: i64 = quadrant & 3
    if lane == 0:
        return _kernel_sin(reduced, tail)
    if lane == 2:
        return _complex_neg(_kernel_sin(reduced, tail))
    cosine: float = 1.0
    if _absolute(reduced) + _absolute(tail) >= 7.450580596923828e-9:
        cosine = _kernel_cos(reduced, tail)
    return cosine if lane == 1 else _complex_neg(cosine)


@c_abi_export("pcc_numeric_complex_cos_component")
def _complex_cos(value: float) -> float:
    if _absolute(value) < 7.450580596923828e-9:
        return 1.0
    # The nearest binary64 magnitude is exactly one at a trig
    # extremum when |reduced+tail| < 2**-27. Do not introduce a
    # spurious tiny final product by rounding 1-x*x/2 prematurely.
    reduction = stack_alloc(16)
    quadrant: i64 = _trig_reduce(value, reduction)
    reduced: float = load_f64(reduction, 0)
    tail: float = load_f64(reduction, 8)
    lane: i64 = quadrant & 3
    if lane == 1:
        return _complex_neg(_kernel_sin(reduced, tail))
    if lane == 3:
        return _kernel_sin(reduced, tail)
    cosine: float = 1.0
    if _absolute(reduced) + _absolute(tail) >= 7.450580596923828e-9:
        cosine = _kernel_cos(reduced, tail)
    return cosine if lane == 0 else _complex_neg(cosine)


@c_abi_export("pcc_numeric_complex_exp_component")
def _complex_exp(value: float) -> float:
    # Reuse the stable Horner reducer rather than accumulate 18 full
    # magnitude terms under directed rounding. Scale exactly by powers two.
    if value < -745.1332191019411:
        return _math_underflow_value(0)
    nearest: float = _round_ties_even(value * 1.4426950408889634)
    exponent: i64 = float_to_i64(nearest)
    reduced: float = (value - nearest * 0.6931471803691238) - nearest * 1.9082149292705877e-10
    return _scale_binary64(1.0 + _expm1_reduced(reduced), exponent, False)


@c_abi_export("pcc_numeric_complex_finish_component")
def _complex_finish_component(value: float) -> float:
    # A genuinely tiny nonzero final transcendental component is inexact.
    # Raise underflow here, not in normalized or pre-scaled phase powers.
    magnitude: i64 = f64_bits(value) & 9223372036854775807
    if magnitude != 0 and magnitude < 4503599627370496:
        tiny: float = value + value * value
        if tiny == 0.0:
            return value
        return tiny
    return value


@c_abi_export("pcc_numeric_complex_scale_hyperbolic_tail")
def _complex_scaled_hyperbolic(magnitude: float, coefficient: float) -> float:
    # For x >= 22, sinh(x) and cosh(x) are exp(x)/2 to binary64
    # relative precision. Multiply the coefficient before the final scale:
    # an overflowing exp(x) alone may still have a finite scaled component.
    if coefficient == 0.0:
        return coefficient
    if magnitude <= 700.0:
        return coefficient * (0.5 * _complex_exp(magnitude))
    if magnitude <= 1400.0:
        factor: float = _complex_exp(magnitude * 0.5)
        return (coefficient * factor) * (0.5 * factor)
    if magnitude <= 1456.0:
        # A quarter is exact binary scaling, unlike dividing x by three.
        factor = _complex_exp(magnitude * 0.25)
        return (((coefficient * factor) * factor) * factor) * (0.5 * factor)
    return _math_overflow_value(f64_signbit(coefficient))



@c_abi_typed_export("pcc_numeric_complex_store_pair", "void", ("ptr","f64","f64"))
def _complex_store_pair(out, real: float, imag: float) -> None:
    store_f64(out, 0, _complex_finish_component(real))
    store_f64(out, 8, _complex_finish_component(imag))



@c_abi_typed_export("pcc_numeric_complex_hyperbolic_into", "void", ("f64","f64","i64","ptr"))
def _complex_hyperbolic_into(a: float, b: float, cosine: i64, out) -> None:
    # csinh(a+ib) and ccosh(a+ib) share the exact same real trig
    # reductions and scale magnitudes. Special values are handled before
    # any 0*infinity, spurious domain error or invalid comparison.
    if _is_nan(a):
        q: float = _nan_result(a)
        if _is_nan(b):
            other: float = _nan_result(b)
            _complex_store_pair(out, q, other)
            return
        if b == 0.0:
            _complex_store_pair(out, q, b)
            return
        _complex_store_pair(out, q, q)
        return
    if _is_infinite(a):
        if _is_nan(b):
            q = _nan_result(b)
            _complex_store_pair(out, _absolute(a), q)
            return
        if _is_infinite(b):
            q = _complex_invalid(b)
            _complex_store_pair(out, _absolute(a), q)
            return
        if b == 0.0:
            if cosine != 0:
                _complex_store_pair(out, _absolute(a), _complex_neg(b) if f64_signbit(a) else b)
                return
            _complex_store_pair(out, a, b)
            return
        sine: float = _complex_sin(b)
        cos_b: float = _complex_cos(b)
        if cosine != 0:
            _complex_store_pair(out, _complex_infinity(cos_b), _complex_infinity(_complex_neg(sine) if f64_signbit(a) else sine))
            return
        _complex_store_pair(out, _complex_infinity(_complex_neg(cos_b) if f64_signbit(a) else cos_b), _complex_infinity(sine))
        return
    if _is_nan(b):
        q = _nan_result(b)
        if a == 0.0:
            if cosine != 0:
                _complex_store_pair(out, q, 0.0)
                return
            _complex_store_pair(out, a, q)
            return
        if cosine == 0:
            q = _complex_invalid(a)
        _complex_store_pair(out, q, q)
        return
    if _is_infinite(b):
        q = _complex_invalid(b)
        if a == 0.0:
            if cosine != 0:
                _complex_store_pair(out, q, 0.0)
                return
            _complex_store_pair(out, a, q)
            return
        _complex_store_pair(out, q, q)
        return

    magnitude: float = _absolute(a)
    if b == 0.0:
        if cosine != 0:
            imag: float = _complex_neg(b) if f64_signbit(a) else b
            if magnitude != 0.0 and magnitude < 2.2250738585072014e-308:
                imag = pcc_sinh(a) * b
            _complex_store_pair(out, pcc_cosh(a), imag)
            return
        if magnitude < 7.450580596923828e-9:
            _complex_store_pair(out, a, b)
            return
        _complex_store_pair(out, pcc_sinh(a), b)
        return
    sine = _complex_sin(b)
    cos_b = _complex_cos(b)
    if magnitude >= 22.0:
        if cosine != 0:
            _complex_store_pair(out, _complex_scaled_hyperbolic(magnitude, cos_b), _complex_scaled_hyperbolic(magnitude, _complex_neg(sine) if f64_signbit(a) else sine))
            return
        _complex_store_pair(out, _complex_scaled_hyperbolic(magnitude, _complex_neg(cos_b) if f64_signbit(a) else cos_b), _complex_scaled_hyperbolic(magnitude, sine))
        return
    sinh_a: float = a
    cosh_a: float = 1.0
    if magnitude >= 7.450580596923828e-9:
        sinh_a = pcc_sinh(a)
        cosh_a = pcc_cosh(a)
    if cosine != 0:
        _complex_store_pair(out, cosh_a * cos_b, sinh_a * sine)
        return
    _complex_store_pair(out, sinh_a * cos_b, cosh_a * sine)
    return



@c_abi_typed_export("pcc_numeric_complex_tanh_into", "void", ("f64","f64","ptr"))
def _complex_tanh_into(a: float, b: float, out) -> None:
    if _is_nan(a):
        q: float = _nan_result(a)
        if _is_nan(b):
            other: float = _nan_result(b)
            _complex_store_pair(out, q, other)
            return
        if b == 0.0:
            _complex_store_pair(out, q, b)
            return
        if _is_infinite(b):
            q = _complex_invalid(b)
        _complex_store_pair(out, q, q)
        return
    if _is_infinite(a):
        if _is_nan(b):
            q = _nan_result(b)
            _complex_store_pair(out, pcc_copysign(1.0, a), pcc_copysign(0.0, q))
            return
        if _is_infinite(b):
            _complex_store_pair(out, pcc_copysign(1.0, a), pcc_copysign(0.0, b))
            return
        if b == 0.0:
            _complex_store_pair(out, pcc_copysign(1.0, a), b)
            return
        sine: float = _complex_sin(b)
        cos_b: float = _complex_cos(b)
        sign: i64 = (f64_bits(sine) ^ f64_bits(cos_b)) & -9223372036854775808
        _complex_store_pair(out, pcc_copysign(1.0, a), _float_from_bits(sign))
        return
    if _is_nan(b):
        q = _nan_result(b)
        if a == 0.0:
            _complex_store_pair(out, a, q)
            return
        _complex_store_pair(out, q, q)
        return
    if _is_infinite(b):
        q = _complex_invalid(b)
        if a == 0.0:
            _complex_store_pair(out, a, q)
            return
        _complex_store_pair(out, q, q)
        return
    if b == 0.0:
        if _absolute(a) < 7.450580596923828e-9:
            _complex_store_pair(out, a, b)
        else:
            _complex_store_pair(out, pcc_tanh(a), b)
        return
    if a == 0.0:
        if _absolute(b) < 7.450580596923828e-9:
            _complex_store_pair(out, a, b)
        else:
            _complex_store_pair(out, a, pcc_tan(b))
        return

    magnitude: float = _absolute(a)
    sine = _complex_sin(b)
    cos_b = _complex_cos(b)
    if magnitude >= 20.0:
        # The omitted denominator correction is O(exp(-2|a|)) < 2**-57.
        # Compute sin(2*b) through the reduced components, never overflow
        # the phase by forming 2*b for a large finite b.
        coefficient: float = (4.0 * sine) * cos_b
        if coefficient == 0.0:
            _complex_store_pair(out, pcc_copysign(1.0, a), coefficient)
            return
        if magnitude > 745.0:
            _complex_store_pair(out, pcc_copysign(1.0, a), _math_underflow_value(f64_signbit(coefficient)))
            return
        factor: float = _complex_exp(_complex_neg(magnitude))
        _complex_store_pair(out, pcc_copysign(1.0, a), coefficient * factor * factor)
        return

    # tanh(a+ib) = (sinh(a)cosh(a) + i*sin(b)cos(b)) /
    #               (sinh(a)^2 + cos(b)^2).
    # Normalize both denominator components to avoid a false zero at
    # a pole, and don't square a normalized fraction too small to matter.
    sinh_a: float = a
    cosh_a: float = 1.0
    if magnitude >= 3.725290298461914e-9:
        sinh_a = pcc_sinh(a)
        cosh_a = pcc_cosh(a)
    scale: float = _absolute(sinh_a)
    if _absolute(cos_b) > scale:
        scale = _absolute(cos_b)
    u: float = f64_div(sinh_a, scale)
    v: float = f64_div(cos_b, scale)
    denominator: float = 0.0
    if _absolute(u) >= 7.450580596923828e-9:
        denominator = u * u
    if _absolute(v) >= 7.450580596923828e-9:
        denominator = denominator + v * v
    real_part: float = f64_div(f64_div(u * cosh_a, denominator), scale)
    imag_part: float = f64_div(f64_div(v * sine, denominator), scale)
    _complex_store_pair(out, real_part, imag_part)
    return


# ceil(10**p / 2**(floor(log2 10**p) - 127)) as (high, low) signed i64 lanes
# for p = -343 .. 341; tests/python/test_freestanding_libc_numeric.py checks
# every entry against that formula.
define_global_i64_array(
    "pcc_numeric_pow10_table",
    -0x40D6235457D02152, 0x7432EE873880FC34,  # 1e-343
    -0x110BAC296DC429A6, 0x113FAA2906A13B40,  # 1e-342
    -0x6AA74B99E49A9A08, 0x4AC7CA59A424C508,  # 1e-341
    -0x45511E805DC1408A, 0x5D79BCF00D2DF64A,  # 1e-340
    -0x16A56620753190AD, -0x0B27D3D3EF868C23,  # 1e-339
    -0x6E275FD4493EFA6C, 0x79071B9B8A4BE86A,  # 1e-338
    -0x49B137C95B8EB907, -0x68B71D7D93211D7B,  # 1e-337
    -0x1C1D85BBB2726749, -0x02E4E4DCF7E964DA,  # 1e-336
    -0x719273954F87808E, -0x01CF0F0A1AF1DF08,  # 1e-335
    -0x4DF7107AA36960B1, -0x4242D2CCA1AE56CA,  # 1e-334
    -0x2174D4994C43B8DD, -0x52D3877FCA19EC7D,  # 1e-333
    -0x74E904DFCFAA538A, 0x4C3BCB5021AFCC32,  # 1e-332
    -0x52234617C394E86D, -0x20B541DBD5E440C2,  # 1e-331
    -0x26AC179DB47A2288, -0x28E29252CB5D50F2,  # 1e-330
    -0x782B8EC290CC5595, -0x798D9B73BF1A5297,  # 1e-329
    -0x5636727334FF6AFA, 0x680EFDAF511F18C3,  # 1e-328
    -0x2BC40F10023F45B8, 0x0212BD1B2566DEF3,  # 1e-327
    -0x7B5A896A01678B93, 0x014BB630F7604B58,  # 1e-326
    -0x5A312BC481C16E78, 0x419EA3BD35385E2E,  # 1e-325
    -0x30BD76B5A231CA16, 0x52064CAC828675BA,  # 1e-324
    -0x7E766A31855F1E4E, 0x7343EFEBD1940994,  # 1e-323
    -0x5E1404BDE6B6E5E1, 0x1014EBE6C5F90BF9,  # 1e-322
    -0x359905ED60649F5A, -0x2BE5D91F8888B109,  # 1e-321
    -0x02FF4768B87DC730, -0x76DF4F676AAADD4B,  # 1e-320
    -0x61DF8CA1734E9C7E, 0x55B46E5F5D5535B1,  # 1e-319
    -0x3A576FC9D022439E, -0x14DE7608CB557CE2,  # 1e-318
    -0x08ED4BBC442AD485, -0x5A16138AFE2ADC1B,  # 1e-317
    -0x65944F55AA9AC4D3, 0x47B233C92125366F,  # 1e-316
    -0x3EF9632B15417608, -0x66613F4496917BF5,  # 1e-315
    -0x0EB7BBF5DA91D38A, -0x3FF98F15BC35DAF2,  # 1e-314
    -0x6932D579A89B2436, 0x380406926A5E5729,  # 1e-313
    -0x437F8AD812C1ED44, -0x39FAF7C8FB0A130D,  # 1e-312
    -0x145F6D8E17726895, -0x0879B5BB39CC97D1,  # 1e-311
    -0x6CBBA478CEA7815D, 0x7AB3EE6AFBE0211E,  # 1e-310
    -0x47EA8D97025161B4, 0x5960EA05BAD82965,  # 1e-309
    -0x19E530FCC2E5BA21, 0x6FB92487298E33BE,  # 1e-308
    -0x702F3E9DF9CF9455, -0x5A2C492B86071FA9,  # 1e-307
    -0x4C3B0E457843796A, -0x70B75B766788E793,  # 1e-306
    -0x1F49D1D6D65457C4, 0x331ACDABFE94DE88,  # 1e-305
    -0x738E232645F4B6DB, -0x600F3F7480E2F4EB,  # 1e-304
    -0x5071ABEFD771E491, 0x07ECF0AE5EE44DDA,  # 1e-303
    -0x248E16EBCD4E5DB6, -0x3617D32609629EAF,  # 1e-302
    -0x76D8CE536050FA92, -0x41CEE3F7C5DDA32D,  # 1e-301
    -0x548F01E838653936, 0x6DBD630A48AAF407,  # 1e-300
    -0x29B2C262467E8783, 0x092CBBCCDAD5B109,  # 1e-299
    -0x7A0FB97D6C0F14B2, 0x25BBF56008C58EA6,  # 1e-298
    -0x5893A7DCC712D9DF, -0x50D50D47F5090DB1,  # 1e-297
    -0x2EB891D3F8D79056, 0x1AF5AF660DB4AEE2,  # 1e-296
    -0x7D335B247B86BA36, 0x50D98D9FC890ED4E,  # 1e-295
    -0x5C8031ED9A6868C4, -0x1AF00EF8454AD75F,  # 1e-294
    -0x33A03E69010282F4, 0x1E53ED49A96272C9,  # 1e-293
    -0x00884E03414323B1, 0x25E8E89C13BB0F7B,  # 1e-292
    -0x605530C208C9F64F, 0x77B191618C54E9AD,  # 1e-291
    -0x386A7CF28AFC73E3, -0x2A620A461095DBE8,  # 1e-290
    -0x06851C2F2DBB90DB, 0x4B0573286B44AD1E,  # 1e-289
    -0x6413319D7C953A89, 0x4EE367F9430AEC33,  # 1e-288
    -0x3D17FE04DBBA892B, 0x229C41F793CDA740,  # 1e-287
    -0x0C5DFD8612A92B76, 0x6B43527578C11110,  # 1e-286
    -0x67BABE73CBA9BB2A, -0x7CF5EC7694875556,  # 1e-285
    -0x41A96E10BE9429F4, 0x23CC986BC656D554,  # 1e-284
    -0x1213C994EE393471, 0x2CBFBE86B7EC8AA9,  # 1e-283
    -0x6B4C5DFD14E3C0C7, 0x7BF7D71432F3D6AA,  # 1e-282
    -0x461F757C5A1CB0F9, -0x250A3326C04F33AC,  # 1e-281
    -0x17A752DB70A3DD37, -0x2E4CBFF070630097,  # 1e-280
    -0x6EC893C926666A42, 0x23100809B9C21FA2,  # 1e-279
    -0x4A7AB8BB700004D3, -0x542BF5F3D7CD5875,  # 1e-278
    -0x1D1966EA4C000607, 0x16C90C8F323F516D,  # 1e-277
    -0x722FE0526F8003C5, -0x51C2582680986D1C,  # 1e-276
    -0x4EBBD8670B6004B6, -0x6632EE3020BE8863,  # 1e-275
    -0x226ACE80CE3805E3, 0x40405643D711D584,  # 1e-274
    -0x7582C11080E303AE, 0x482835EA666B2573,  # 1e-273
    -0x52E37154A11BC49A, -0x25CDBC9AFFFA1130,  # 1e-272
    -0x279C4DA9C962B5C0, -0x6F412BC1BFF8957D,  # 1e-271
    -0x78C1B08A1DDDB198, 0x5A7744A6E804A292,  # 1e-270
    -0x56F21CACA5551DFE, 0x711515D0A205CB37,  # 1e-269
    -0x2CAEA3D7CEAA657D, 0x0D5A5B44CA873E04,  # 1e-268
    -0x7BED2666E12A7F6F, -0x17A786F5016B793D,  # 1e-267
    -0x5AE8700099751F4A, 0x626E974DBE39A873,  # 1e-266
    -0x31A28C00BFD2671D, -0x04F5C2DED237ED70,  # 1e-265
    -0x7F05978077E38072, 0x7CE66634BC9D0B9A,  # 1e-264
    -0x5EC6FD6095DC608E, 0x1C1FFFC1EBC44E81,  # 1e-263
    -0x3678BCB8BB5378B2, -0x5CD8004D994A9DDF,  # 1e-262
    -0x0416EBE6EA2856DE, 0x4BF1FF9F0062BAA9,  # 1e-261
    -0x628E53705259364B, 0x6F773FC3603DB4AA,  # 1e-260
    -0x3B31E84C66EF83DE, -0x34AAF04BC7B2DE2C,  # 1e-259
    -0x09FE625F80AB64D5, 0x7E2A53A146606A49,  # 1e-258
    -0x663EFD7BB06B1F05, 0x2EDA7444CBFC426E,  # 1e-257
    -0x3FCEBCDA9C85E6C7, -0x056EEEAA0104ACF7,  # 1e-256
    -0x0FC26C1143A76078, 0x793555AB7EBA27CB,  # 1e-255
    -0x69D9838ACA489C4B, 0x4BC1558B2F3458DF,  # 1e-254
    -0x444FE46D7CDAC35E, -0x614E551204FE90E9,  # 1e-253
    -0x1563DD88DC117435, 0x465E15A979C1CADD,  # 1e-252
    -0x6D5E6A75898AE8A1, 0x0BFACD89EC191ECA,  # 1e-251
    -0x48B60512EBEDA2CA, -0x31067F1398E09984,  # 1e-250
    -0x1AE38657A6E90B7C, -0x7D481ED87F18BFE5,  # 1e-249
    -0x70CE33F6C851A72E, -0x2E4D13474F6F77EF,  # 1e-248
    -0x4D01C0F47A6610F9, -0x79E05819234B55EA,  # 1e-247
    -0x2042313198FF9537, 0x67A791E093E1D49B,  # 1e-246
    -0x74295EBEFF9FBD43, -0x1F3744D3A392DB1F,  # 1e-245
    -0x5133B66EBF87AC93, 0x58FAE9F773886E19,  # 1e-244
    -0x2580A40A6F6997B8, -0x50C65B8AAF957661,  # 1e-243
    -0x7770668685A1FED3, 0x6D8406C952429604,  # 1e-242
    -0x554C8028270A7E88, -0x371AF784592CC47C,  # 1e-241
    -0x2A9FA03230CD1E2A, -0x04E1B5656F77F59B,  # 1e-240
    -0x7AA3C41F5E8032DA, 0x5CF2EEA09A550680,  # 1e-239
    -0x594CB52736203F91, -0x0BD055B73F15B7E1,  # 1e-238
    -0x2F9FE27103A84F75, -0x0EC46B250EDB25D9,  # 1e-237
    -0x7DC3ED86A24931A9, 0x76C53D08D6B70859,  # 1e-236
    -0x5D34E8E84ADB7E13, 0x54768C4B0C64CA6F,  # 1e-235
    -0x348223225D925D98, -0x566BD0A2308202F6,  # 1e-234
    -0x01A2ABEAF4F6F4FE, -0x2C06C4CABCA283B3,  # 1e-233
    -0x6105AB72D91A591F, -0x3B843AFEB5E59250,  # 1e-232
    -0x3947164F8F60EF66, 0x359AB6419CA1091C,  # 1e-231
    -0x0798DBE373392B40, -0x3CFE9C2DFC36B49D,  # 1e-230
    -0x64BF896E2803BB08, 0x79E0DE63425DCF1E,  # 1e-229
    -0x3DEF6BC9B204A9CA, -0x67A6EA03ED0ABD1B,  # 1e-228
    -0x0D6B46BC1E85D43C, 0x3E6F5B7B17B2939E,  # 1e-227
    -0x68630C359313A4A6, -0x58FA66D3113063BD,  # 1e-226
    -0x427BCF42F7D88DCF, 0x50C6FF782A838354,  # 1e-225
    -0x131AC313B5CEB143, -0x5B0740A9CADB9BD7,  # 1e-224
    -0x6BF0B9EC51A12ECA, -0x78E4886A1EC94166,  # 1e-223
    -0x46ECE86766097A7C, 0x28E2557B59846E40,  # 1e-222
    -0x18A822813F8BD91B, 0x331AEADA2FE589D0,  # 1e-221
    -0x6F691590C7B767B1, 0x3FF0D2C85DEF7622,  # 1e-220
    -0x4B435AF4F9A5419D, 0x0FED077A756B53AA,  # 1e-219
    -0x1E1431B2380E9205, -0x2C17B6A6ED39D76B,  # 1e-218
    -0x72CC9F0F63091B43, 0x64712DD7ABBBD95D,  # 1e-217
    -0x4F7FC6D33BCB6214, -0x427286B26955304C,  # 1e-216
    -0x235FB8880ABE3A99, -0x130F285F03AA7C5F,  # 1e-215
    -0x761BD35506B6E4A0, -0x0BE9793B624A8DBB,  # 1e-214
    -0x53A2C82A48649DC7, 0x311C2875C522CED6,  # 1e-213
    -0x288B7A34DA7DC539, 0x7D633293366B828C,  # 1e-212
    -0x79572C61088E9B44, -0x51A20063FDFCCE68,  # 1e-211
    -0x57ACF7794AB24215, -0x260A807CFD7C0203,  # 1e-210
    -0x2D9835579D5ED29A, -0x2F8D209C3CDB0284,  # 1e-209
    -0x7C7F2156C25B43A0, 0x4247CB9E59F71E6E,  # 1e-208
    -0x5B9EE9AC72F21488, 0x52D9BE85F074E609,  # 1e-207
    -0x3286A4178FAE99AA, 0x67902E276C921F8C,  # 1e-206
    -0x7F94268EB9CD200A, 0x00BA1CD8A3DB53B7,  # 1e-205
    -0x5F7930326840680D, -0x7F175BF1332DD75B,  # 1e-204
    -0x37577C3F02508210, 0x6122CD128006B2CE,  # 1e-203
    -0x052D5B4EC2E4A294, 0x796B805720085F82,  # 1e-202
    -0x633C591139CEE59D, -0x341CCFC98BFAC44F,  # 1e-201
    -0x3C0B6F5588429F04, -0x412403BBEEF97563,  # 1e-200
    -0x0B0E4B2AEA5346C5, -0x116D04AAEAB7D2BB,  # 1e-199
    -0x66E8EEFAD2740C3B, 0x751BDD152D4D1C4B,  # 1e-198
    -0x40A32AB987110F4A, -0x2D9D2BA5875F9CA2,  # 1e-197
    -0x10CBF567E8D5531C, -0x7904768EE93783CB,  # 1e-196
    -0x6A7F7960F18553F2, -0x2BA2CA1951C2B25F,  # 1e-195
    -0x451F57B92DE6A8EE, -0x768B7C9FA6335EF6,  # 1e-194
    -0x16672DA779605329, 0x2BD1A438703FC94C,  # 1e-193
    -0x6E007C88ABDC33FA, 0x7B6306A34627DDD0,  # 1e-192
    -0x49809BAAD6D340F8, 0x1A3BC84C17B1D543,  # 1e-191
    -0x1BE0C2958C881136, 0x20CABA5F1D9E4A94,  # 1e-190
    -0x716C799D77D50AC2, 0x547EB47B7282EE9D,  # 1e-189
    -0x4DC79804D5CA4D73, -0x16619E65B0DC55BC,  # 1e-188
    -0x21397E060B3CE0CF, 0x6405FA00E2EC94D5,  # 1e-187
    -0x74C3EEC3C7060C82, -0x217C43BF722C22FB,  # 1e-186
    -0x51F4EA74B8C78FA2, -0x69DB54AF4EB72BBA,  # 1e-185
    -0x26722511E6F9738A, 0x3BADD624DD9B0958,  # 1e-184
    -0x7807572B305BE837, -0x1AB35A28F57F1A29,  # 1e-183
    -0x56092CF5FC72E244, 0x5E9FCF4CCD211F4D,  # 1e-182
    -0x2B8B78337B8F9AD5, 0x7647C32000696720,  # 1e-181
    -0x7B372B202D39C0C5, 0x29ECD9F40041E074,  # 1e-180
    -0x5A04F5E8388830F7, -0x0B97EF8EFFADA76F,  # 1e-179
    -0x3086336246AA3D34, 0x7182148D4066EEB5,  # 1e-178
    -0x7E53E01D6C2A6641, -0x390EB327B7BFAACF,  # 1e-177
    -0x5DE8D824C734FFD1, -0x47525FF1A5AF9583,  # 1e-176
    -0x35630E2DF9023FC5, -0x5926F7EE0F1B7AE3,  # 1e-175
    -0x02BBD1B97742CFB6, -0x6F70B5E992E2599C,  # 1e-174
    -0x61B56313EA89C1D2, -0x65A671B1FBCD7801,  # 1e-173
    -0x3A22BBD8E52C3246, 0x40EFF1E1853F29FE,  # 1e-172
    -0x08AB6ACF1E773ED8, -0x2ED411A619710B83,  # 1e-171
    -0x656B22C1730A8747, -0x7D448B07CFE6A731,  # 1e-170
    -0x3EC5EB71CFCD2919, -0x1C95ADC9C3E050FE,  # 1e-169
    -0x0E77664E43C0735F, -0x23BB193C34D8653E,  # 1e-168
    -0x690A9FF0EA58481B, 0x29AB103A5EF8C0BA,  # 1e-167
    -0x434D47ED24EE5A22, 0x7415D448F6B6F0E8,  # 1e-166
    -0x142099E86E29F0AA, 0x111B495B3464AD22,  # 1e-165
    -0x6C94603144DA366B, -0x354EF226FF4113CB,  # 1e-164
    -0x47B9783D9610C405, 0x3D5D514F40EEA743,  # 1e-163
    -0x19A7D64CFB94F506, 0x0CB4A5A3112A5113,  # 1e-162
    -0x7008E5F01D3D1924, 0x47F0E785EABA72AC,  # 1e-161
    -0x4C0B1F6C248C5F6D, 0x59ED216765690F57,  # 1e-160
    -0x1F0DE7472DAF7748, 0x306869C13EC3532D,  # 1e-159
    -0x7368B08C7C8DAA8D, 0x1E414218C73A13FC,  # 1e-158
    -0x5042DCAF9BB11531, -0x1A2E6D6106F76705,  # 1e-157
    -0x245393DB829D5A7D, -0x20BA08B948B540C6,  # 1e-156
    -0x76B43C6931A2588E, 0x6B8BBA8C328EB784,  # 1e-155
    -0x54614B837E0AEEB1, 0x066EA92F3F326565,  # 1e-154
    -0x29799E645D8DAA5E, -0x37F5AC84F1010142,  # 1e-153
    -0x79EC02FEBA788A7B, -0x42F98BD316A0A0C9,  # 1e-152
    -0x586703BE6916AD19, 0x2C48113823B73705,  # 1e-151
    -0x2E80C4AE035C5860, -0x08A5EA79D35AFB3A,  # 1e-150
    -0x7D107AECC219B73C, -0x6567B28C2418DD04,  # 1e-149
    -0x5C5499A7F2A0250B, -0x3EC19F2F2D1F1445,  # 1e-148
    -0x3369C011EF482E4D, 0x318DF905079926A9,  # 1e-147
    -0x004430166B1A39E1, -0x020E88B9B6808FAD,  # 1e-146
    -0x602A9E0E02F0642D, -0x01491574121059CC,  # 1e-145
    -0x3835459183AC7D38, -0x019B5AD11694703F,  # 1e-144
    -0x064296F5E4979C85, 0x3DFDCE7AA3C673B1,  # 1e-143
    -0x63E99E59AEDEC1D3, 0x06BEA10CA65C084F,  # 1e-142
    -0x3CE405F01A967248, 0x486E494FCFF30A63,  # 1e-141
    -0x0C1D076C213C0EDA, 0x5A89DBA3C3EFCCFB,  # 1e-140
    -0x679224A394C58949, -0x0769D6B9A58A1FE3,  # 1e-139
    -0x4176ADCC79F6EB9B, -0x09444C680EECA7DC,  # 1e-138
    -0x11D4593F9874A681, 0x746AA07DED582E2D,  # 1e-137
    -0x6B24B7C7BF48E811, -0x573D5BB14BA8E323,  # 1e-136
    -0x45EDE5B9AF1B2215, -0x6D0CB29D9E931BEC,  # 1e-135
    -0x17695F281AE1EA9A, 0x77B020BAF9C81D18,  # 1e-134
    -0x6EA1DB7910CD32A0, 0x0ACE1474DC1D122F,  # 1e-133
    -0x4A4A525755007F48, 0x0D819992132456BB,  # 1e-132
    -0x1CDCE6ED2A409F1A, 0x10E1FFF697ED6C6A,  # 1e-131
    -0x720A10543A686371, -0x3572C005E10B9C3E,  # 1e-130
    -0x4E8C946949027C4D, -0x42CF7007594E834D,  # 1e-129
    -0x222FB9839B431B60, -0x53834C092FA22421,  # 1e-128
    -0x755DD3F24109F11C, 0x6BCDF07A423AA96C,  # 1e-127
    -0x52B548EED14C6D63, -0x793E93672D36AC39,  # 1e-126
    -0x27629B2A859F88BC, -0x178E3840F8845748,  # 1e-125
    -0x789DA0FA9383B575, 0x11471CD764AD4973,  # 1e-124
    -0x56C509393864A2D3, -0x2A671BF2C2276430,  # 1e-123
    -0x2C764B87867DCB87, 0x4AFF1D108D4EC2C4,  # 1e-122
    -0x7BC9EF34B40E9F35, -0x31208DD5A7AEC645,  # 1e-121
    -0x5ABC6B01E1124702, -0x3D68B14B119A77D7,  # 1e-120
    -0x316B85C25956D8C2, 0x733D226229FEEA33,  # 1e-119
    -0x7EE3339977D64779, 0x0806357D5A3F5260,  # 1e-118
    -0x5E9C007FD5CBD958, -0x35F83D234F30D908,  # 1e-117
    -0x3643009FCB3ECFAE, -0x03764C6C22FD0F4A,  # 1e-116
    -0x03D3C0C7BE0E8399, -0x4453DF872BBC531D,  # 1e-115
    -0x6264587CD6C91240, -0x2AB46BB47B55B3F2,  # 1e-114
    -0x3AFD6E9C0C7B56CF, 0x0A9E795E65D4DF12,  # 1e-113
    -0x09BCCA430F9A2C83, 0x4D4617B5FF4A16D6,  # 1e-112
    -0x6615FE69E9C05BD2, 0x504BCED1BF8E4E46,  # 1e-111
    -0x3F9B7E04643072C7, -0x1BA13D79D08E1E29,  # 1e-110
    -0x0F825D857D3C8F78, 0x5D767327BB4E5A4D,  # 1e-109
    -0x69B17A736E45D9AB, 0x3A6A07F8D510F870,  # 1e-108
    -0x441DD91049D75016, -0x76FB7608F5AAC974,  # 1e-107
    -0x15254F545C4D241B, 0x2B45AC74CCEA842F,  # 1e-106
    -0x6D375194B9B03691, 0x3B0B8BC90012929E,  # 1e-105
    -0x488525F9E81C4435, 0x09CE6EBB40173745,  # 1e-104
    -0x1AA66F7862235543, -0x33BDF595EFE2FAEA,  # 1e-103
    -0x70A805AB3D56154A, -0x6056B97DB5EDDCD2,  # 1e-102
    -0x4CD207160CAB9A9C, 0x47939822DC96ABFA,  # 1e-101
    -0x200688DB8FD68143, 0x59787E2B93BC56F8,  # 1e-100
    -0x7404158939E610CA, 0x57EB4EDB3C55B65B,  # 1e-99
    -0x51051AEB885F94FD, -0x1219DD6DF494DC0E,  # 1e-98
    -0x254661A66A777A3C, -0x16A054C971BA1312,  # 1e-97
    -0x774BFD08028AAC65, 0x11DBCB0218EBB415,  # 1e-96
    -0x551EFC4A032D577F, -0x29AD423D60D95EE6,  # 1e-95
    -0x2A66BB5C83F8AD5E, 0x4BE76D3346F04960,  # 1e-94
    -0x7A803519D27B6C5B, 0x6F70A4400C562DDC,  # 1e-93
    -0x59204260471A4772, -0x34B332AFF09446AD,  # 1e-92
    -0x2F6852F858E0D94E, 0x7E2000A41346A7A8,  # 1e-91
    -0x7DA133DB378C87D1, -0x712BFF9973F3D737,  # 1e-90
    -0x5D0980D2056FA9C5, 0x728900802F0F32FB,  # 1e-89
    -0x344BE10686CB9436, 0x4F2B40A03AD2FFBA,  # 1e-88
    -0x015ED948287E7944, -0x1D09EF37B6784057,  # 1e-87
    -0x60DB47CD194F0BCA, 0x0DD9CA7D2DF4D7CA,  # 1e-86
    -0x391219C05FA2CEBD, -0x6EAFC2E3868DF244,  # 1e-85
    -0x0756A030778B826C, 0x75A44C6397CE912B,  # 1e-84
    -0x6496241E4AB73184, -0x36795041C11EE545,  # 1e-83
    -0x3DBBAD25DD64FDE5, -0x0417A45231669E97,  # 1e-82
    -0x0D2A986F54BE3D5E, -0x051D8D66BDC0463C,  # 1e-81
    -0x683A9F4594F6E65B, -0x2332786036982BE5,  # 1e-80
    -0x42494716FA349FF1, 0x5400E987BBC1C921,  # 1e-79
    -0x12DB98DCB8C1C7ED, 0x290123E9AAB23B69,  # 1e-78
    -0x6BC93F89F3791CF5, -0x065F498DF5509ADE,  # 1e-77
    -0x46BB8F6C70576432, -0x07F71BF172A4C196,  # 1e-76
    -0x186A73478C6D3D3E, -0x49F4E2EDCF4DF1FB,  # 1e-75
    -0x6F42880CB7C44647, -0x4E390DD4A190B73D,  # 1e-74
    -0x4B132A0FE5B557D8, 0x1E38AEB6360B1AF4,  # 1e-73
    -0x1DD7F493DF22ADCE, 0x25C6DA63C38DE1B1,  # 1e-72
    -0x72A6F8DC6B75ACA1, 0x579C487E5A38AD0F,  # 1e-71
    -0x4F50B713865317C9, 0x2D835A9DF0C6D852,  # 1e-70
    -0x2324E4D867E7DDBC, -0x071BCEBA9307719A,  # 1e-69
    -0x75F70F0740F0EA95, 0x1B8E9ECB641B5900,  # 1e-68
    -0x5374D2C9112D253B, -0x1D8DB981C2DDD0C0,  # 1e-67
    -0x2852077B55786E89, 0x5B0ED81DCC6ABB10,  # 1e-66
    -0x793344AD156B4516, -0x6716B8ED603D4B16,  # 1e-65
    -0x578015D85AC6165B, 0x3F2398D747B36225,  # 1e-64
    -0x2D601B4E71779BF2, -0x711380F2E65FC552,  # 1e-63
    -0x7C5C111106EAC177, 0x1953CF68300424AD,  # 1e-62
    -0x5B73155548A571D5, 0x5FA8C3423C052DD8,  # 1e-61
    -0x324FDAAA9ACECE4A, 0x3792F412CB06794E,  # 1e-60
    -0x7F71E8AAA0C140EF, -0x1D442774411BF42F,  # 1e-59
    -0x5F4E62D548F1912A, 0x5B6ACEAEAE9D0EC5,  # 1e-58
    -0x3721FB8A9B2DF575, -0x0DBA7DA5A5BBAD8A,  # 1e-57
    -0x04EA7A6D41F972D2, -0x11291D0F0F2A98ED,  # 1e-56
    -0x63128C84493BE7C3, 0x55464DD69685606C,  # 1e-55
    -0x3BD72FA55B8AE1B4, -0x55681EB3C3D94779,  # 1e-54
    -0x0ACCFB8EB26D9A21, -0x2AC22660B4CF9957,  # 1e-53
    -0x66C01D392F848055, -0x1AB957FC7101BFD6,  # 1e-52
    -0x407024877B65A06A, -0x2167ADFB8D422FCC,  # 1e-51
    -0x108C2DA95A3F0884, -0x69C1997A7092BBBF,  # 1e-50
    -0x6A579C89D8676553, -0x2218FFEC865BB557,  # 1e-49
    -0x44ED83AC4E813EA7, 0x5560C018580D5D53,  # 1e-48
    -0x1628E49762218E51, -0x55470FE191EF4B59,  # 1e-47
    -0x6DD98EDE9D54F8F3, -0x354C69ECFB358F17,  # 1e-46
    -0x494FF29644AA372F, 0x3D607B97C5FD0D23,  # 1e-45
    -0x1BA3EF3BD5D4C4FB, -0x734765824883AF95,  # 1e-44
    -0x7146758565A4FB1D, 0x77F3608E92ADB243,  # 1e-43
    -0x4D9812E6BF0E39E4, 0x55F038B237591ED4,  # 1e-42
    -0x20FE17A06ED1C85D, 0x6B6C46DEC52F6689,  # 1e-41
    -0x749ECEC445431D3A, 0x2323AC4B3B3DA016,  # 1e-40
    -0x51C682755693E489, -0x541368A1F5F2F7E5,  # 1e-39
    -0x26382312AC38DDAB, -0x691842CA736FB5DE,  # 1e-38
    -0x77E315EBABA38A8B, 0x7E50D64177DA2E55,  # 1e-37
    -0x55DBDB66968C6D2E, -0x221AF42E2A2F4616,  # 1e-36
    -0x2B52D2403C2F8879, -0x6AA1B139B4BB179B,  # 1e-35
    -0x7B13C368259DB54C, -0x42A50EC410F4EEC1,  # 1e-34
    -0x59D8B4422F05229F, -0x134E527515322A71,  # 1e-33
    -0x304EE152BAC66B46, 0x67DE18EDA5814AF3,  # 1e-32
    -0x7E314CD3B4BC030C, -0x7F15306B788F3128,  # 1e-31
    -0x5DBDA008A1EB03CF, -0x5EDA7C8656B2FD72,  # 1e-30
    -0x352D080ACA65C4C2, 0x096EE45813A04331,  # 1e-29
    -0x02784A0D7CFF35F3, -0x74356291E777AC03,  # 1e-28
    -0x618B2E486E1F81B8, 0x775EA264CF55347E,  # 1e-27
    -0x39EDF9DA89A76226, -0x6AC9B501FCD57E62,  # 1e-26
    -0x086978512C113AAF, 0x3A83DDBD83F52205,  # 1e-25
    -0x6541EB32BB8AC4AE, -0x3B6D95698D86CABD,  # 1e-24
    -0x3E9265FF6A6D75D9, 0x75B7053C0F178294,  # 1e-23
    -0x0E36FF7F4508D34F, 0x5324C68B12DD6339,  # 1e-22
    -0x68E25FAF8B258412, -0x2C0903E91435A1FC,  # 1e-21
    -0x431AF79B6DEEE516, -0x770B44E359430A7B,  # 1e-20
    -0x13E1B582496A9E5B, 0x2B31E9E3D06C32E6,  # 1e-19
    -0x6C6D11716DE2A2F9, 0x3AFF322E62439FD0,  # 1e-18
    -0x478855CDC95B4BB7, 0x09BEFEB9FAD487C3,  # 1e-17
    -0x196A6B413BB21EA5, 0x4C2EBE687989A9B4,  # 1e-16
    -0x6FE28308C54F5327, 0x0F9D37014BF60A11,  # 1e-15
    -0x4BDB23CAF6A327F1, 0x538484C19EF38C95,  # 1e-14
    -0x1ED1ECBDB44BF1ED, 0x2865A5F206B06FBA,  # 1e-13
    -0x734333F690AF7735, -0x06C07848BBD1BA2C,  # 1e-12
    -0x501400F434DB5502, -0x0870965AEAC628B7,  # 1e-11
    -0x2419013142122A42, -0x4A8CBBF1A577B2E4,  # 1e-10
    -0x768FA0BEC94B5A69, 0x31680A88F8953031,  # 1e-9
    -0x543388EE7B9E3104, -0x023DF2D4C94583C2,  # 1e-8
    -0x29406B2A1A85BD44, 0x3D32907604691B4D,  # 1e-7
    -0x79C842FA5093964B, -0x59C065B63D3E4EF0,  # 1e-6
    -0x583A53B8E4B87BDD, 0x0FCF80DC33721D54,  # 1e-5
    -0x2E48E8A71DE69AD5, -0x2C3C9EECBFB15B57,  # 1e-4
    -0x7CED916872B020C5, 0x645A1CAC083126EA,  # 1e-3
    -0x5C28F5C28F5C28F6, 0x3D70A3D70A3D70A4,  # 1e-2
    -0x3333333333333334, -0x3333333333333333,  # 1e-1
    -0x8000000000000000, 0x0000000000000000,  # 1e0
    -0x6000000000000000, 0x0000000000000000,  # 1e1
    -0x3800000000000000, 0x0000000000000000,  # 1e2
    -0x0600000000000000, 0x0000000000000000,  # 1e3
    -0x63C0000000000000, 0x0000000000000000,  # 1e4
    -0x3CB0000000000000, 0x0000000000000000,  # 1e5
    -0x0BDC000000000000, 0x0000000000000000,  # 1e6
    -0x6769800000000000, 0x0000000000000000,  # 1e7
    -0x4143E00000000000, 0x0000000000000000,  # 1e8
    -0x1194D80000000000, 0x0000000000000000,  # 1e9
    -0x6AFD070000000000, 0x0000000000000000,  # 1e10
    -0x45BC48C000000000, 0x0000000000000000,  # 1e11
    -0x172B5AF000000000, 0x0000000000000000,  # 1e12
    -0x6E7B18D600000000, 0x0000000000000000,  # 1e13
    -0x4A19DF0B80000000, 0x0000000000000000,  # 1e14
    -0x1CA056CE60000000, 0x0000000000000000,  # 1e15
    -0x71E43640FC000000, 0x0000000000000000,  # 1e16
    -0x4E5D43D13B000000, 0x0000000000000000,  # 1e17
    -0x21F494C589C00000, 0x0000000000000000,  # 1e18
    -0x7538DCFB76180000, 0x0000000000000000,  # 1e19
    -0x5287143A539E0000, 0x0000000000000000,  # 1e20
    -0x2728D948E8858000, 0x0000000000000000,  # 1e21
    -0x787987CD91537000, 0x0000000000000000,  # 1e22
    -0x5697E9C0F5A84C00, 0x0000000000000000,  # 1e23
    -0x2C3DE43133125F00, 0x0000000000000000,  # 1e24
    -0x7BA6AE9EBFEB7B60, 0x0000000000000000,  # 1e25
    -0x5A905A466FE65A38, 0x0000000000000000,  # 1e26
    -0x313470D80BDFF0C6, 0x0000000000000000,  # 1e27
    -0x7EC0C687076BF67C, 0x4000000000000000,  # 1e28
    -0x5E70F828C946F41B, 0x5000000000000000,  # 1e29
    -0x360D3632FB98B122, -0x5C00000000000000,  # 1e30
    -0x039083BFBA7EDD6A, 0x4D00000000000000,  # 1e31
    -0x623A5257D48F4A63, -0x0FE0000000000000,  # 1e32
    -0x3AC8E6EDC9B31CFB, 0x6C28000000000000,  # 1e33
    -0x097B20A93C1FE43A, -0x38CE000000000000,  # 1e34
    -0x65ECF469C593EEA4, 0x3C7F400000000000,  # 1e35
    -0x3F68318436F8EA4D, 0x4B9F100000000000,  # 1e36
    -0x0F423DE544B724E0, 0x1E86D40000000000,  # 1e37
    -0x698966AF4AF2770C, 0x1314448000000000,  # 1e38
    -0x43EBC05B1DAF14CF, 0x17D955A000000000,  # 1e39
    -0x14E6B071E51ADA03, 0x5DCFAB0800000000,  # 1e40
    -0x6D102E472F30C842, 0x5AA1CAE500000000,  # 1e41
    -0x485439D8FAFCFA53, -0x0EB5C261C0000000,  # 1e42
    -0x1A69484F39BC38E7, 0x6D9CCD05D0000000,  # 1e43
    -0x7081CD318415A391, -0x1B7DFFDC5E000000,  # 1e44
    -0x4CA2407DE51B0C75, -0x225D7FD375800000,  # 1e45
    -0x1FCAD09D5E61CF92, -0x2AF4DFC852E00000,  # 1e46
    -0x73DEC2625AFD21BB, 0x4526F422CC340000,  # 1e47
    -0x50D672FAF1BC6A2A, -0x698F4ED480BF0000,  # 1e48
    -0x250C0FB9AE2B84B4, 0x3C0CDD765F114000,  # 1e49
    -0x772789D40CDB32F1, -0x5A77F59604953800,  # 1e50
    -0x54F16C491011FFAD, -0x7115F2FB85BA8600,  # 1e51
    -0x2A2DC75B54167F98, 0x72A4904598D6D880,  # 1e52
    -0x7A5C9C99148E0FBF, 0x47A6DA2B7F864750,  # 1e53
    -0x58F3C3BF59B193AF, -0x666F6F49A09826DC,  # 1e54
    -0x2F30B4AF301DF89B, -0x000B4B1C08BE3093,  # 1e55
    -0x7D7E70ED7E12BB61, -0x40070EF18576DE5B,  # 1e56
    -0x5CDE0D28DD976A39, -0x5008D2ADE6D495F2,  # 1e57
    -0x3415907314FD44C7, -0x640B07596089BB6F,  # 1e58
    -0x011AF48FDA3C95F8, 0x02F236D04753D5B5,  # 1e59
    -0x60B0D8D9E865DDBB, 0x01D762422C946591,  # 1e60
    -0x38DD0F10627F552A, 0x424D3AD2B7B97EF6,  # 1e61
    -0x071452D47B1F2A75, -0x2D1F76789A58214D,  # 1e62
    -0x646CB3C4CCF37A89, 0x63CC55F49F88EB30,  # 1e63
    -0x3D87E0B60030592B, 0x3CBF6B71C76B25FC,  # 1e64
    -0x0CE9D8E3803C6F76, -0x7410B9B1C6BA1085,  # 1e65
    -0x6812278E3025C5AA, -0x688A740F1C344A53,  # 1e66
    -0x4216B171BC2F3714, 0x3D52EEED1CBEA318,  # 1e67
    -0x129C5DCE2B3B04D9, 0x4CA7AAA863EE4BDE,  # 1e68
    -0x6BA1BAA0DB04E308, -0x70173556C18B1095,  # 1e69
    -0x468A294911C61BCA, -0x4C1D02AC71EDD4BB,  # 1e70
    -0x182CB39B5637A2BC, 0x60DBBCA87196B617,  # 1e71
    -0x6F1BF04115E2C5B6, -0x4376AA16B901CE32,  # 1e72
    -0x4AE2EC515B5B7723, 0x6BABAB6398BDBE42,  # 1e73
    -0x1D9BA765B23254EC, -0x396969C38112D22E,  # 1e74
    -0x7281489F8F5F7514, -0x03E1E21A30ABC35D,  # 1e75
    -0x4F219AC773375258, 0x3B25A55F43294BCC,  # 1e76
    -0x22EA0179500526EE, 0x49EF0EB713F39EBF,  # 1e77
    -0x75D240EBD2033855, 0x6E3569326C784338,  # 1e78
    -0x5346D126C684066A, 0x49C2C37F07965405,  # 1e79
    -0x2818857078250805, -0x23CC8BA1368416F9,  # 1e80
    -0x790F53664B172503, 0x69A028BB3DED71A4,  # 1e81
    -0x5753283FDDDCEE44, -0x3BF7CD15F29731F3,  # 1e82
    -0x2D27F24FD55429D5, -0x0AF5C05B6F3CFE6F,  # 1e83
    -0x7C38F771E5549A25, 0x792667C6DA79E0FB,  # 1e84
    -0x5B47354E5EA9C0AE, 0x577001B891185939,  # 1e85
    -0x321902A1F65430DA, -0x12B3FDD94AA19079,  # 1e86
    -0x7F4FA1A539F49E88, 0x544F8158315B05B5,  # 1e87
    -0x5F238A0E8871C62A, 0x696361AE3DB1C722,  # 1e88
    -0x36EC6C922A8E37B4, 0x03BC3A19CD1E38EA,  # 1e89
    -0x04A787B6B531C5A1, 0x04AB48A04065C724,  # 1e90
    -0x62E8B4D2313F1B85, 0x62EB0D64283F9C77,  # 1e91
    -0x3BA2E206BD8EE266, 0x3BA5D0BD324F8395,  # 1e92
    -0x0A8B9A886CF29B00, -0x3570BB13811C9B86,  # 1e93
    -0x669740954417A0E0, 0x7E998B13CF4E1ECC,  # 1e94
    -0x403D10BA951D8918, -0x61C012273CDE5981,  # 1e95
    -0x104C54E93A64EB5E, -0x3A3016B10C15EFE1,  # 1e96
    -0x6A2FB511C47F131B, -0x445E0E2EA78DB5ED,  # 1e97
    -0x44BBA256359ED7E1, 0x2A8A6E45AE8EDC98,  # 1e98
    -0x15EA8AEBC3068DDA, -0x0AD2F628E5CD6C42,  # 1e99
    -0x6DB296D359E418A8, 0x593C2626705F9C57,  # 1e100
    -0x491F3C88305D1ED2, 0x6F8B2FB00C77836D,  # 1e101
    -0x1B670BAA3C746686, 0x0B6DFB9C0F956448,  # 1e102
    -0x7120674A65C8C014, 0x4724BD4189BD5EAD,  # 1e103
    -0x4D68811CFF3AF019, 0x58EDEC91EC2CB658,  # 1e104
    -0x20C2A1643F09AC1F, 0x2F2967B66737E3EE,  # 1e105
    -0x7479A4DEA7660B94, -0x42861F2DFF7D118B,  # 1e106
    -0x51980E16513F8E79, -0x1327A6F97F5C55EE,  # 1e107
    -0x25FE119BE58F7217, -0x17F190B7DF336B6A,  # 1e108
    -0x77BECB016F79A74E, 0x3109058D147FDCDE,  # 1e109
    -0x55AE7DC1CB581122, -0x42B4B90FA6602BEA,  # 1e110
    -0x2B1A1D323E2E156A, 0x6C9E18AC7007C91B,  # 1e111
    -0x7AF0523F66DCCD62, 0x03E2CF6BC604DDB1,  # 1e112
    -0x59AC66CF409400BB, -0x7B247CB94879EAE3,  # 1e113
    -0x3017808310B900EA, -0x19ED9BE79A98659C,  # 1e114
    -0x7E0EB051EA73A092, 0x4FCB7E8F3F60C07F,  # 1e115
    -0x5D925C66651088B7, -0x1C41A1CCF0C70F62,  # 1e116
    -0x34F6F37FFE54AAE4, 0x5CADF5BFD3072CC6,  # 1e117
    -0x0234B05FFDE9D59D, 0x73D9732FC7C8F7F7,  # 1e118
    -0x6160EE3BFEB22582, 0x2867E7FDDCDD9AFB,  # 1e119
    -0x39B929CAFE5EAEE3, -0x4D7E1E02ABEAFE47,  # 1e120
    -0x0827743DBDF65A9B, 0x1F225A7CA91A4227,  # 1e121
    -0x6518A8A696B9F8A1, 0x3375788DE9B06959,  # 1e122
    -0x3E5ED2D03C6876C9, 0x0052D6B1641C83AF,  # 1e123
    -0x0DF687844B82947C, -0x3F9873A242DC5B65,  # 1e124
    -0x68BA14B2AF319CCE, -0x07BF484569C9B91F,  # 1e125
    -0x42E899DF5AFE0401, -0x49AF1A56C43C2767,  # 1e126
    -0x13A2C05731BD8501, -0x5C1AE0EC754B3141,  # 1e127
    -0x6C45B8367F167321, -0x3990CC93C94EFEC8,  # 1e128
    -0x475726441EDC0FE9, -0x47F4FFB8BBA2BE7B,  # 1e129
    -0x192CEFD5269313E3, -0x59F23FA6EA8B6E1A,  # 1e130
    -0x6FBC15E5381BEC6E, -0x783767C8529724D0,  # 1e131
    -0x4BAB1B5E8622E789, 0x29BABE4598C311FC,  # 1e132
    -0x1E95E23627ABA16C, -0x0BD69229010C2985,  # 1e133
    -0x731DAD61D8CB44E3, 0x1899E4A65F58660D,  # 1e134
    -0x4FE518BA4EFE161C, 0x5EC05DCFF72E7F90,  # 1e135
    -0x23DE5EE8E2BD9BA3, 0x76707543F4FA1F74,  # 1e136
    -0x766AFB518DB68146, 0x6A06494A791C53A9,  # 1e137
    -0x5405BA25F1242197, 0x0487DB9D17636893,  # 1e138
    -0x290728AF6D6D29FD, 0x45A9D2845D3C42B7,  # 1e139
    -0x79A4796DA4643A3E, 0x0B8A2392BA45A9B3,  # 1e140
    -0x580D97C90D7D48CE, -0x719353889728EBE1,  # 1e141
    -0x2E10FDBB50DC9B01, 0x3207D795430CD927,  # 1e142
    -0x7CCA9E951289E0E1, 0x7F44E6BD49E807B9,  # 1e143
    -0x5BFD463A572C5919, 0x5F16206C9C6209A7,  # 1e144
    -0x32FC97C8ECF76F5F, 0x36DBA887C37A8C10,  # 1e145
    -0x7FDDDEDD941AA59C, -0x3DB6B6AB25D36876,  # 1e146
    -0x5FD55694F9214F03, -0x0D246455EF484293,  # 1e147
    -0x37CAAC3A3769A2C3, 0x6F92829494E5ACC8,  # 1e148
    -0x05BD5748C5440B74, -0x3488DCC645E0E806,  # 1e149
    -0x6396568D7B4A8729, -0x00D589FBEBAC9104,  # 1e150
    -0x3C7BEC30DA1D28F3, -0x010AEC7AE697B545,  # 1e151
    -0x0B9AE73D10A4732F, 0x7EB258665FC25D6A,  # 1e152
    -0x6740D0862A66C7FE, -0x10D088C00426859E,  # 1e153
    -0x411104A7B50079FD, -0x5504AAF005302705,  # 1e154
    -0x115545D1A240987C, -0x6A45D5AC067C30C7,  # 1e155
    -0x6AD54BA305685F4E, -0x226BA58B840D9E7C,  # 1e156
    -0x458A9E8BC6C27721, -0x6B068EEE6511061B,  # 1e157
    -0x16ED462EB87314E9, 0x7A37CD5601AAB85E,  # 1e158
    -0x6E544BDD3347ED12, -0x539D1FAA3EF54CC5,  # 1e159
    -0x49E95ED48019E856, 0x577B986B314D600A,  # 1e160
    -0x1C63B689A020626C, -0x12A5817A025F47F4,  # 1e161
    -0x71BE521604143D83, 0x14588F13BE847308,  # 1e162
    -0x4E2DE69B85194CE4, 0x596EB2D8AE258FC9,  # 1e163
    -0x21B96042665FA01D, 0x6FCA5F8ED9AEF3BC,  # 1e164
    -0x7513DC297FFBC412, 0x25DE7BB9480D5855,  # 1e165
    -0x5258D333DFFAB517, -0x50A9E55865EF5195,  # 1e166
    -0x26EF0800D7F9625C, 0x1B2BA1518094DA05,  # 1e167
    -0x7855650086FBDD7A, -0x6F04BB2D0FA2F7BD,  # 1e168
    -0x566ABE40A8BAD4D8, 0x353A1607AC744A54,  # 1e169
    -0x2C056DD0D2E98A0E, 0x42889B8997915CE9,  # 1e170
    -0x7B8364A283D1F649, 0x69956135FEBADA12,  # 1e171
    -0x5A643DCB24C673DB, 0x43FAB9837E699096,  # 1e172
    -0x30FD4D3DEDF810D2, -0x6B06981BA1FC0B44,  # 1e173
    -0x7E9E5046B4BB0A83, 0x1D1BE0EEBAC278F6,  # 1e174
    -0x5E45E45861E9CD24, 0x6462D92A69731733,  # 1e175
    -0x35D75D6E7A64406D, 0x7D7B8F7503CFDCFF,  # 1e176
    -0x034D34CA18FD5088, 0x5CDA735244C3D43F,  # 1e177
    -0x621040FE4F9E5255, 0x3A0888136AFA64A8,  # 1e178
    -0x3A94513DE385E6EA, 0x088AAA1845B8FDD1,  # 1e179
    -0x0939658D5C6760A5, -0x7552AB61A8D8C2BA,  # 1e180
    -0x65C3DF7859C09C67, 0x36AC54E2F678864C,  # 1e181
    -0x3F34D7567030C381, -0x7BA895E44BE95822,  # 1e182
    -0x0F020D2C0C3CF461, 0x656D44A2A11C51D6,  # 1e183
    -0x6961483B87A618BD, -0x609BB51A5B4E4CDA,  # 1e184
    -0x43B99A4A698F9EEC, -0x78C2A260F221E011,  # 1e185
    -0x14A800DD03F386A7, -0x56F34AF92EAA5815,  # 1e186
    -0x6CE9008A22783428, 0x09A7F12442D588F3,  # 1e187
    -0x482340ACAB164132, 0x0C11ED6D538AEB30,  # 1e188
    -0x1A2C10D7D5DBD17F, -0x70E9973757925A05,  # 1e189
    -0x705B8A86E5A962F0, -0x0691FE8296BB7843,  # 1e190
    -0x4C726D289F13BBAB, 0x37C981DCC395A9AD,  # 1e191
    -0x1F8F0872C6D8AA96, -0x7A441DAC0B84EBE8,  # 1e192
    -0x73B96547BC476A9E, -0x6C6A928B87331371,  # 1e193
    -0x50A7BE99AB594545, 0x387AC8D1970027B3,  # 1e194
    -0x24D1AE40162F9696, 0x06997B05FCC0319F,  # 1e195
    -0x77030CE80DDDBE1E, 0x441FECE3BDF81F04,  # 1e196
    -0x54C3D02211552DA6, -0x2AD817E35289D93C,  # 1e197
    -0x29F4C42A95AA790F, -0x758E1DDC272C4F8B,  # 1e198
    -0x7A38FA9A9D8A8BAA, -0x0978D2A9987BB1B6,  # 1e199
    -0x58C7394144ED2E94, -0x4BD70753FE9A9E24,  # 1e200
    -0x2EF9079196287A39, -0x1ECCC928FE4145AD,  # 1e201
    -0x7D5BA4BAFDD94C64, -0x133FFDB99EE8CB8C,  # 1e202
    -0x5CB28DE9BD4F9F7C, 0x27F002D7F95D0191,  # 1e203
    -0x33DF31642CA3875B, 0x31EC038DF7B441F5,  # 1e204
    -0x00D6FDBD37CC6932, 0x7E67047175A15272,  # 1e205
    -0x60865E9642DFC1BF, 0x0F0062C6E984D387,  # 1e206
    -0x38A7F63BD397B22F, 0x52C07B78A3E60869,  # 1e207
    -0x06D1F3CAC87D9EBB, -0x588F65A93320757D,  # 1e208
    -0x6443385EBD4E8335, -0x77599F89BFF4496E,  # 1e209
    -0x3D5406766CA22402, 0x6ACFF893D00EA436,  # 1e210
    -0x0CA9081407CAAD02, 0x0583F6B8C4124D44,  # 1e211
    -0x67E9A50C84DEAC22, -0x3C8D85CC85748FB5,  # 1e212
    -0x41E40E4FA616572A, 0x744F18C0592E4C5D,  # 1e213
    -0x125D11E38F9BECF4, 0x1162DEF06F79DF74,  # 1e214
    -0x6B7A2B2E39C17419, -0x752234A9BA53D457,  # 1e215
    -0x4658B5F9C831D11F, 0x6D953E2BD7173693,  # 1e216
    -0x17EEE3783A3E4567, -0x370572493322FBC8,  # 1e217
    -0x6EF54E2B2466EB60, 0x1D9C9892400A22A3,  # 1e218
    -0x4AB2A1B5ED80A638, 0x2503BEB6D00CAB4C,  # 1e219
    -0x1D5F4A2368E0CFC6, 0x2E44AE64840FD61E,  # 1e220
    -0x725B8E56218C81DC, 0x5CEAECFED289E5D3,  # 1e221
    -0x4EF271EBA9EFA253, 0x7425A83E872C5F48,  # 1e222
    -0x22AF0E66946B8AE8, -0x2ED0EDB1D70888E6,  # 1e223
    -0x75AD69001CC336D1, -0x7D42948F26655590,  # 1e224
    -0x5318C34023F40485, 0x636CC64D1001550C,  # 1e225
    -0x27DEF4102CF105A6, 0x3C47F7E05401AA4F,  # 1e226
    -0x78EB588A1C16A388, 0x65ACFAEC34810A72,  # 1e227
    -0x57262EACA31C4C6A, 0x7F1839A741A14D0E,  # 1e228
    -0x2CEFBA57CBE35F84, 0x1EDE48111209A051,  # 1e229
    -0x7C15D476DF6E1BB3, -0x6CB512F554B9FBCD,  # 1e230
    -0x5B1B49949749A2A0, -0x07E257B2A9E87AC0,  # 1e231
    -0x31E21BF9BD1C0B47, 0x36251260AB9D668F,  # 1e232
    -0x7F2D517C1631870D, -0x3E28D48394BD9FE6,  # 1e233
    -0x5EF8A5DB1BBDE8D0, -0x4DB309A479ED07E0,  # 1e234
    -0x36B6CF51E2AD6304, -0x211FCC0D986849D8,  # 1e235
    -0x046483265B58BBC4, 0x169840EF017DA3B2,  # 1e236
    -0x62BED1F7F917755B, -0x71E0D76A9F1179B1,  # 1e237
    -0x3B6E8675F75D52B2, -0x0E590D4546D5D81D,  # 1e238
    -0x0A4A28137534A75E, -0x51EF5096988B4E24,  # 1e239
    -0x666E590C2940E89B, -0x5335925E1F5710D6,  # 1e240
    -0x4009EF4F339122C1, 0x17FD090A58D32AF4,  # 1e241
    -0x100C6B2300756B72, -0x2203B4B310F80A4F,  # 1e242
    -0x6A07C2F5E0496327, 0x4ABDAF101564F98F,  # 1e243
    -0x4489B3B3585BBBF1, -0x6292E52BE541C80E,  # 1e244
    -0x15AC20A02E72AAED, -0x7B379E76DE923A12,  # 1e245
    -0x6D8B94641D07AAD4, 0x32FD3CF5B4E49BB5,  # 1e246
    -0x48EE797D24499589, 0x3FBC8C33221DC2A2,  # 1e247
    -0x1B2A17DC6D5BFAEB, 0x0FABAF3FEAA5334B,  # 1e248
    -0x70FA4EE9C4597CD3, 0x29CB4D87F2A7400F,  # 1e249
    -0x4D38E2A4356FDC08, 0x743E20E9EF511013,  # 1e250
    -0x20871B4D42CBD30A, -0x6EB256DB94DAABE9,  # 1e251
    -0x7454711049BF63E6, 0x1AD089B6C2F7548F,  # 1e252
    -0x51698D545C2F3CE0, -0x5E7B53DB8C4AD64E,  # 1e253
    -0x25C3F0A9733B0C18, -0x361A28D26F5D8BE1,  # 1e254
    -0x779A7669E804E78F, 0x7E2FA67C7A658893,  # 1e255
    -0x5581140462062173, -0x22446FE467011548,  # 1e256
    -0x2AE159057A87A9CF, 0x552A74227F3EA566,  # 1e257
    -0x7ACCD7A36C94CA22, -0x2AC5776A7078D8A0,  # 1e258
    -0x59800D8C47B9FCAA, -0x7576D5450C970EC8,  # 1e259
    -0x2FE010EF59A87BD4, 0x2D2B7569B0432D86,  # 1e260
    -0x7DEC0A9598094D65, -0x63C4D69DF1D6038C,  # 1e261
    -0x5D670D3AFE0BA0BE, -0x7CB60C456E4B8470,  # 1e262
    -0x34C0D089BD8E88ED, 0x241C70A936219A74,  # 1e263
    -0x01F104AC2CF22B29, -0x12DC732C7C55FEEF,  # 1e264
    -0x6136A2EB9C175AFA, -0x0BC9C7FBCDB5BF55,  # 1e265
    -0x39844BA6831D31B8, -0x4EBC39FAC1232F2A,  # 1e266
    -0x07E55E9023E47E26, -0x226B4879716BFAF5,  # 1e267
    -0x64EF5B1A166ECED8, -0x35830D4BE6E37CD9,  # 1e268
    -0x3E2B31E09C0A828E, -0x02E3D09EE09C5C0F,  # 1e269
    -0x0DB5FE58C30D2331, -0x439CC4C698C37313,  # 1e270
    -0x6891BEF779E835FF, -0x2A41FAFC1F7A27EC,  # 1e271
    -0x42B62EB55862437E, 0x4B2D8644D8A74E19,  # 1e272
    -0x1363BA62AE7AD45E, -0x22071829F12EDE61,  # 1e273
    -0x6C1E547DAD0CC4BB, -0x35446F1A36BD4AFC,  # 1e274
    -0x4725E99D184FF5E9, 0x3D6A751F3B936244,  # 1e275
    -0x18EF64045E63F363, 0x0CC512670A783AD5,  # 1e276
    -0x6F959E82BAFE781E, 0x27FB2B80668B24C6,  # 1e277
    -0x4B7B062369BE1626, -0x4E06099F7FD21209,  # 1e278
    -0x1E59C7AC442D9BAF, 0x5E7873F8A0396974,  # 1e279
    -0x72F81CCBAA9C814E, -0x24F4B7849BDC1E17,  # 1e280
    -0x4FB623FE9543A1A1, -0x6E31E565C2D3259D,  # 1e281
    -0x23A3ACFE3A948A09, 0x7641A140CC7810FC,  # 1e282
    -0x76464C1EE49CD646, -0x5616FB378034F562,  # 1e283
    -0x53D7DF269DC40BD7, 0x546345FA9FBDCD45,  # 1e284
    -0x28CDD6F045350ECD, -0x5683E886B852BF6A,  # 1e285
    -0x7980A6562B412940, 0x49ED8EABCCCC485E,  # 1e286
    -0x57E0CFEBB6117390, 0x5C68F256BFFF5A75,  # 1e287
    -0x2DD903E6A395D074, 0x73832EEC6FFF3112,  # 1e288
    -0x7CA7A270263DA249, -0x37CE02AC3A008154,  # 1e289
    -0x5BD18B0C2FCD0ADB, -0x45C183574880A1AA,  # 1e290
    -0x32C5EDCF3BC04D91, 0x28CE1BD2E55F35EC,  # 1e291
    -0x7FBBB4A18558307B, 0x7980D163CF5B81B4,  # 1e292
    -0x5FAAA1C9E6AE3C9A, -0x281EFA433CCD9DE0,  # 1e293
    -0x37954A3C6059CBC0, -0x7226B8D40C010558,  # 1e294
    -0x057A9CCB78703EB0, -0x4EB067090F0146AE,  # 1e295
    -0x636CA1FF2B46272E, 0x6ED1BF9A569F33D4,  # 1e296
    -0x3C47CA7EF617B0F9, 0x0A862F80EC4700C9,  # 1e297
    -0x0B59BD1EB39D9D38, -0x32D8449ED8A73F05,  # 1e298
    -0x6718163330428243, -0x7FC72AE347688763,  # 1e299
    -0x40DE1BBFFC5322D4, -0x1FB8F59C1942A93C,  # 1e300
    -0x1115A2AFFB67EB88, 0x1858CCFCE06CAC75,  # 1e301
    -0x6AAD85ADFD20F335, 0x0F37801E0C43EBC9,  # 1e302
    -0x4558E7197C693003, -0x2CFA9FDA70AB1945,  # 1e303
    -0x16AF20DFDB837C03, 0x47C6B82EF32A206A,  # 1e304
    -0x6E2D748BE9322D82, 0x4CDC331D57FA5442,  # 1e305
    -0x49B8D1AEE37EB8E3, -0x1FECC01B520716AD,  # 1e306
    -0x1C27061A9C5E671B, 0x58180FDDD97723A7,  # 1e307
    -0x719863D0A1BB0071, 0x570F09EAA7EA7649,  # 1e308
    -0x4DFE7CC4CA29C08D, 0x2CD2CC6551E513DB,  # 1e309
    -0x217E1BF5FCB430B1, -0x07F8808159A1A72E,  # 1e310
    -0x74EED179BDF09E6F, -0x04FB5050D805087D,  # 1e311
    -0x522A85D82D6CC60A, 0x79C5DB9AF1F9B564,  # 1e312
    -0x26B5274E38C7F78C, 0x18375281AE7822BD,  # 1e313
    -0x78313890E37CFAB8, -0x70DD6C6EF2F4EA4A,  # 1e314
    -0x563D86B51C5C3966, -0x4D14C78AAFB224DD,  # 1e315
    -0x2BCCE862637347BF, 0x5FA60692A46151EC,  # 1e316
    -0x7B60113D7E280CD8, -0x24383BE459432CCC,  # 1e317
    -0x5A38158CDDB2100D, 0x12B9B522906C0801,  # 1e318
    -0x30C61AF0151E9411, -0x2897DD94CB78F5FF,  # 1e319
    -0x7E7BD0D60D331C8B, -0x195EEA7CFF2B99BF,  # 1e320
    -0x5E1AC50B907FE3AD, 0x60495AE3C1097FD1,  # 1e321
    -0x35A1764E749FDC98, 0x385BB19CB14BDFC5,  # 1e322
    -0x0309D3E211C7D3BE, 0x46729E03DD9ED7B6,  # 1e323
    -0x61E6246D4B1CE457, 0x6C07A2C26A8346D2,  # 1e324
    -0x3A5FAD889DE41D6D, -0x38F6748CFADBE77A,  # 1e325
    -0x08F798EAC55D24C8, -0x473411B03992E158,  # 1e326
    -0x659ABF92BB5A36FD, 0x737F74F1DC043329,  # 1e327
    -0x3F016F776A30C4BC, 0x505F522E53053FF3,  # 1e328
    -0x0EC1CB5544BCF5EB, 0x647726B9E7C68FF0,  # 1e329
    -0x69391F154AF619B3, 0x5ECA783430DC19F6,  # 1e330
    -0x438766DA9DB3A020, -0x4982E9BEC2ECDF8D,  # 1e331
    -0x1469409145208828, -0x1BE3A42E73A81770,  # 1e332
    -0x6CC1C85ACB345519, -0x716E469D08490EA6,  # 1e333
    -0x47F23A717E016A5F, 0x723627BBB5A4ADB1,  # 1e334
    -0x19EEC90DDD81C4F7, -0x313C4E555CF226E3,  # 1e335
    -0x70353DA8AA711B1A, 0x213A4F0AA5E8A7B2,  # 1e336
    -0x4C428D12D50D61E1, -0x56771D32B09D2E62,  # 1e337
    -0x1F5330578A50BA59, -0x6C14E47F5CC479FA,  # 1e338
    -0x7393FE36B6727478, -0x438D0ECF99FACC3C,  # 1e339
    -0x5078FDC4640F1196, -0x1470528380797F4B,  # 1e340
    -0x24973D357D12D5FB, -0x598C67246097DF1E,  # 1e341
)
