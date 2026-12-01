#include "_fake_defines.h"
#include "_fake_typedefs.h"

/* C11 7.3.1: the spelling macro is available for direct unevaluated
 * builtin type queries. Complex value operations and their ABI remain
 * explicitly unsupported; this is not a complete C complex library. */
#ifndef __cplusplus
#ifndef complex
#define complex _Complex
#endif
#endif
