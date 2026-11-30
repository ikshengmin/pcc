"""The CLI's routes for C++, Go, Rust and Java sources (Command-line entry).

docs/multilanguage-roadmap.md, "Command-line entry": no language is pending
any more; Go, Rust and Java route to their program modules (run by
tests/go/test_go_cli_program.py, tests/rust/test_rust_cli_program.py,
tests/java/test_java_cli_program.py). A compiler without a frontend (native
pcc1 today) reports frontend_unavailable_message instead of parsing C.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from pcc.driver.cli_language_entry import (
    frontend_unavailable_message, go_unavailable_message, is_go_program, is_java_program,
    is_rust_program, pending_language_entry, pending_language_message,
)


@pytest.mark.parametrize("name", ["a.c", "a.cpp", "a.py", "a.rs", "a.go", "A.java", "a.javax", "rs", ""])
def test_no_language_is_pending(name):
    assert pending_language_entry(name) is None and pending_language_message(name) == ""


@pytest.mark.parametrize("name,predicate", [
    ("x.go", is_go_program), ("X.GO", is_go_program), ("x.rs", is_rust_program), ("X.RS", is_rust_program),
    ("Main.java", is_java_program), ("MAIN.JAVA", is_java_program),
])
def test_program_routes_are_recognized_by_suffix(name, predicate):
    assert predicate(name) and not predicate(name + "x")


@pytest.mark.parametrize("language,name", [("Go", "x.go"), ("Rust", "x.rs"), ("Java", "Main.java")])
def test_a_compiler_without_the_frontend_reports_it(language, name):
    message = frontend_unavailable_message(language, name)
    assert message.startswith("Error: " + language + " source " + name
                              + " has no command-line program entry in this compiler")
    assert go_unavailable_message("x.go") == frontend_unavailable_message("Go", "x.go")


PCC1 = os.environ.get("PCC1")


@pytest.mark.skipif(not PCC1, reason="PCC1 lane unrun: set PCC1 to a native pcc1 built from this source")
@pytest.mark.parametrize("language,name,text", [
    ("Go", "hello.go", "package main\n\nfunc main() { println(42) }\n"),
    ("Rust", "hello.rs", "fn main() { let x = 42; println!(\"{x}\"); }\n"),
    ("Java", "Main.java", "public class Main { public static void main(String[] a) { System.out.println(42); } }\n"),
])
def test_pcc1_reports_its_missing_frontends(language, name, text, tmp_path):
    source = tmp_path / name
    source.write_text(text)
    result = subprocess.run([PCC1, str(source), "-o", str(tmp_path / "out")],
                            capture_output=True, text=True, timeout=300)
    assert result.returncode == 1, result.stderr
    assert ("Error: " + language + " source " + str(source)
            + " has no command-line program entry in this compiler") in result.stderr
