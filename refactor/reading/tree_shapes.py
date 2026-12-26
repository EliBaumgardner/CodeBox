"""Clones as the parser sees them: whole subtrees that repeat, however their names are spelt, and
wherever they sit inside one another, including near matches within an edit distance threshold."""

import hashlib
from collections import Counter

from ..workspace import Refusal, is_cxx, read
from .cxx_text import parseable

BLIND_LEAVES = {"identifier", "field_identifier", "type_identifier", "namespace_identifier",
                "statement_identifier", "number_literal", "string_literal", "char_literal",
                "primitive_type", "true", "false", "null", "raw_string_literal"}

CLONE_NODES = {"compound_statement", "function_definition", "if_statement", "for_statement",
               "while_statement", "do_statement", "switch_statement", "case_statement",
               "declaration", "expression_statement", "return_statement", "field_declaration",
               "for_range_loop", "try_statement", "lambda_expression"}

MIN_NODES = 6


def parser():
    """The C++ parser, or the refusal that names how to install it."""
    try:
        import tree_sitter_cpp
        from tree_sitter import Language, Parser
    except ImportError:
        raise Refusal("tree-sitter is missing - run 'pip install tree_sitter tree_sitter_cpp'")
    return Parser(Language(tree_sitter_cpp.language()))


def digest(node, blind):
    """A hash standing for the node's shape.

    Spelling every name and literal as the kind of thing it is makes two stretches that differ
    only in what they are called hash alike, which is the question `shape` asks of a token run and
    this asks of a whole subtree."""
    parts = []
    stack = [(node, False)]
    while stack:
        current, closing = stack.pop()
        if closing:
            parts.append(")")
            continue
        if current.child_count == 0:
            if blind and current.type in BLIND_LEAVES:
                parts.append(current.type)
            else:
                parts.append(current.text.decode("utf8", "replace"))
            continue
        parts.append("(" + current.type)
        stack.append((current, True))
        for child in reversed(current.named_children):
            stack.append((child, False))
    return hashlib.blake2b("\x1f".join(parts).encode(), digest_size=16).hexdigest()


def node_size(node):
    count = 1
    for child in node.named_children:
        count += node_size(child)
    return count


def node_vector(node):
    """A characteristic vector (count of each AST node type) for the subtree under node."""
    vec = Counter()
    stack = [node]
    while stack:
        current = stack.pop()
        vec[current.type] += 1
        stack.extend(current.named_children)
    return vec


def subtree_distance(c1, c2):
    """The Deckard-style characteristic vector edit distance between two subtrees."""
    if c1["digest"] == c2["digest"]:
        return 0
    v1, v2 = c1["vector"], c2["vector"]
    diff = sum(abs(v1[k] - v2[k]) for k in set(v1) | set(v2))
    d = (diff + abs(c1["size"] - c2["size"])) // 2
    return max(1, d)


def are_nested(c1, c2):
    """Whether one candidate subtree sits inside the other within the same file."""
    if c1["rel"] != c2["rel"]:
        return False
    return (c1["start_byte"] <= c2["start_byte"] and c2["end_byte"] <= c1["end_byte"]) or \
           (c2["start_byte"] <= c1["start_byte"] and c1["end_byte"] <= c2["end_byte"])


def candidate_subtrees(files, blind=True):
    """Every subtree across files big enough to be worth considering as a clone candidate."""
    reader = parser()
    found = []
    for rel in files:
        if not is_cxx(rel):
            continue
        source = read(rel).encode("utf8")
        tree = reader.parse(parseable(source))
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            stack.extend(node.named_children)
            if node.type not in CLONE_NODES:
                continue
            sz = node_size(node)
            if sz < MIN_NODES:
                continue
            vec = node_vector(node)
            dig = digest(node, blind)
            span = node.end_point[0] - node.start_point[0] + 1
            found.append({
                "rel": rel,
                "node": node,
                "type": node.type,
                "size": sz,
                "span": span,
                "start_byte": node.start_byte,
                "end_byte": node.end_byte,
                "start_line": node.start_point[0] + 1,
                "end_line": node.end_point[0] + 1,
                "vector": vec,
                "digest": dig,
            })
    return found


def candidates(files, blind):
    """{shape: [(file, node)]} for exact shape matches."""
    found = {}
    for cand in candidate_subtrees(files, blind):
        found.setdefault(cand["digest"], []).append((cand["rel"], cand["node"]))
    return found


def clone_groups(files, blind=True, max_distance=0):
    """Every group of two or more subtrees that share a shape or are near matches within max_distance
    edits, largest first, with a group dropped when every copy of it already sits inside a larger group
    that was kept."""
    all_candidates = candidate_subtrees(files, blind)
    by_type = {}
    for cand in all_candidates:
        by_type.setdefault(cand["type"], []).append(cand)

    all_candidates.sort(key=lambda c: (-c["span"], -c["size"]))
    used = set()
    groups = []

    for rep in all_candidates:
        rep_id = (rep["rel"], rep["start_byte"], rep["end_byte"])
        if rep_id in used:
            continue

        members = [(rep, 0)]
        for cand in by_type[rep["type"]]:
            cand_id = (cand["rel"], cand["start_byte"], cand["end_byte"])
            if cand_id == rep_id or cand_id in used:
                continue
            if abs(cand["size"] - rep["size"]) > max_distance:
                continue
            if any(are_nested(cand, m[0]) for m in members):
                continue
            d = subtree_distance(rep, cand)
            if d <= max_distance:
                members.append((cand, d))

        if len(members) >= 2:
            for m, _ in members:
                used.add((m["rel"], m["start_byte"], m["end_byte"]))
            groups.append((rep["span"], sum(m[0]["size"] for m in members), members))

    groups.sort(key=lambda row: (-row[0], -row[1]))

    kept = []
    covered = []
    for span, _, members in groups:
        inside = 0
        for cand, _ in members:
            for o_rel, o_low, o_high in covered:
                if o_rel == cand["rel"] and o_low <= cand["start_byte"] and cand["end_byte"] <= o_high:
                    inside += 1
                    break
        if inside == len(members):
            continue
        copies = []
        for cand, dist in members:
            copies.append((cand["rel"], cand["start_line"], cand["end_line"], dist))
            covered.append((cand["rel"], cand["start_byte"], cand["end_byte"]))
        kept.append(sorted(copies, key=lambda copy: (copy[1] - copy[2], copy[0], copy[1])))
    return kept
