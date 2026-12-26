#!/usr/bin/env python3
"""Report the calls that work out a value inside their own argument list.

The style rule "A call takes values, not calculations" asks that arithmetic, a cast, and a clamping
or rounding call be worked out before a call into a local named for what the value is. A local's
initializer is itself where that working out happens, so this check reads only the calls that act:
a call standing as its own statement, such as setBounds, addEvent or setProperty. An argument is
reported when it is arithmetic (string formatting with a literal in it is not), a cast, or a
transform such as juce::jlimit or std::ceil. One level of an idiomatic call that is itself the value
is allowed - setBounds(area.removeFromLeft(width)) - so long as that call's own arguments are names;
arithmetic, a cast or a transform inside it, or a call with arguments nested inside it, is reported.

    call-arguments.py [--touched <file>] <files...>     one line per call that computes an argument

--touched names a file of `path:line` entries; only the calls starting on one of them are reported."""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ARITHMETIC = {"+", "-", "*", "/", "%"}
TRANSFORM = re.compile(r"(^|::)(static_cast|reinterpret_cast|jmax|jmin|jlimit|roundToInt|round|floor|ceil|sqrt|pow|abs|clamp|min|max|trunc)$")
SKIPPED = re.compile(r"^(jassert|jassertfalse|DBG|JUCE_\w+|REQUIRE|REQUIRE_FALSE|CHECK|CHECK_FALSE|static_assert)$|(^|::)(make_unique|make_shared|move|forward)(<|$)")


def function_name(call):
    function = call.child_by_field_name("function")
    if function is None:
        return ""
    if function.type == "field_expression":
        field = function.child_by_field_name("field")
        if field is not None:
            return field.text.decode()
    if function.type == "template_function":
        name = function.child_by_field_name("name")
        if name is not None:
            return name.text.decode()
    return function.text.decode()


def has_string_literal(node):
    if node.type in ("string_literal", "raw_string_literal", "char_literal"):
        return True
    return any(has_string_literal(child) for child in node.named_children)


def unwrap(node):
    while node.type == "parenthesized_expression" and node.named_children:
        node = node.named_children[0]
    return node


def computes(argument):
    """Why this argument is a calculation, or None when it is a value."""
    node = unwrap(argument)
    if node.type == "binary_expression":
        operator = node.child_by_field_name("operator")
        if operator is not None and operator.type in ARITHMETIC and not has_string_literal(node):
            return "arithmetic"
        return None
    if node.type == "cast_expression":
        return "cast"
    if node.type == "call_expression":
        name     = function_name(node)
        function = node.child_by_field_name("function")
        if SKIPPED.search(name) or (function is not None and function.type == "field_expression"):
            return None
        if TRANSFORM.search(name):
            return name.split("::")[-1]
    return None


def nested_problem(argument):
    """Why a call passed as an argument nests too deep, or None when one level of it reads cleanly."""
    node = unwrap(argument)
    if node.type != "call_expression" or SKIPPED.search(function_name(node)):
        return None
    arguments = node.child_by_field_name("arguments")
    if arguments is None:
        return None
    for inner in arguments.named_children:
        why = computes(inner)
        if why is not None:
            return why + " inside " + function_name(node)
        inner = unwrap(inner)
        if inner.type == "call_expression":
            inner_arguments = inner.child_by_field_name("arguments")
            if inner_arguments is not None and inner_arguments.named_children and not SKIPPED.search(function_name(inner)):
                return "a call nested inside " + function_name(node)
    return None


def statement_calls(node):
    if node.type == "expression_statement" and node.named_children:
        expression = unwrap(node.named_children[0])
        if expression.type == "call_expression":
            yield expression
    for child in node.named_children:
        yield from statement_calls(child)


def report(path, source, parser, touched):
    from refactor.reading.cxx_text import parseable
    tree = parser.parse(parseable(source))
    lines = source.decode(errors="replace").split("\n")
    for call in statement_calls(tree.root_node):
        line = call.start_point[0] + 1
        if touched is not None and (path + ":" + str(line)) not in touched:
            continue
        if SKIPPED.search(function_name(call)):
            continue
        arguments = call.child_by_field_name("arguments")
        if arguments is None:
            continue
        reasons = []
        for argument in arguments.named_children:
            why = computes(argument) or nested_problem(argument)
            if why is not None:
                reasons.append(why)
        if reasons:
            text = lines[line - 1].strip()
            if len(text) > 110:
                text = text[:107] + "..."
            print(f"  {path}:{line}  {', '.join(dict.fromkeys(reasons))} in the arguments of {function_name(call)}: {text}")


def main(argv):
    touched = None
    if len(argv) > 1 and argv[0] == "--touched":
        with open(argv[1]) as handle:
            touched = {entry.strip() for entry in handle if entry.strip()}
        argv = argv[2:]
    try:
        import tree_sitter_cpp
        from tree_sitter import Language, Parser
    except ImportError:
        return 0
    parser = Parser(Language(tree_sitter_cpp.language()))
    for path in argv:
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as handle:
            report(path, handle.read(), parser, touched)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
