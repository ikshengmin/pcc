"""Checked native empty and scalar-final constructor declarations.

The source declarations remain separate from ordinary native methods.
Only empty construction and exact straight-line private final int field
initialization have a managed allocation/payload owner. No general receiver
ABI, default constructor, delegated or callback construction is inferred.

Recheck the actual mutable AST at declaration binding and before lowering.
A remembered admission flag would not protect against later body mutation.
The richer nonlowering class model has its own constructor semantic owner.
"""


def scalar_constructor_plan(program, constructor, *, bind=False):
    """Exact declaration-order i32 payload offsets and source-order stores.

    Each blank field is assigned once, solely from its bound int parameter.
    Recompute and check the actual source identities before native lowering.
    """
    fields = tuple(field for field in program.fields if "static" not in field.modifiers)
    if not fields:
        return None
    def gap(token):
        token.error("native scalar constructor requires private final int fields and exact this.field = int parameter assignments",
                    code="java.unsupported.constructor-execution")
    if (program.enclosing_name is not None or program.superclass is not None or program.interfaces
            or len(program.constructors) != 1 or constructor.modifiers not in ({"private"}, {"public"})
            or not constructor.parameters or len(constructor.parameters) != len(constructor.parameter_types)
            or len(constructor.parameters) != len(constructor.parameter_final)
            or any(type(value) is not bool for value in constructor.parameter_final)
            or any(dtype != "int" for dtype in constructor.parameter_types)
            or any(field.modifiers != {"private", "final"} or field.dtype != "int"
                   or field.initializer is not None or field.owner != program.name for field in fields)):
        gap(constructor.token)
    by_name = {field.token.text: (field, 4 * index) for index, field in enumerate(fields)}
    parameters = {parameter.text: (parameter, index) for index, parameter in enumerate(constructor.parameters)}
    if len(by_name) != len(fields) or len(parameters) != len(constructor.parameters):
        gap(constructor.token)
    stores = []
    assigned = set()
    for node in constructor.body.children:
        if (node.kind != "field_assign" or node.value != "=" or node.current_receiver is not None
                or node.token.text not in by_name or len(node.children) != 1):
            gap(node.token)
        field, offset = by_name[node.token.text]
        rhs = node.children[0]
        if (rhs.kind != "name" or rhs.value != rhs.token.text or rhs.value not in parameters or rhs.children
                or field.token.text in assigned):
            gap(node.token)
        parameter, index = parameters[rhs.value]
        if bind:
            node.symbol, rhs.symbol, rhs.dtype = field, parameter, "int"
        elif node.symbol is not field or rhs.symbol is not parameter or rhs.dtype != "int":
            gap(node.token)
        assigned.add(field.token.text)
        stores.append((field, offset, index))
    if len(assigned) != len(fields):
        gap(constructor.token)
    return tuple(stores)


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
            scalar_constructor_plan(program, constructor, bind=bind)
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
