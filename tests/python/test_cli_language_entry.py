"""The CLI's explicit boundary for Rust, Go and Java sources without a program entry.

Step 1 of "Command-line entry" in docs/multilanguage-roadmap.md: these files
reach their language's boundary instead of the C frontend. The host CLI and
`python -m pcc` are executed here; pcc1 runs the same cli_core code in
process, and its execution is the PCC1 lane below (unrun without one).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pcc.driver.cli_core import cli_main
from pcc.driver.cli_language_entry import (
    frontend_unavailable_message, go_unavailable_message, is_go_program, is_rust_program,
    pending_language_entry, pending_language_message,
)

ROOT = Path(__file__).resolve().parents[2]

PROGRAMS = {
    "Hello.java": ("Java", "public class Hello {\n    public static void main(String[] args) {\n"
                           "        System.out.println(42);\n    }\n}\n"),
}


@pytest.mark.parametrize("name,language", [
    ("C.java", "Java"), ("dir/x.JAVA", "Java"),
])
def test_pending_languages_are_recognized_by_suffix(name, language):
    found = pending_language_entry(name)
    assert found is not None and found[0] == language
    message = pending_language_message(name)
    assert message.startswith("Error: " + language + " source " + name)
    assert "no command-line program entry yet" in message


@pytest.mark.parametrize("name", ["a.c", "a.cpp", "a.py", "a.rsx", "a.go", "a.rs", "a.javax", "rs", ""])
def test_other_inputs_keep_their_route(name):
    assert pending_language_entry(name) is None and pending_language_message(name) == ""


def test_go_has_a_program_route_and_an_explicit_pcc1_boundary():
    # tests/go/test_go_cli_program.py runs the route; a compiler without the
    # Go frontend (native pcc1 today) reports this instead of parsing C.
    assert is_go_program("x.go") and is_go_program("X.GO") and not is_go_program("x.gox")
    message = go_unavailable_message("x.go")
    assert message.startswith("Error: Go source x.go has no command-line program entry in this compiler")
    # tests/rust/test_rust_cli_program.py runs the Rust route.
    assert is_rust_program("x.rs") and is_rust_program("X.RS") and not is_rust_program("x.rsx")
    assert frontend_unavailable_message("Rust", "x.rs").startswith("Error: Rust source x.rs has no")


@pytest.mark.parametrize("name", sorted(PROGRAMS))
def test_host_cli_fails_explicitly_before_the_c_frontend(name, tmp_path, capsys):
    language, text = PROGRAMS[name]
    source = tmp_path / name
    source.write_text(text)
    output = tmp_path / "out"
    assert cli_main([str(source), "-o", str(output)]) == 1
    err = capsys.readouterr().err
    assert ("Error: " + language + " source " + str(source) + " has no command-line program entry yet") in err
    # Not a C diagnostic from parsing the file as C.
    assert "before 'ID'" not in err
    assert not output.exists()


def test_python_m_pcc_shares_the_boundary(tmp_path):
    language, text = PROGRAMS["Hello.java"]
    source = tmp_path / "Hello.java"
    source.write_text(text)
    result = subprocess.run([sys.executable, "-m", "pcc", str(source), "-o", str(tmp_path / "out")],
                            cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 1, result.stderr
    assert "Error: Java source " + str(source) + " has no command-line program entry yet" in result.stderr
    assert not (tmp_path / "out").exists()


PCC1 = os.environ.get("PCC1")


@pytest.mark.skipif(not PCC1, reason="PCC1 lane unrun: set PCC1 to a native pcc1 built from this source")
def test_pcc1_shares_the_boundary(tmp_path):
    language, text = PROGRAMS["Hello.java"]
    source = tmp_path / "Hello.java"
    source.write_text(text)
    result = subprocess.run([PCC1, str(source), "-o", str(tmp_path / "out")],
                            capture_output=True, text=True, timeout=300)
    assert result.returncode == 1, result.stderr
    assert "Error: Java source " + str(source) + " has no command-line program entry yet" in result.stderr
