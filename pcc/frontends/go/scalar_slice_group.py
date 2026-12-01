"""Explicit foreign owner/length ABI for proved exclusive Go []uintptr groups.

Use native managed backing, never a stack pointer or borrowed Go slice header.
The ordinary package ABI is unchanged. This is a qualified component path,
not a full Go runtime, package build, or upstream testing-closure admission.
"""
from hashlib import sha256

from pcc.ir.compat import ir
from .branches import walk
from .diagnostics import UnsupportedGo
from .lowering import Lowerer, ir_type
from .packages import parse_package
from .scalar_slice_runtime import ScalarSliceRuntime, _BAD_LAYOUT
from .sema import Analyzer, validate_value_types
from .slice_proof import scalar_slice_owner_group
from .types import Results, SliceType, is_integer


_POINTER = ir.IntType(8).as_pointer()
_I32 = ir.IntType(32)
_I64 = ir.IntType(64)
_SLICE = SliceType("uintptr")
_DATA_CACHE_SHA256 = "bbd50f64070d9497f062de27710a17d1aead867054d7dd9143bf063cdcd4fbea"


def _gap(token, detail):
    raise UnsupportedGo(token, "go.unsupported.slice-storage", detail)


def _scalar(dtype):
    return dtype in ("void", "bool") or is_integer(dtype)


class _ScalarGroupLowerer(Lowerer):
    """Reuse the ordinary typed scalar/control lowering, with a separate ABI.

    A proved owner is one private (owning handle, logical length) pair. The
    sole result publishes that pair to disjoint foreign out slots, or forwards
    exactly one child call. No ordinary slice value can reach base lowering.
    """

    def __init__(self, program, target, name, entry, proofs, native, *, gc_backend):
        super().__init__(program, target, name)
        self.entry = entry
        self.proofs = proofs
        self.native = native
        self.runtime = ScalarSliceRuntime(self.module, gc_backend=gc_backend)
        self.append = self.runtime.append_owned_state_function("uintptr")
        self.drop = self.module.globals["pcc_rt_managed_drop"]

    def lower(self):
        for source in self.program.functions:
            params = [ir_type(dtype) for _, dtype in source.params]
            if source.token.text in self.proofs:
                params += [_POINTER.as_pointer(), _I64.as_pointer()]
                result = _I32
            else:
                result = ir_type(source.result)
            function = ir.Function(self.module, ir.FunctionType(result, params), source.abi_symbol)
            self.functions[source.abi_symbol] = function
            if source is not self.entry and source.token.text not in self.native:
                function.linkage = "internal"
        for source in self.program.functions:
            if source.declaration_only:
                if source.token.text not in self.native:
                    _gap(source.token, "unproved scalar helper native declaration")
                continue
            self.lower_body(source)
        return self.module

    def lower_body(self, source):
        self.function = self.functions[source.abi_symbol]
        self.builder = ir.IRBuilder(self.function.append_basic_block("entry"))
        self.labels = {id(statement): self.function.append_basic_block("source_label")
                       for statement in walk(source.body) if statement.kind == "label"}
        self.branch_targets = {}
        self.slots, self.temps, self.saved_values = {}, {}, {}
        self.loops, self.breaks, self.fallthrough = [], [], None
        from .variadics import entry_storage
        self.pack_slots = entry_storage(self, source, ir, ir_type)
        self.source_function = source
        self.proof = self.proofs.get(source.token.text)
        self.owner_symbol = self.owner_slot = self.length_slot = None
        self.visits = [0, 0, 0, 0]
        self.forwarded = []
        for index, expr in enumerate(source.temporaries):
            if expr.type == _SLICE:
                _gap(expr.token, "unproved scalar slice temporary")
            if id(expr) not in self.temps:
                self.temps[id(expr)] = self.builder.alloca(ir_type(expr.type), name="array_temp_" + str(index))
        for index, symbol in enumerate(source.locals):
            if symbol.type == _SLICE:
                if (self.proof is None or self.proof.owner != symbol.token.text or
                        self.owner_symbol is not None or symbol.parameter):
                    _gap(symbol.token, "unproved scalar slice local")
                self.owner_symbol = symbol
                self.owner_slot = self.builder.alloca(_POINTER, name="slice_owner")
                self.length_slot = self.builder.alloca(_I64, name="slice_length")
                self.builder.store(ir.Constant(_POINTER, None), self.owner_slot)
                self.builder.store(ir.Constant(_I64, 0), self.length_slot)
            else:
                self.slots[symbol] = self.builder.alloca(ir_type(symbol.type), name="local_" + str(index))
        if self.proof is not None and bool(self.proof.owner) != bool(self.owner_symbol):
            _gap(source.token, "proved scalar slice owner did not bind exactly once")
        for symbol, argument in zip(source.parameters, self.function.args):
            self.builder.store(argument, self.slots[symbol])
        self.result_storage = (self.builder.alloca(ir_type(source.result), name="multiple_results")
                               if isinstance(source.result, Results) else None)
        for symbol in source.result_symbols:
            self.builder.store(self.zero(symbol.type), self.slots[symbol])
        if self.proof is not None:
            self.check_output_slots()
        self.statements(source.body)
        if not self.builder.block.is_terminated:
            if source.result == "void":
                self.builder.ret_void()
            else:
                self.builder.unreachable()
        if self.proof is not None:
            actual = (*self.visits, tuple(self.forwarded))
            expected = (self.proof.appends, self.proof.length_reads, self.proof.owned_returns,
                        self.proof.nil_returns, self.proof.forwarded_returns)
            if actual != expected:
                _gap(source.token, "lowered scalar slice operations differ from checked source proof")

    def check_output_slots(self):
        b = self.builder
        owner, length = self.function.args[-2:]
        zero = ir.Constant(_I64, 0)
        a, c = b.ptrtoint(owner, _I64), b.ptrtoint(length, _I64)
        distance = b.select(b.icmp_unsigned("<", a, c), b.sub(c, a), b.sub(a, c))
        invalid = b.or_(b.or_(b.icmp_unsigned("==", a, zero), b.icmp_unsigned("==", c, zero)),
                        b.icmp_unsigned("<", distance, ir.Constant(_I64, 8)))
        failed = self.function.append_basic_block("scalar_group_invalid")
        ready = self.function.append_basic_block("scalar_group_ready")
        b.cbranch(invalid, failed, ready)
        b.position_at_end(failed)
        b.ret(ir.Constant(_I32, _BAD_LAYOUT))
        b.position_at_end(ready)

    def current_owner(self, expr):
        return (self.owner_symbol is not None and expr.kind == "name" and
                expr.type == _SLICE and expr.symbol is self.owner_symbol)

    def retire(self):
        if self.owner_slot is not None:
            self.builder.call(self.drop, [self.builder.load(self.owner_slot)])
            self.builder.store(ir.Constant(_POINTER, None), self.owner_slot)
            self.builder.store(ir.Constant(_I64, 0), self.length_slot)

    def statement(self, statement):
        if self.proof is None:
            return super().statement(statement)
        if statement.kind == "var" and any(s is not None and s.type == _SLICE for s in statement.symbols):
            if (statement.exprs or len(statement.symbols) != 1 or
                    statement.symbols[0] is not self.owner_symbol):
                _gap(statement.token, "unproved scalar slice declaration")
            return  # Entry already owns nil and length zero exactly once.
        if statement.kind == "=" and any(t.type == _SLICE for t in statement.targets):
            if (len(statement.targets) != 1 or not self.current_owner(statement.targets[0]) or
                    len(statement.exprs) != 1):
                _gap(statement.token, "unproved scalar slice assignment")
            expr = statement.exprs[0]
            if (expr.kind != "managed_scalar_append" or expr.type != _SLICE or
                    len(expr.args) != 2 or not self.current_owner(expr.args[0]) or
                    expr.args[1].type != "uintptr"):
                _gap(expr.token, "unproved scalar slice append")
            val = self.expression(expr.args[1])
            b = self.builder
            status = b.call(self.append, [self.owner_slot, self.length_slot, val])
            failed = self.function.append_basic_block("scalar_group_append_failed")
            ready = self.function.append_basic_block("scalar_group_appended")
            b.cbranch(b.icmp_unsigned("==", status, ir.Constant(_I32, 0)), ready, failed)
            b.position_at_end(failed)
            self.retire()
            b.ret(status)
            b.position_at_end(ready)
            self.visits[0] += 1
            return
        if statement.kind == "return":
            if len(statement.exprs) != 1:
                _gap(statement.token, "unproved scalar slice return")
            expr = statement.exprs[0]
            if expr.type != _SLICE:
                _gap(expr.token, "unproved scalar slice result type")
            b = self.builder
            owner_out, length_out = self.function.args[-2:]
            if self.current_owner(expr):
                self.visits[2] += 1
                b.store(b.load(self.owner_slot), owner_out)
                b.store(b.load(self.length_slot), length_out)
            elif expr.kind == "nil":
                self.visits[3] += 1
                self.retire()
                b.store(ir.Constant(_POINTER, None), owner_out)
                b.store(ir.Constant(_I64, 0), length_out)
            elif (expr.kind == "call" and expr.symbol is not None and
                  expr.symbol.token.text in self.proofs and expr.receiver is None and
                  expr.symbol.abi_symbol in self.functions):
                self.forwarded.append(expr.symbol.token.text)
                args = self.values(expr.args)
                self.retire()  # Forward after evaluating any scalar len reads.
                b.ret(b.call(self.functions[expr.symbol.abi_symbol], [*args, owner_out, length_out]))
                return
            else:
                _gap(expr.token, "unproved scalar slice return owner")
            b.ret(ir.Constant(_I32, 0))
            return
        return super().statement(statement)

    def expression(self, expr):
        if expr.kind == "managed_scalar_len":
            if (self.proof is None or len(expr.args) != 1 or not self.current_owner(expr.args[0])
                    or expr.type != "int"):
                _gap(expr.token, "unproved scalar slice length read")
            self.visits[1] += 1
            return self.builder.load(self.length_slot)
        if expr.type == _SLICE:
            _gap(expr.token, "scalar slice value outside its proved owner operation")
        return super().expression(expr)


def _compile(program, function_name, *, target_triple, gc_backend, package_path=None, native=None):
    native = {} if native is None else native
    proof = scalar_slice_owner_group(program)
    if (not proof or function_name not in proof or program.types or program.variables or
            program.imports or program.linknames or any(
                fn.receiver is not None or fn.type_parameters or fn.variadic or
                (fn.declaration_only != (fn.token.text in native)) for fn in program.functions)):
        _gap(program.token, "scalar slice group requires closed exclusive owners and scalar helpers")
    analyzer = Analyzer(program, require_main=False, source_only=True, package_path=package_path,
                        prove_scalar_slice_owners=True, native_functions=native)
    analyzer.analyze()
    analyzer.generics.materialize()
    validate_value_types(program, source_only=True)
    analyzer.generics.validate_abstract([program], source_only=True)
    if set(analyzer.bound_native_functions) != set(native):
        _gap(program.token, "scalar slice group has unbound native declarations")
    for fn in program.functions:
        if (fn.scalar_slice_owner_proof != proof.get(fn.token.text) or
                any(not _scalar(dtype) or dtype == "void" for _, dtype in fn.params) or
                (fn.token.text in proof and fn.result != _SLICE) or
                (fn.token.text not in proof and not (
                    _scalar(fn.result) or isinstance(fn.result, Results) and
                    all(_scalar(dtype) and dtype != "void" for dtype in fn.result.elements)))):
            _gap(fn.token, "scalar slice group has unproved typed helper or result")
    entry = analyzer.functions[function_name]
    lowered = _ScalarGroupLowerer(program, target_triple, function_name, entry, proof, native,
                                  gc_backend=gc_backend)
    return lowered.lower(), entry.abi_symbol


def compile_scalar_slice_owner_group_entry(units, *, function_name, target_triple, gc_backend):
    """Compile a complete closed source group to the foreign status/out ABI."""
    program = parse_package(units, require_main=False)
    return _compile(program, function_name, target_triple=target_triple, gc_backend=gc_backend)


def compile_locked_data_cache_entry(data_cache, declarations, assembly, *, target_triple, gc_backend):
    """Exact datacache_x86.go component, with original source-bound CPUID.

    Retain the full original datacache file's four definitions and the actual
    CPUID declaration AST parsed from the pinned original CPU declaration file.
    Other internal/cpu declarations and initialization are NOT admitted here.
    The returned CPUID object must be linked with the managed companion and
    matching ordinary runtime archive; no host tool or synthetic CPU values.
    """
    from pcc.backend.elf_x86_64 import emit_relocatable
    from .native_cpu import emit_locked_cpuid, source_cpuid_binding, CPUID_PACKAGE
    from .source_plan import GoSourcePlanError
    if (any(type(value) is not bytes for value in (data_cache, declarations, assembly))
            or sha256(data_cache).hexdigest() != _DATA_CACHE_SHA256):
        raise GoSourcePlanError("Go original data-cache source identity differs")
    binding = source_cpuid_binding(declarations, assembly, target=target_triple)
    obj = emit_relocatable(emit_locked_cpuid(declarations, assembly, target=target_triple))
    if sha256(obj).hexdigest() != binding.object_sha256:
        raise GoSourcePlanError("Go CPUID companion differs from checked source binding")
    original = parse_package((("src/internal/cpu/datacache_x86.go", data_cache.decode("utf-8")),),
                             require_main=False)
    cpu = parse_package((("src/internal/cpu/cpu_x86.go", declarations.decode("utf-8")),),
                        require_main=False)
    candidates = [fn for fn in cpu.functions if fn.token.text == "cpuid" and fn.declaration_only]
    if len(candidates) != 1:
        raise GoSourcePlanError("Go CPUID source declaration differs")
    original.functions.append(candidates[0])
    module, symbol = _compile(original, "DataCacheSizes", target_triple=target_triple,
                              gc_backend=gc_backend, package_path=CPUID_PACKAGE, native={"cpuid": binding})
    return module, symbol, obj
