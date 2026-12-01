#!/usr/bin/env python3
from __future__ import annotations

import ast
from pathlib import Path


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _unguarded_writes(tree: ast.AST) -> list[int]:
    aliases = {
        alias.asname: alias.name
        for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        for alias in node.names if alias.asname
    }

    def name(node: ast.AST) -> str | None:
        raw = _name(node)
        return aliases.get(raw, raw)

    def visit(node: ast.AST, calls: list[ast.Call]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            calls = []
            scopes.append(calls)
        if isinstance(node, ast.Call):
            calls.append(node)
        for child in ast.iter_child_nodes(node):
            visit(child, calls)

    scopes: list[list[ast.Call]] = [[]]
    visit(tree, scopes[0])
    unguarded = []
    for calls in scopes:
        if any(name(call.func) in {"check_registered", "check_write", "write_guard"} for call in calls):
            continue
        for call in calls:
            callee = name(call.func)
            if callee in {"Account", "UserAccount"} or (
                callee in {"insert", "sqlite_insert"} and call.args
                and name(call.args[0]) == "Account"
            ):
                unguarded.append(call.lineno)
    return unguarded


def case_account_writers_use_purge_guard() -> None:
    service = Path(__file__).resolve().parents[1]
    unguarded = []
    for path in sorted(service.rglob("*.py")):
        relative = path.relative_to(service)
        if relative.parts[0] == "tests" or relative == Path("db/import_legacy.py"):
            continue
        tree = ast.parse(path.read_bytes(), filename=str(relative))
        unguarded.extend(f"{relative}:{line}" for line in _unguarded_writes(tree))
    assert not unguarded, f"Account writers missing the purge guard: {', '.join(unguarded)}"


def case_guard_does_not_exempt_other_functions() -> None:
    tree = ast.parse("""\
from db.account_purge import write_guard as guarded_write
from db.models import Account as Creator

async def guarded(account_id):
    async with guarded_write(account_id):
        return Creator(id=account_id)
    def nested():
        return Creator(id=account_id)

def bypass(account_id):
    return Creator(id=account_id)
""")
    assert _unguarded_writes(tree) == [8, 11]


if __name__ == "__main__":
    case_guard_does_not_exempt_other_functions()
    case_account_writers_use_purge_guard()
    print("account write guard passed")
