"""Source languages whose frontends have no command-line program entry yet.

`pcc FILE`, `python -m pcc FILE` and `pcc1 FILE` share this table (all three
reach cli_core in process). A file of a listed language (Java) fails here
with an explicit boundary instead of being parsed as C. Go and Rust have
program routes (pcc/driver/cli_go_program.py, cli_rust_program.py), imported
lazily; a compiler without that frontend reports
frontend_unavailable_message instead. Each row is an
explicitly_unimplemented feature in specs/features/<language>.json; the plan
that removes the rows is "Command-line entry" in docs/multilanguage-roadmap.md.
"""

ROADMAP = "docs/multilanguage-roadmap.md, Command-line entry"

# (suffix, language, what exists and what the program entry still needs)
_PENDING = (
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
RUST_SUFFIX = ".rs"


def is_go_program(path: str) -> bool:
    return (path or "").lower().endswith(GO_SUFFIX)


def is_rust_program(path: str) -> bool:
    return (path or "").lower().endswith(RUST_SUFFIX)


def frontend_unavailable_message(language: str, path: str) -> str:
    """A pcc without this frontend (native pcc1 today) reports this."""
    return ("Error: " + language + " source " + path + " has no command-line program entry in this compiler: "
            "the " + language + " frontend is not part of native pcc1 yet; use the host pcc"
            " (" + ROADMAP + ")")


def go_unavailable_message(path: str) -> str:
    return frontend_unavailable_message("Go", path)


def pending_language_message(path: str) -> str:
    """The CLI error for PATH, or "" when its language is not pending."""
    found = pending_language_entry(path)
    if found is None:
        return ""
    language, reason = found
    return ("Error: " + language + " source " + path
            + " has no command-line program entry yet: " + reason
            + " (" + ROADMAP + ")")
