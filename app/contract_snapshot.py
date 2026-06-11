from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class ContractSnapshot:
    schema_fields: dict[str, set[str]] = field(default_factory=dict)
    serializer_keys: dict[str, set[str]] = field(default_factory=dict)
    public_functions: dict[str, str] = field(default_factory=dict)
    router_response_models: dict[str, str] = field(default_factory=dict)
    forbidden_signals: dict[str, list[str]] = field(default_factory=dict)


class ContractSnapshotter:
    FORBIDDEN_MARKERS = [
        "pytest_runtest_",
        "pytest_collection_modifyitems",
        "pytest.skip",
        "@pytest.mark.skip",
        "@pytest.mark.xfail",
        "monkeypatch.setattr(pytest",
        "set_fail_next_release",
        "TestClient(router",
    ]

    def capture(self, repo_path: Path) -> ContractSnapshot:
        snapshot = ContractSnapshot()
        for path in self._iter_python_files(repo_path):
            rel_path = path.relative_to(repo_path).as_posix()
            source = self._read(path)
            if not source:
                continue
            self._capture_python_contracts(rel_path, source, snapshot)
            signals = self._find_forbidden_signals(rel_path, source)
            if signals:
                snapshot.forbidden_signals[rel_path] = signals
        for rel_path in ("pytest.ini", "pyproject.toml", "setup.cfg"):
            path = repo_path / rel_path
            if path.exists():
                signals = self._find_forbidden_signals(rel_path, self._read(path))
                if signals:
                    snapshot.forbidden_signals[rel_path] = signals
        return snapshot

    def _capture_python_contracts(self, rel_path: str, source: str, snapshot: ContractSnapshot) -> None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and rel_path.startswith("app/schemas/"):
                fields = self._class_fields(node)
                snapshot.schema_fields[f"{rel_path}:{node.name}"] = fields
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_") and self._is_public_function_path(rel_path):
                    snapshot.public_functions[f"{rel_path}:{node.name}"] = self._signature(node)
                if rel_path.startswith("app/serializers/"):
                    keys = self._return_dict_keys(node)
                    if keys:
                        snapshot.serializer_keys[f"{rel_path}:{node.name}"] = keys
                if rel_path.startswith("app/api/routers/"):
                    response_model = self._response_model(node)
                    if response_model:
                        snapshot.router_response_models[f"{rel_path}:{node.name}"] = response_model

    @staticmethod
    def _iter_python_files(repo_path: Path) -> list[Path]:
        return [
            path
            for path in repo_path.rglob("*.py")
            if "__pycache__" not in path.parts and ".pytest_cache" not in path.parts
        ]

    @staticmethod
    def _read(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            return ""

    @staticmethod
    def _class_fields(node: ast.ClassDef) -> set[str]:
        fields: set[str] = set()
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.add(stmt.target.id)
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        fields.add(target.id)
        return fields

    @staticmethod
    def _return_dict_keys(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
        keys: set[str] = set()
        for child in ast.walk(node):
            if not isinstance(child, ast.Return) or not isinstance(child.value, ast.Dict):
                continue
            for key_node in child.value.keys:
                if isinstance(key_node, ast.Constant) and isinstance(key_node.value, str):
                    keys.add(key_node.value)
        return keys

    @staticmethod
    def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        args: list[str] = []
        for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
            args.append(arg.arg)
        if node.args.vararg:
            args.append("*" + node.args.vararg.arg)
        if node.args.kwarg:
            args.append("**" + node.args.kwarg.arg)
        return f"({', '.join(args)})"

    @staticmethod
    def _response_model(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        for decorator in node.decorator_list:
            call = decorator if isinstance(decorator, ast.Call) else None
            if call is None:
                continue
            for keyword in call.keywords:
                if keyword.arg == "response_model":
                    return ContractSnapshotter._name(keyword.value)
        return ""

    @staticmethod
    def _name(node: ast.AST) -> str:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        if isinstance(node, ast.Subscript):
            return ContractSnapshotter._name(node.value)
        return ""

    @staticmethod
    def _is_public_function_path(rel_path: str) -> bool:
        return rel_path.startswith(
            (
                "app/services/",
                "app/repositories/",
                "app/domain/",
                "app/serializers/",
                "app/api/routers/",
            )
        )

    @classmethod
    def _find_forbidden_signals(cls, rel_path: str, source: str) -> list[str]:
        signals: list[str] = []
        lowered = source.lower()
        for marker in cls.FORBIDDEN_MARKERS:
            if marker.lower() in lowered:
                signals.append(marker)
        if rel_path in {"pytest.ini", "pyproject.toml", "setup.cfg"} and "addopts" in lowered:
            signals.append("pytest config addopts")
        return signals
