"""Cisco-style multi-context CLI engine for mersh."""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

CmdFunc = Callable[[Any, str, List[str], Callable[[str], None]], None]

WILDCARD = "%W"


@dataclass
class Node:
    name: str
    help: str = ""
    func: Optional[str] = None
    optional: bool = False
    subs: List["Node"] = field(default_factory=list)
    api_scope: Optional[str] = None
    api_operation: Optional[str] = None
    special: Optional[str] = None

    @staticmethod
    def from_dict(d: dict) -> "Node":
        subs = [Node.from_dict(x) for x in d.get("subcommands", [])]
        return Node(
            name=d.get("command", ""),
            help=d.get("help", ""),
            func=d.get("function"),
            optional=bool(d.get("optional", False)),
            subs=subs,
            api_scope=d.get("api_scope"),
            api_operation=d.get("api_operation"),
            special=d.get("special"),
        )

    def to_dict(self) -> dict:
        out: dict = {"command": self.name}
        if self.help:
            out["help"] = self.help
        if self.func:
            out["function"] = self.func
        if self.optional:
            out["optional"] = True
        if self.api_scope:
            out["api_scope"] = self.api_scope
        if self.api_operation:
            out["api_operation"] = self.api_operation
        if self.special:
            out["special"] = self.special
        if self.subs:
            out["subcommands"] = [s.to_dict() for s in self.subs]
        return out


def load_cli_spec(path: str | Path) -> List[Node]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return _nodes_from_data(data)


def load_cli_spec_from_package(package: str, resource: str) -> List[Node]:
    ref = resources.files(package).joinpath(resource)
    data = json.loads(ref.read_text(encoding="utf-8"))
    return _nodes_from_data(data)


def load_contexts_from_package(package: str, resource: str) -> Dict[str, List[Node]]:
    """Load a multi-context command file: {context_name: [commands...]}."""
    ref = resources.files(package).joinpath(resource)
    data = json.loads(ref.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {"root": [Node.from_dict(x) for x in data]}
    return {name: [Node.from_dict(x) for x in cmds] for name, cmds in data.items()}


def load_contexts(path: str | Path) -> Dict[str, List[Node]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {"root": [Node.from_dict(x) for x in data]}
    return {name: [Node.from_dict(x) for x in cmds] for name, cmds in data.items()}


def _nodes_from_data(data) -> List[Node]:
    if isinstance(data, dict) and "root" in data:
        return [Node.from_dict(x) for x in data["root"]]
    return [Node.from_dict(x) for x in data]


def merge_specs(base: List[Node], overlay: List[Node]) -> List[Node]:
    """Merge overlay into base by command name at each level; overlay wins on conflicts."""
    by_name = {n.name: n for n in base}
    for other in overlay:
        if other.name in by_name and other.subs and by_name[other.name].subs:
            by_name[other.name] = Node(
                name=other.name,
                help=other.help or by_name[other.name].help,
                func=other.func if other.func is not None else by_name[other.name].func,
                optional=other.optional,
                subs=merge_specs(by_name[other.name].subs, other.subs),
                api_scope=other.api_scope or by_name[other.name].api_scope,
                api_operation=other.api_operation or by_name[other.name].api_operation,
                special=other.special or by_name[other.name].special,
            )
        else:
            by_name[other.name] = other
    names = [n.name for n in base]
    for n in overlay:
        if n.name not in names:
            names.append(n.name)
    return [by_name[name] for name in names if name in by_name]


def merge_contexts(
    base: Dict[str, List[Node]], overlay: Dict[str, List[Node]]
) -> Dict[str, List[Node]]:
    out = {k: list(v) for k, v in base.items()}
    for ctx_name, nodes in overlay.items():
        if ctx_name in out:
            out[ctx_name] = merge_specs(out[ctx_name], nodes)
        else:
            out[ctx_name] = nodes
    return out


def _match_token(token: str, choices: List[Node]) -> Tuple[Optional[Node], str]:
    named = [n for n in choices if n.name != WILDCARD]
    exact = [n for n in named if n.name.lower() == token.lower()]
    if len(exact) == 1:
        return exact[0], ""
    if len(exact) > 1:
        names = ", ".join(n.name for n in exact[:5])
        return None, f"% Ambiguous input '{token}' (could be: {names}...)"

    cands = [n for n in named if n.name.lower().startswith(token.lower())]
    if not cands:
        return None, f"% Invalid input '{token}'"
    if len(cands) > 1:
        names = ", ".join(n.name for n in cands[:5])
        return None, f"% Ambiguous input '{token}' (could be: {names}...)"
    return cands[0], ""


def _find_wildcard(choices: List[Node]) -> Optional[Node]:
    for n in choices:
        if n.name == WILDCARD:
            return n
    return None


def _walk_context(nodes: list, tokens: list[str]):
    curr = nodes
    for t in tokens:
        named = [n for n in curr if n.name != WILDCARD]
        exact = [n for n in named if n.name.lower() == t.lower()]
        if len(exact) == 1:
            curr = exact[0].subs or []
            continue
        cands = [n for n in named if n.name.lower().startswith(t.lower())]
        wc = _find_wildcard(curr)
        if cands:
            if len(cands) == 1:
                curr = cands[0].subs or []
            else:
                return "ambiguous", cands, curr
        elif wc:
            curr = wc.subs or []
        else:
            return "nomatch", [], curr
    return "ok", [], curr


def _print_nodes(log, nodes: list[Node]):
    for n in nodes:
        if n.special == "hidden":
            continue
        name = n.name if n.name != WILDCARD else "<word>"
        log(f"  {name:<40} {n.help}")


def _candidates_at_level(curr: list[Node], prefix: str | None):
    visible = [n for n in curr if n.special != "hidden"]
    if prefix is None or prefix == "":
        return visible[:]
    return [n for n in visible if n.name != WILDCARD and n.name.lower().startswith(prefix.lower())]


def _unique_leaf_via_optionals(nodes: List[Node]) -> Optional[Node]:
    found: List[Node] = []

    def dfs(ns: List[Node]) -> None:
        for n in ns or []:
            if not getattr(n, "optional", False):
                continue
            if n.func and not (n.subs or []):
                found.append(n)
                continue
            opt_children = [c for c in (n.subs or []) if getattr(c, "optional", False)]
            if opt_children:
                dfs(opt_children)

    dfs(nodes)
    return found[0] if len(found) == 1 else None


def resolve_command_with_tokens(
    root: List[Node], words: List[str]
) -> Tuple[Optional[str], List[str], List[str], List[str], Optional[Node], str]:
    """
    Returns (func_name, tokens, captures, leftover, leaf_node, err)
    """
    tokens: List[str] = []
    captures: List[str] = []
    nodes = root
    i = 0
    last_err = ""
    last_node: Optional[Node] = None

    while True:
        if i >= len(words):
            leafs = [n for n in nodes if n.func and not (n.subs or [])]
            if len(leafs) == 1:
                return leafs[0].func, tokens, captures, [], leafs[0], ""

            # Operation node may carry func while also having optional path-param children
            if last_node and last_node.func:
                opt_only = all(getattr(c, "optional", False) for c in (nodes or []))
                if opt_only or not nodes:
                    return last_node.func, tokens, captures, [], last_node, ""

            opt_leaf = _unique_leaf_via_optionals(nodes)
            if opt_leaf is not None:
                return opt_leaf.func, tokens, captures, [], opt_leaf, ""

            return None, tokens, captures, [], None, last_err or "% Incomplete command"

        tok = words[i]

        node, err = _match_token(tok, nodes)
        if node:
            if node.name.lower() == "exit" and node.func:
                tokens.append(node.name)
                return node.func, tokens, captures, words[i + 1 :], node, ""

            tokens.append(node.name)
            last_node = node

            if node.func and not node.subs:
                return node.func, tokens, captures, words[i + 1 :], node, ""

            nodes = node.subs or []
            i += 1

            # Operation with only optional children + leftover kwargs
            if node.func and i < len(words) and "=" in words[i]:
                if all(getattr(c, "optional", False) for c in (nodes or [])) or not nodes:
                    return node.func, tokens, captures, words[i:], node, ""
            continue

        wc = _find_wildcard(nodes)
        if wc:
            if "=" in tok and getattr(wc, "optional", False):
                if last_node and last_node.func:
                    return last_node.func, tokens, captures, words[i:], last_node, ""
                if wc.func and not wc.subs:
                    return wc.func, tokens, captures, words[i:], wc, ""
                opt_leaf = _unique_leaf_via_optionals(nodes)
                if opt_leaf is not None:
                    return opt_leaf.func, tokens, captures, words[i:], opt_leaf, ""

            tokens.append(tok)
            captures.append(tok)
            last_node = wc
            nodes = wc.subs or []
            i += 1

            if wc.func and not wc.subs:
                return wc.func, tokens, captures, words[i:], wc, ""
            continue

        if last_node and last_node.func:
            return last_node.func, tokens, captures, words[i:], last_node, ""

        leafs = [n for n in nodes if n.func and not (n.subs or [])]
        if len(leafs) == 1:
            return leafs[0].func, tokens, captures, words[i:], leafs[0], ""
        opt_leaf = _unique_leaf_via_optionals(nodes)
        if opt_leaf is not None:
            return opt_leaf.func, tokens, captures, words[i:], opt_leaf, ""

        last_err = err or "% Invalid input"
        return None, tokens, captures, [], None, last_err


def resolve_command(root: List[Node], words: List[str]) -> Tuple[Optional[str], List[str], str]:
    func, _tokens, captures, _leftover, _node, err = resolve_command_with_tokens(root, words)
    return func, captures, err


class CLI:
    """Multi-context CLI shell."""

    def __init__(
        self,
        client,
        contexts: Dict[str, List[Node]],
        funcs: Dict[str, CmdFunc],
        log,
        initial_context: str = "root",
    ):
        self.client = client
        self.contexts = contexts
        self.funcs = funcs
        self.log = log
        self.context_name = initial_context
        self.context_stack: List[str] = [initial_context]
        self.last_leftover: List[str] = []
        self.last_node: Optional[Node] = None
        self.last_captures: List[str] = []
        self.prompt_callback: Optional[Callable[[], str]] = None

    @property
    def spec(self) -> List[Node]:
        return self.contexts.get(self.context_name, [])

    def push_context(self, name: str) -> None:
        if name not in self.contexts:
            raise ValueError(f"Unknown context '{name}'")
        self.context_stack.append(name)
        self.context_name = name

    def pop_context(self) -> str:
        if len(self.context_stack) <= 1:
            return self.context_name
        self.context_stack.pop()
        self.context_name = self.context_stack[-1]
        return self.context_name

    def reset_context(self) -> None:
        root = self.context_stack[0] if self.context_stack else "root"
        self.context_stack = [root]
        self.context_name = root

    def prompt_str(self) -> str:
        if self.prompt_callback:
            return self.prompt_callback()
        return "mersh# "

    def exec_line(self, line: str):
        line = line.strip()
        if not line:
            return
        if "?" in line:
            self.exec_help_query(line)
            return
        if line in ("help",):
            self.show_help(self.spec, "")
            return

        try:
            words = shlex.split(line)
        except ValueError as e:
            self.log(f"% Parse error: {e}")
            return

        fname, argv, caps, leftover, node, err = resolve_command_with_tokens(self.spec, words)
        self.last_leftover = leftover
        self.last_node = node
        self.last_captures = caps

        if not fname:
            self.log(err)
            return
        fn = self.funcs.get(fname)
        if not fn:
            self.log(f"% Command not implemented: {fname}")
            return
        try:
            self.client.last_leftover = leftover
            self.client.last_node = node
            self.client.last_captures = caps
            self.client.cli = self
            fn(self.client, line, argv, self.log)
        except SystemExit:
            raise
        except Exception as e:
            self.log(f"% Error: {e}")

    def show_help(self, nodes: List[Node], prefix: str):
        for n in nodes:
            if n.special == "hidden":
                continue
            name = n.name if n.name != WILDCARD else "<word>"
            self.log(f"{prefix}{name:<40} {n.help}")

    def exec_help_query(self, line: str):
        s = line.rstrip()
        if not s:
            _print_nodes(self.log, self.spec)
            return

        if s.endswith("?") and len(s) >= 2 and s[-2].isspace():
            base = s[:-1].rstrip()
            words = shlex.split(base) if base else []
            status, matches, curr = _walk_context(self.spec, words)
            if status == "nomatch":
                self.log("% Invalid input")
                return
            if status == "ambiguous":
                _print_nodes(self.log, matches)
                return
            _print_nodes(self.log, curr)
            return

        if s.endswith("?"):
            base = s[:-1]
        else:
            base = s.split("?", 1)[0]
        words = shlex.split(base) if base.strip() else []
        if not words:
            _print_nodes(self.log, self.spec)
            return

        partial = words[-1]
        parents = words[:-1]
        status, matches, curr = _walk_context(self.spec, parents)
        if status == "nomatch":
            self.log("% Invalid input")
            return
        if status == "ambiguous":
            _print_nodes(self.log, matches)
            return

        cands = _candidates_at_level(curr, partial)
        if cands:
            _print_nodes(self.log, cands)
            return
        wc = _find_wildcard(curr)
        if wc:
            _print_nodes(self.log, [wc])
        else:
            self.log("% No matches")

    def candidates_for(self, tokens: list[str]) -> list[str]:
        partial = tokens[-1] if tokens else ""
        full_tokens = tokens[:-1] if tokens else []

        status, matches, curr = _walk_context(self.spec, full_tokens)
        if status == "nomatch":
            return []

        level = matches if status == "ambiguous" else curr
        return [
            n.name
            for n in level
            if n.name and n.name != WILDCARD and n.special != "hidden"
            and n.name.lower().startswith(partial.lower())
        ]
