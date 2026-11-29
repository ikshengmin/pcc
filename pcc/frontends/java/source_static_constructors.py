"""Checked native empty and scalar-final constructor declarations.

The source declarations remain separate from ordinary native methods.
Only empty construction and exact straight-line private final int/int[] field
initialization have a managed allocation/payload owner. No general receiver
ABI, default constructor, delegated or callback construction is inferred.

Recheck the actual mutable AST at declaration binding and before lowering.
A remembered admission flag would not protect against later body mutation.
The richer nonlowering class model has its own constructor semantic owner.
"""


from .source_types import ArrayType


def native_constructor_plan(program, constructor, *, bind=False):
    """Exact declaration-order i32 payload offsets/reference slots and source-order stores.

    Each blank field is assigned once, from its bound int parameter or
    a fresh int array of the bound parameter length.
    Recompute and check the actual source identities before native lowering.
    """
    fields = tuple(field for field in program.fields if "static" not in field.modifiers)
    if not fields:
        return None
    def gap(token):
        token.error("native constructor requires exact private final int/int[] parameter assignments",
                    code="java.unsupported.constructor-execution")
    if (program.enclosing_name is not None or program.superclass is not None or program.interfaces
            or len(program.constructors) != 1 or constructor.modifiers not in ({"private"}, {"public"})
            or not constructor.parameters or len(constructor.parameters) != len(constructor.parameter_types)
            or len(constructor.parameters) != len(constructor.parameter_final)
            or any(type(value) is not bool for value in constructor.parameter_final)
            or any(dtype != "int" for dtype in constructor.parameter_types)
            or not any(field.dtype == "int" for field in fields)
            or any(field.modifiers != {"private", "final"} or field.dtype not in ("int", ArrayType("int"))
                   or field.initializer is not None or field.owner != program.name for field in fields)):
        gap(constructor.token)
    by_name = {}
    scalar_offset = reference_index = 0
    for field in fields:
        if field.dtype == "int":
            by_name[field.token.text] = (field, scalar_offset)
            scalar_offset += 4
        else:
            by_name[field.token.text] = (field, reference_index)
            reference_index += 1
    parameters = {parameter.text: (parameter, index) for index, parameter in enumerate(constructor.parameters)}
    if len(by_name) != len(fields) or len(parameters) != len(constructor.parameters):
        gap(constructor.token)
    stores = []
    assigned = set()
    array_phase = False
    for node in constructor.body.children:
        if (node.value != "=" or node.current_receiver is not None
                or node.token.text not in by_name or len(node.children) != 1
                or node.token.text in assigned):
            gap(node.token)
        field, offset = by_name[node.token.text]
        rhs = node.children[0]
        if field.dtype == "int":
            if node.kind != "field_assign" or array_phase:
                gap(node.token)
            parameter_node = rhs
        else:
            # The original source's unqualified field assignment must not
            # resolve to a formal parameter shadowing that field.
            if (node.kind not in {"assign", "field_assign"}
                    or node.kind == "assign" and node.token.text in parameters
                    or rhs.kind != "array_new" or rhs.value != ArrayType("int")
                    or len(rhs.children) != 1):
                gap(node.token)
            parameter_node = rhs.children[0]
            array_phase = True
        if (parameter_node.kind != "name" or parameter_node.value != parameter_node.token.text
                or parameter_node.value not in parameters or parameter_node.children):
            gap(node.token)
        parameter, index = parameters[parameter_node.value]
        if bind:
            node.symbol, parameter_node.symbol, parameter_node.dtype = field, parameter, "int"
            rhs.dtype = field.dtype
        elif (node.symbol is not field or parameter_node.symbol is not parameter
                or parameter_node.dtype != "int" or rhs.dtype != field.dtype):
            gap(node.token)
        assigned.add(field.token.text)
        stores.append((field, offset, index))
    if len(assigned) != len(fields):
        gap(constructor.token)
    return tuple(stores)


def check_constructor_array_arguments(plan, node):
    """Only exact int-literal lengths within the existing native array bound.

    Re-read the original literal and compare its actual typed constant before
    lowering, so a stale numeric proof cannot authorize a changed expression.
    """
    if plan is None:
        return
    from .source_native_arrays import MAX_INITIALIZER_COMPONENTS
    from .source_sema import integer_literal
    for field, _, parameter in plan:
        if field.dtype == "int":
            continue
        argument = node.children[parameter]
        if (argument.kind != "integer" or argument.value != argument.token.text
                or argument.children or argument.dtype != "int"
                or type(argument.constant) is not int):
            argument.token.error("constructor array length requires a bounded nonnegative int literal",
                                 code="java.unsupported.array-storage")
        dtype, value = integer_literal(argument)
        if dtype != "int" or value != argument.constant or not 0 <= value <= MAX_INITIALIZER_COMPONENTS:
            argument.token.error("constructor array length requires a bounded nonnegative int literal",
                                 code="java.unsupported.array-storage")


def check_static_constructor_declarations(program, *, bind=False):
    signatures = set()
    for constructor in program.constructors:
        signature = constructor.parameter_types
        if signature in signatures:
            constructor.token.error("duplicate constructor signature")
        signatures.add(signature)
        if (constructor.modifiers - {"private", "protected", "public"}
                or len(constructor.modifiers & {"private", "protected", "public"}) > 1):
            constructor.token.error("invalid constructor modifier")
    # Validate signatures across the retained declaration set before applying
    # the narrow native capability domain to any one overload.
    for constructor in program.constructors:
        invalid = (constructor.is_constructor is not True or constructor.implicit is not False
                   or constructor.token.text != program.simple_name
                   or constructor.owner != program.name or constructor.result != "void"
                   or constructor.body.kind != "block"
                   or constructor.locals or constructor.constructor_target is not None
                   or constructor.initialization_steps
                   or program.instance_initializers or program.initialization_steps
                   or any("static" not in method.modifiers for method in program.methods))
        if not invalid and any("static" not in field.modifiers for field in program.fields):
            native_constructor_plan(program, constructor, bind=bind)
            continue
        if (invalid or constructor.modifiers != {"private"}
                or constructor.parameters or constructor.parameter_types or constructor.parameter_final
                or constructor.body.children):
            constructor.token.error(
                "native static source admits only private no-argument empty constructor declarations; "
                "constructor execution requires the shared managed runtime",
                code="java.unsupported.constructor-execution")

    if not program.constructors and any("static" not in field.modifiers for field in program.fields):
        program.token.error("native instance fields require an explicit scalar constructor",
                            code="java.unsupported.constructor-execution")
