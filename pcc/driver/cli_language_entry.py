"""Source languages whose frontends have no command-line program entry yet.

`pcc FILE`, `python -m pcc FILE` and `pcc1 FILE` share this table (all three
reach cli_core in process). A file of a listed language (Rust, Java) fails
here with an explicit boundary instead of being parsed as C. Go has a program
route (pcc/driver/cli_go_program.py), imported lazily; a compiler without
the Go frontend reports go_unavailable_message instead. Each row is an
explicitly_unimplemented feature in specs/features/<language>.json; the plan
that removes the rows is "Command-line entry" in docs/multilanguage-roadmap.md.
"""

ROADMAP = "docs/multilanguage-roadmap.md, Command-line entry"

# (suffix, language, what exists and what the program entry still needs)
_PENDING = (
    (".rs", "Rust",
     "the Rust frontend compiles library functions (pcc.frontends.rust.compile_rust); "
     "fn main startup and println! output are not implemented"),
    (".java", "Java",
     "the Java frontend compiles one static method (pcc.frontends.java.compile_source); "
     "main(String[]) startup and System.out are not implemented"),
)


def pending_language_entry(path: str):
    """Return (language, reason) when PATH's language has no CLI entry, else None."""
    lower = (path or "").lower()
    index = 0
    while index < len(_PENDING):
        suffix, language, reason = _PENDING[index]
        if lower.endswith(suffix):
            return language, reason
        index += 1
    return None


GO_SUFFIX = ".go"


def is_go_program(path: str) -> bool:
    return (path or "").lower().endswith(GO_SUFFIX)


def go_unavailable_message(path: str) -> str:
    """A pcc without the Go frontend (native pcc1 today) reports this."""
    return ("Error: Go source " + path + " has no command-line program entry in this compiler: "
            "the Go frontend is not part of native pcc1 yet; use the host pcc"
            " (" + ROADMAP + ")")


def pending_language_message(path: str) -> str:
    """The CLI error for PATH, or "" when its language is not pending."""
    found = pending_language_entry(path)
    if found is None:
        return ""
    language, reason = found
    return ("Error: " + language + " source " + path
            + " has no command-line program entry yet: " + reason
            + " (" + ROADMAP + ")")
