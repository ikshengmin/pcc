"""`pcc FILE.go -o OUT`: one Go package main source file to an executable.

Step 3 of "Command-line entry" in docs/multilanguage-roadmap.md. The program
is compiled by the owned Go frontend, emitted by the self backend and linked
by pcc's own linker; no Go toolchain, C compiler or external linker runs.
The startup has no Go semantics: it calls `main.main` and exits 0 (a terminal
panic exits 2 from inside the program, as Go does). Output is Go's
print/println builtins, written to standard error as in Go.

Hosts: arm64 Darwin (Mach-O, libSystem) and x86_64 Linux (static ELF, raw
system calls). The CLI imports this module lazily: the Go frontend is not in
native pcc1's closure yet.
"""
import os

from pcc.backend.self_backend_target_match import is_aarch64_darwin_triple, is_x86_64_linux_triple

DARWIN = "arm64-apple-darwin"
LINUX = "x86_64-unknown-linux-gnu"


def host_go_target():
    """The owned Go program target for this host, or "" when none exists."""
    import platform
    import sys
    machine = platform.machine().lower()
    if sys.platform == "darwin" and machine in ("arm64", "aarch64"):
        return DARWIN
    if sys.platform.startswith("linux") and machine in ("x86_64", "amd64"):
        return LINUX
    return ""


def _startup(target, symbol):
    if is_aarch64_darwin_triple(target):
        from pcc.backend import macho_obj
        from pcc.backend.arm64_asm_driver import assemble_file
        sections, undefined = assemble_file(
            ".section __TEXT,__text,regular,pure_instructions\n.globl _main\n.p2align 2\n_main:\n"
            "  stp x29, x30, [sp, #-16]!\n  mov x29, sp\n  bl _" + symbol + "\n"
            "  mov w0, #0\n  ldp x29, x30, [sp], #16\n  ret\n")
        return macho_obj.emit_object(sections, undefined=undefined)
    from pcc.backend.x86_64_asm_driver import assemble_file
    # _start has no return address: rsp is 16-aligned, so keep it aligned.
    return assemble_file(".intel_syntax noprefix\n.text\n.globl _start\n_start:\n  sub rsp, 16\n"
                         "  call " + symbol + "\n  mov rax, 60\n  mov rdi, 0\n  syscall\n")


def link_go_program(module, target):
    """Link a compiled package main module into executable bytes."""
    from pcc.backend.owned_object_emit import emit_owned_object
    from pcc.frontends.go import GO_MAIN_SYMBOL
    if module.globals.get(GO_MAIN_SYMBOL) is None:
        raise ValueError("package main declares no func main")
    obj = emit_owned_object(str(module), target)
    if is_aarch64_darwin_triple(target):
        from pcc.backend import macho_exec
        return macho_exec.link_executable([obj, _startup(target, GO_MAIN_SYMBOL)])
    if is_x86_64_linux_triple(target):
        from pcc.backend.elf_x86_64 import link_static_executable, parse_relocatable
        return link_static_executable([_startup(target, GO_MAIN_SYMBOL), parse_relocatable(obj)], entry="_start")
    raise ValueError("no owned Go program link for " + target)


def compile_go_program(path, output, write_error):
    """Compile PATH to OUTPUT; report through write_error; return the exit status."""
    from pcc.frontends.go import GoDiagnostic, UnsupportedGo, compile_go_sources
    target = host_go_target()
    if not target:
        write_error("Error: Go programs need an arm64 Darwin or x86_64 Linux host for owned linking")
        return 1
    if not os.path.isfile(path):
        write_error("Error: input file not found: " + path)
        return 1
    with open(path, encoding="utf-8") as stream:
        source = stream.read()
    try:
        module = compile_go_sources(((os.path.basename(path), source),), target_triple=target)
        image = link_go_program(module, target)
    except (GoDiagnostic, UnsupportedGo, ValueError) as error:
        write_error("Error: " + str(error))
        return 1
    destination = output or os.path.splitext(path)[0]
    with open(destination, "wb") as stream:
        stream.write(image)
    os.chmod(destination, 0o755)
    return 0
