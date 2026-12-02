#include "_fake_defines.h"
#include "_fake_typedefs.h"

/* C11 7.3.1: spelling and unevaluated builtin type queries. The direct
 * Linux double-complex ABI subset owns these three component providers;
 * float/long-double complex values and arithmetic remain unsupported. */
#ifndef __cplusplus
#ifndef complex
#define complex _Complex
#endif
#if defined(__linux__) && (defined(__x86_64__) || defined(__aarch64__))
double creal(double complex value);
double cimag(double complex value);
double complex conj(double complex value);
#endif
#endif
