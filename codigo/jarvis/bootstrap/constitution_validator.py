"""
Validador Constitucional (ConstitutionValidator) del sistema JARVIS AI.

Se ejecuta durante el Bootstrap para analizar estáticamente el código cargado
y asegurar que las reglas arquitectónicas y ADRs no han sido violados.
"""

import ast
import os
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


class ConstitutionViolationException(Exception):
    """Lanzada cuando el validador detecta una infracción crítica en las reglas del sistema."""

    pass


@dataclass(frozen=True)
class ConstitutionValidationReport:
    timestamp: float
    passed: bool
    rules_checked: int
    rules_passed: int
    warnings: Tuple[str, ...]
    violations: Tuple[str, ...]


class ConstitutionValidator:
    """Inspecciona estáticamente el código fuente y el registro para garantizar el cumplimiento arquitectónico."""

    _AST_CACHE: Dict[Tuple[str, int, int], ast.Module] = {}
    _REPORT_CACHE: Dict[Tuple[str, Tuple[Tuple[str, int, int], ...]], ConstitutionValidationReport] = {}

    def __init__(self, base_path: str):
        self.base_path = base_path
        self._violations: List[str] = []
        self._warnings: List[str] = []
        self._rules_checked = 0
        self._rules_passed = 0

    @staticmethod
    def _has_path_segment(filepath: str, segment: str) -> bool:
        parts = os.path.normpath(os.path.abspath(filepath)).split(os.sep)
        return segment in parts

    def _compute_tree_fingerprint(self) -> Tuple[Tuple[str, int, int], ...]:
        entries: List[Tuple[str, int, int]] = []
        for filepath in sorted(self._get_all_python_files()):
            abs_path = os.path.abspath(filepath)
            try:
                st = os.stat(abs_path)
                entries.append((abs_path, int(st.st_mtime_ns), int(st.st_size)))
            except OSError:
                entries.append((abs_path, -1, -1))
        return tuple(entries)

    def validate(self) -> ConstitutionValidationReport:
        """Ejecuta todas las reglas de validación (5 reglas constitucionales)."""
        abs_base = os.path.abspath(self.base_path)
        cache_key = (abs_base, self._compute_tree_fingerprint())
        cached_report = self._REPORT_CACHE.get(cache_key)
        if cached_report is not None:
            return ConstitutionValidationReport(
                timestamp=time.time(),
                passed=cached_report.passed,
                rules_checked=cached_report.rules_checked,
                rules_passed=cached_report.rules_passed,
                warnings=cached_report.warnings,
                violations=cached_report.violations,
            )

        self._violations.clear()
        self._warnings.clear()
        self._rules_checked = 0
        self._rules_passed = 0

        self._check_rule(self._validate_facade_rule_cognition, "ADR-010: Fachada Unificada Cognitiva")
        self._check_rule(self._validate_knowledge_graph_encapsulation, "ADR-005: Encapsulación de Knowledge Graph")
        self._check_rule(
            self._validate_agent_communication,
            "Arquitectura: Agentes Especializados no se comunican directamente",
        )
        self._check_rule(
            self._validate_immutability,
            "Arquitectura: Contratos inmutables (Request/Response/Event/Result/Report/Plan)",
        )
        self._check_rule(
            self._validate_dynamic_imports,
            "Seguridad: Prohibición de imports dinámicos (__import__, importlib, builtins)",
        )

        passed = len(self._violations) == 0

        report = ConstitutionValidationReport(
            timestamp=time.time(),
            passed=passed,
            rules_checked=self._rules_checked,
            rules_passed=self._rules_passed,
            warnings=tuple(self._warnings),
            violations=tuple(self._violations),
        )
        self._REPORT_CACHE[cache_key] = report
        return report

    def _check_rule(self, rule_method, rule_name: str) -> None:
        self._rules_checked += 1
        initial_violations = len(self._violations)
        try:
            rule_method()
        except Exception as e:
            self._violations.append(f"Error evaluando la regla {rule_name}: {e}")

        if len(self._violations) == initial_violations:
            self._rules_passed += 1

    _IGNORED_DIRS = frozenset(
        {".venv", "venv", "env", ".git", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache"}
    )

    def _get_all_python_files(self) -> List[str]:
        py_files = []
        for root, dirs, files in os.walk(self.base_path):
            dirs[:] = [d for d in dirs if d not in self._IGNORED_DIRS]
            for file in files:
                if file.endswith(".py"):
                    py_files.append(os.path.join(root, file))
        return py_files

    def _parse_ast(self, filepath: str) -> Optional[ast.Module]:
        try:
            abs_path = os.path.abspath(filepath)
            st = os.stat(abs_path)
            cache_key = (abs_path, int(st.st_mtime_ns), int(st.st_size))
            cached = self._AST_CACHE.get(cache_key)
            if cached is not None:
                return cached
            with open(abs_path, "r", encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=filepath)
            self._AST_CACHE[cache_key] = tree
            return tree
        except SyntaxError as e:
            self._violations.append(f"CONSTITUTION VIOLATION: Syntax error en {filepath}: {e}")
            return None
        except Exception as e:
            self._violations.append(f"CONSTITUTION VIOLATION: Error leyendo {filepath}: {e}")
            return None

    def _validate_facade_rule_cognition(self):
        """Verifica que componentes internos cognitivos no se importen fuera de cognition."""
        for filepath in self._get_all_python_files():
            abs_path = os.path.abspath(filepath)
            if self._has_path_segment(abs_path, "tests"):
                continue
            # Excepciones válidas: dentro de jarvis/cognition o segmento exacto bootstrap (IoC)
            if "jarvis\\cognition" in abs_path or "jarvis/cognition" in abs_path or self._has_path_segment(abs_path, "bootstrap"):
                continue

            tree = self._parse_ast(filepath)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        mod = node.module or ""
                        if mod == "cognition" or mod.startswith("cognition.") or ".cognition" in mod:
                            for alias in node.names:
                                if alias.name != "CognitiveEngine" and alias.name != "engine":
                                    self._violations.append(
                                        f"ADR-010 VIOLATION: Import relativo prohibido '{alias.name}' desde '{mod}' en {filepath}. "
                                        f"Debe usar CognitiveEngine."
                                    )
                        elif not mod:
                            for alias in node.names:
                                if alias.name == "cognition":
                                    self._violations.append(
                                        f"ADR-010 VIOLATION: Import relativo directo de 'cognition' en {filepath}."
                                    )
                    else:
                        if node.module and ("jarvis.cognition" in node.module or "cognition" == node.module):
                            for alias in node.names:
                                if alias.name != "CognitiveEngine" and alias.name != "engine":
                                    self._violations.append(
                                        f"ADR-010 VIOLATION: {alias.name} importado desde {node.module} en {filepath}. "
                                        f"Debe usar CognitiveEngine."
                                    )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("jarvis.cognition.") or alias.name.startswith("cognition."):
                            if not alias.name.endswith(".engine") and not alias.name.endswith("CognitiveEngine"):
                                self._violations.append(
                                    f"ADR-010 VIOLATION: Módulo {alias.name} importado directamente en {filepath}."
                                )

    def _validate_knowledge_graph_encapsulation(self):
        """Verifica que KnowledgeGraphManager no sea importado fuera de memory."""
        for filepath in self._get_all_python_files():
            abs_path = os.path.abspath(filepath)
            if self._has_path_segment(abs_path, "tests"):
                continue
            if "jarvis\\memory" in abs_path or "jarvis/memory" in abs_path:
                continue

            tree = self._parse_ast(filepath)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if "KnowledgeGraphManager" in alias.name:
                            self._violations.append(
                                f"ADR-005 VIOLATION: KnowledgeGraphManager importado en {filepath}. "
                                f"Debe estar encapsulado en MemoryEngine."
                            )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if "KnowledgeGraphManager" in alias.name or "knowledge_graph" in alias.name:
                            self._violations.append(
                                f"ADR-005 VIOLATION: {alias.name} importado en {filepath}. "
                                f"Debe estar encapsulado en MemoryEngine."
                            )

    def _validate_agent_communication(self):
        """Verifica que los agentes no se importen entre sí directamente."""
        for filepath in self._get_all_python_files():
            abs_path = os.path.abspath(filepath)
            if self._has_path_segment(abs_path, "tests"):
                continue
            if "agents\\specialized" not in abs_path and "agents/specialized" not in abs_path:
                continue
            if abs_path.endswith("__init__.py"):
                continue

            tree = self._parse_ast(filepath)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        self._violations.append(
                            f"ARQUITECTURA VIOLATION: Importación relativa sospechosa en agente especializado ({filepath})."
                        )
                    elif node.module and "specialized" in node.module:
                        self._violations.append(
                            f"ARQUITECTURA VIOLATION: Un agente especializado ({filepath}) importa otro módulo especializado ({node.module})."
                        )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if "agents.specialized" in alias.name:
                            self._violations.append(
                                f"ARQUITECTURA VIOLATION: Un agente especializado ({filepath}) importa {alias.name}."
                            )

    def _validate_immutability(self):
        """Verifica que TODAS las dataclasses en el sistema o clases en archivos contracts.py tengan frozen=True."""
        suffixes = ("Request", "Response", "Event", "Result", "Report", "Plan", "State", "Registration")
        for filepath in self._get_all_python_files():
            if self._has_path_segment(filepath, "tests"):
                continue

            is_contract_file = filepath.endswith("contracts.py")
            tree = self._parse_ast(filepath)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    is_enum = any(isinstance(base, ast.Name) and base.id == "Enum" for base in node.bases)
                    is_exception = any(isinstance(base, ast.Name) and "Exception" in base.id for base in node.bases)
                    is_abc = any(isinstance(base, ast.Name) and base.id == "ABC" for base in node.bases) or any(
                        isinstance(base, ast.Attribute) and base.attr == "ABC" for base in node.bases
                    )

                    if is_enum or is_exception or is_abc:
                        continue

                    has_reserved_suffix = any(node.name.endswith(suf) for suf in suffixes)
                    is_dataclass = False
                    is_frozen = False

                    for dec in node.decorator_list:
                        if isinstance(dec, ast.Name) and dec.id == "dataclass":
                            is_dataclass = True
                        elif isinstance(dec, ast.Call) and getattr(dec.func, "id", "") == "dataclass":
                            is_dataclass = True
                            for kw in dec.keywords:
                                if kw.arg == "frozen" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                    is_frozen = True

                    if is_contract_file and not is_dataclass:
                        self._violations.append(
                            f"INMUTABILIDAD VIOLATION: La clase {node.name} en {filepath} (archivo de contratos) "
                            f"debe ser un @dataclass(frozen=True)."
                        )
                    elif has_reserved_suffix and not is_dataclass:
                        self._violations.append(
                            f"INMUTABILIDAD VIOLATION: La clase {node.name} en {filepath} (sufijo reservado) "
                            f"debe ser un @dataclass(frozen=True)."
                        )
                    elif is_dataclass and not is_frozen:
                        self._violations.append(
                            f"INMUTABILIDAD VIOLATION: La dataclass {node.name} en {filepath} "
                            f"debe tener @dataclass(frozen=True) por regla de Inmutabilidad Profunda."
                        )

    @staticmethod
    def _find_dynamic_violations(tree: ast.Module, filepath: str = "<ast>") -> List[str]:
        violations: List[str] = []
        forbidden_calls = {"__import__", "exec", "eval", "globals", "locals"}
        forbidden_aliases = forbidden_calls | {"type", "getattr"}

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "builtins" or alias.name == "importlib" or alias.name.startswith("importlib."):
                        violations.append(
                            f"SEGURIDAD VIOLATION: Importación prohibida de '{alias.name}' detectada en {filepath}."
                        )
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "builtins" or mod == "importlib" or mod.startswith("importlib."):
                    violations.append(
                        f"SEGURIDAD VIOLATION: Importación prohibida desde '{mod}' detectada en {filepath}."
                    )
            elif isinstance(node, ast.Name) and node.id == "__builtins__":
                violations.append(
                    f"SEGURIDAD VIOLATION: Referencia directa a __builtins__ detectada en {filepath}."
                )
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    if node.func.id in forbidden_calls:
                        violations.append(
                            f"SEGURIDAD VIOLATION: Uso de {node.func.id} detectado en {filepath}. "
                            f"Los imports dinámicos y la ejecución dinámica están prohibidos por el ConstitutionValidator."
                        )
                    elif node.func.id == "type" and len(node.args) == 3:
                        violations.append(
                            f"SEGURIDAD VIOLATION: Creación dinámica de clases via type() detectada en {filepath}. "
                            f"Esto evade la verificación estática de inmutabilidad."
                        )
                    elif node.func.id == "getattr" and len(node.args) >= 2:
                        if isinstance(node.args[1], ast.Constant) and node.args[1].value in (
                            "__import__",
                            "eval",
                            "exec",
                        ):
                            violations.append(
                                f"SEGURIDAD VIOLATION: Uso de getattr con '{node.args[1].value}' detectado en {filepath}. "
                                f"Los imports y ejecución dinámicos están prohibidos por el ConstitutionValidator."
                            )
                elif isinstance(node.func, ast.Attribute) and node.func.attr in (
                    "import_module",
                    "__import__",
                    "eval",
                    "exec",
                ):
                    violations.append(
                        f"SEGURIDAD VIOLATION: Uso de '.{node.func.attr}()' detectado en {filepath}. "
                        f"Los imports y ejecución dinámicos están prohibidos por el ConstitutionValidator."
                    )
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and isinstance(node.value, ast.Name):
                        if node.value.id in forbidden_aliases:
                            violations.append(
                                f"SEGURIDAD VIOLATION: Creación de alias para '{node.value.id}' (t = {node.value.id}) detectada en {filepath}. "
                                f"Esto evade la verificación estática."
                            )
            elif isinstance(node, ast.Subscript):
                if isinstance(node.value, ast.Name) and node.value.id == "__builtins__":
                    violations.append(
                        f"SEGURIDAD VIOLATION: Acceso a __builtins__ detectado en {filepath}. "
                        f"Puede usarse para importación dinámica y evasión."
                    )
        return violations

    def _validate_dynamic_imports(self):
        """Verifica que no se usen métodos de importación o ejecución dinámica que evadan el AST estático."""
        for filepath in self._get_all_python_files():
            if self._has_path_segment(filepath, "tests"):
                continue

            tree = self._parse_ast(filepath)
            if tree is None:
                continue
            self._violations.extend(self._find_dynamic_violations(tree, filepath=filepath))

    def validate_ast(self, tree: ast.Module) -> bool:
        """Helper for tests to validate a specific AST tree for dynamic imports."""
        return len(self._find_dynamic_violations(tree)) == 0
