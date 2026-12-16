"""
Parse Verilog code with tree-sitter.
"""
import re
from pathlib import Path
import tree_sitter_verilog
from tree_sitter import Language, Parser
from simpleeval import simple_eval

from tessera.parser.common import parse_text, find_nodes_by_type


def normalize_verilog_ints(expr):
    """
    Replace Verilog int literals in an expression with decimal ints.

    Examples:
      "32'd4"            -> "4"
      "8'hff + 1"        -> "255 + 1"
      "width_a-1"        -> "width_a-1"   (unchanged)
      "4'b10xz"          -> "4'b10xz"     (unchanged, contains x/z)
      "16'h0f_0f + var"  -> "3855 + var"
    """
    def to_dec(match):
        base = {"d": 10, "h": 16, "o": 8, "b": 2}[match.group(1).lower()]
        digits = match.group(2).lower().replace("_", "")
        if "x" in digits or "z" in digits:
            return match.group(0)
        return str(int(digits, base))

    # Match Verilog based literals like 32'd4, 'hff, 8'b1010, 6'o77 (case-insensitive),
    # capture base and digits, then replace each match with its decimal value via to_dec.
    return re.compile(r"(?i)\b(?:\d+)?'([dhob])([0-9a-f_xz]+)\b").sub(to_dec, expr)


def eval_expr(expr, variables):
    "Evaluate simple width/parameter expressions, including 32'd4 style literals."
    return simple_eval(normalize_verilog_ints(expr), names=variables)


def parse_module_name(module_decl_node):
    return parse_text(
        find_nodes_by_type(module_decl_node, "simple_identifier")[0]
    )


def parse_module_ports(module_decl_node):
    "Parses port declarations, and resolves variables defining widths"
    ports = []
    param_decl_nodes = find_nodes_by_type(module_decl_node, "parameter_declaration")
    variables = {}

    for param_decl_node in param_decl_nodes:
        var = parse_text(find_nodes_by_type(param_decl_node, "simple_identifier")[0])
        expr = parse_text(find_nodes_by_type(param_decl_node, "constant_expression")[0])
        variables[var] = eval_expr(expr, variables)

    # A non-ANSI declaration names its ports in a list, and an ANSI one
    # without a direction takes the one before it: input [7:0] a, b
    direction, width = None, 1
    for port_node in find_nodes_by_type(module_decl_node, "port_declaration") + \
            find_nodes_by_type(module_decl_node, "ansi_port_declaration"):
        header = (find_nodes_by_type(port_node, "port_direction")
                  + find_nodes_by_type(port_node, "input_declaration")
                  + find_nodes_by_type(port_node, "output_declaration"))
        if header:
            direction = parse_text(header[0]).split()[0]
            ranges = find_nodes_by_type(port_node, "constant_range")
            bounds = [eval_expr(parse_text(e), variables)
                      for e in ranges[0].named_children] if ranges else [0]
            width = max(bounds) - min(bounds) + 1
        elif port_node.type == "port_declaration":
            continue
        if direction not in ("input", "output"):
            continue

        names = (find_nodes_by_type(port_node, "port_identifier")
                 or find_nodes_by_type(port_node, "list_of_variable_identifiers")[0].named_children)
        ports += [{"name": parse_text(n), "direction": direction, "width": width} for n in names]

    return ports


def parse_verilog(verilog, top=None):
    """
    Parse module names, texts and instances from a Verilog file, or a list of
    files read as one, and the ports of top (the last module by default).
    Library modules, such as Catapult shifters, size ports with Verilog this
    parser does not evaluate.
    """
    files = verilog if isinstance(verilog, list) else [verilog]
    parser = Parser(Language(tree_sitter_verilog.language()))
    root_node = parser.parse(b"\n".join(Path(f).read_bytes() for f in files)).root_node

    module_decl_nodes = find_nodes_by_type(root_node, "module_declaration")
    top = top or parse_module_name(module_decl_nodes[-1])
    parsed_modules = []

    for module_decl_node in module_decl_nodes:
        module_name = parse_module_name(module_decl_node)

        # parse what modules are instantiated and their names
        instances = [
            {"module": parse_text(find_nodes_by_type(n, "simple_identifier")[0]),
             "inst": parse_text(find_nodes_by_type(n, "instance_identifier")[0])}
            for n in find_nodes_by_type(module_decl_node, "module_instantiation")
        ]

        module = {"name": module_name, "instances": instances, "text": parse_text(module_decl_node)}
        if module_name == top:
            module["ports"] = parse_module_ports(module_decl_node)
        parsed_modules.append(module)

    return parsed_modules


if __name__ == "__main__":
    from pprint import pprint
    cmul_verilog = ("build_v3/l0_int_cmul/bitwidth_254__tech_type_gf12_highperf__period_0.9__ii_1"
                    "__curve_bn254__field_base__cmul_const_cmul_q__mred_mred_mont/package/l0_int_cmul.v")
    pprint(parse_verilog(cmul_verilog))
