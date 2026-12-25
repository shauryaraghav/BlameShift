"""Code-context analyzer for Developer Visibility and AI Diagnostics."""
from __future__ import annotations

import ast
import os
from typing import Any, Dict, List, Optional


def inspect_target_codebase(root_dir: str) -> Dict[str, Any]:
    """Scan Python modules in the target repository to map routers, services, models, and dependencies."""
    if not root_dir or not os.path.isdir(root_dir):
        return {"root_dir": root_dir, "modules": [], "dependencies": [], "routes": [], "summary": {}}

    modules: List[Dict[str, Any]] = []
    routes: List[Dict[str, Any]] = []
    dependencies: List[str] = []

    req_file = os.path.join(root_dir, "requirements.txt")
    if os.path.exists(req_file):
        try:
            with open(req_file, "r", encoding="utf-8", errors="replace") as fh:
                dependencies = [line.strip() for line in fh if line.strip() and not line.strip().startswith("#")]
        except OSError:
            pass

    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if d not in {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", ".next"}]
        for fname in sorted(filenames):
            if not fname.endswith(".py"):
                continue
            full_path = os.path.join(dirpath, fname)
            rel_path = os.path.relpath(full_path, root_dir).replace("\\", "/")
            info = _parse_python_module(full_path, rel_path)
            modules.append(info)
            routes.extend(info.get("routes", []))

    return {
        "root_dir": root_dir,
        "modules": modules,
        "routes": routes,
        "dependencies": dependencies,
        "summary": {
            "python_files": len(modules),
            "total_routes": len(routes),
            "routers": sum(1 for m in modules if "/routers/" in m["rel_path"]),
            "services": sum(1 for m in modules if "/services/" in m["rel_path"]),
            "models": sum(1 for m in modules if "/models/" in m["rel_path"]),
        },
    }


def _parse_python_module(full_path: str, rel_path: str) -> Dict[str, Any]:
    functions: List[str] = []
    classes: List[str] = []
    routes: List[Dict[str, Any]] = []
    lines_count = 0
    try:
        with open(full_path, "r", encoding="utf-8", errors="replace") as fh:
            src = fh.read()
        lines_count = len(src.splitlines())
        tree = ast.parse(src, filename=full_path)
        prefix = ""
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "router" and isinstance(node.value, ast.Call):
                        for kw in node.value.keywords:
                            if kw.arg == "prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                prefix = kw.value.value
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                classes.append(node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append(node.name)
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                        method = dec.func.attr.upper()
                        if method in {"GET", "POST", "PUT", "DELETE", "PATCH"} and dec.args:
                            arg0 = dec.args[0]
                            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                                routes.append({
                                    "method": method,
                                    "path": f"{prefix}{arg0.value}",
                                    "handler": node.name,
                                    "file": rel_path,
                                    "line": node.lineno,
                                })
    except Exception:
        pass

    return {
        "rel_path": rel_path,
        "full_path": full_path,
        "lines": lines_count,
        "classes": classes,
        "functions": functions,
        "routes": routes,
    }


def read_code_snippet(file_path: str, line_number: Optional[int] = None, radius: int = 8) -> Optional[Dict[str, Any]]:
    """Read source lines around a traceback frame for root-cause inspection."""
    if not file_path or not os.path.isfile(file_path):
        return None
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return None

    total = len(lines)
    center = max(1, min(total, int(line_number or 1)))
    start = max(1, center - radius)
    end = min(total, center + radius)
    excerpt = []
    for idx in range(start, end + 1):
        excerpt.append({
            "line": idx,
            "is_target": idx == line_number,
            "code": lines[idx - 1].rstrip("\r\n"),
        })
    return {
        "file_path": file_path,
        "focus_line": line_number,
        "start_line": start,
        "end_line": end,
        "excerpt": excerpt,
    }


def resolve_route_file(root_dir: str, route_path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not route_path or not root_dir:
        return None
    overview = inspect_target_codebase(root_dir)
    for r in overview["routes"]:
        if r["path"] == route_path or route_path.startswith(r["path"].split("{")[0]):
            return r
    return None
