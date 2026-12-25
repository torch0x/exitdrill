import ast
import dataclasses
import inspect
from pathlib import Path
from types import UnionType
from typing import Any, get_args, get_origin, get_type_hints

import pytest

import exitdrill
import exitdrill.models as core_models
import exitdrill.protocols.yearn_v3.models as yearn_v3_models
from exitdrill.protocols import yearn_v3

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "exitdrill"
PROTOCOLS_DIR = SRC_ROOT / "protocols"
COMPOSITION_ROOT_FILES = frozenset({SRC_ROOT / "cli.py"})


def _iter_core_python_files() -> list[Path]:
    return sorted(
        path
        for path in SRC_ROOT.rglob("*.py")
        if not path.is_relative_to(PROTOCOLS_DIR) and path not in COMPOSITION_ROOT_FILES
    )


def _resolve_relative_module(file_path: Path, level: int, module: str | None) -> str:
    rel_parts = file_path.relative_to(SRC_ROOT.parent).with_suffix("").parts
    package_parts = rel_parts[:-1]
    anchor_depth = len(package_parts) - (level - 1)
    base_parts = package_parts[: max(anchor_depth, 0)]
    if module:
        return ".".join((*base_parts, module))
    return ".".join(base_parts)


def _contains_float_annotation(annotation: Any) -> bool:
    if annotation is float:
        return True
    origin = get_origin(annotation)
    if origin is float:
        return True
    if origin is UnionType or origin is not None:
        return any(_contains_float_annotation(arg) for arg in get_args(annotation))
    return False


def _collect_dataclasses(module: Any) -> list[type]:
    return [
        obj
        for _, obj in inspect.getmembers(module, inspect.isclass)
        if dataclasses.is_dataclass(obj) and obj.__module__.startswith(module.__name__)
    ]


def test_core_layer_has_no_imports_from_protocols():
    for path in COMPOSITION_ROOT_FILES:
        assert path.exists(), f"Composition root allowlist entry missing: {path}."
    core_files = _iter_core_python_files()
    assert core_files, "Expected core Python modules under src/exitdrill/."

    violations: list[str] = []
    for file_path in core_files:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        rel_path = file_path.relative_to(SRC_ROOT.parent)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "exitdrill.protocols" or alias.name.startswith(
                        "exitdrill.protocols."
                    ):
                        violations.append(
                            f"{rel_path}:{node.lineno} imports {alias.name}"
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    target = node.module or ""
                else:
                    target = _resolve_relative_module(
                        file_path, node.level, node.module
                    )

                if target == "exitdrill.protocols" or target.startswith(
                    "exitdrill.protocols."
                ):
                    violations.append(f"{rel_path}:{node.lineno} imports from {target}")
                elif target == "exitdrill":
                    for alias in node.names:
                        if alias.name == "protocols":
                            violations.append(
                                f"{rel_path}:{node.lineno} imports protocols from exitdrill"
                            )

    assert violations == [], "Protocol boundary violations:\n" + "\n".join(violations)


@pytest.mark.parametrize(
    "module",
    [core_models, yearn_v3_models],
    ids=["core_models", "yearn_v3_models"],
)
def test_all_snapshot_and_report_dataclasses_are_frozen_slotted_and_float_free(module):
    classes = _collect_dataclasses(module)
    assert classes, f"Expected dataclass definitions in {module.__name__}."

    for cls in classes:
        assert cls.__dataclass_params__.frozen is True, (
            f"{cls.__qualname__} must be frozen=True."
        )
        assert "__slots__" in cls.__dict__, (
            f"{cls.__qualname__} must define slots=True."
        )
        assert "__dict__" not in cls.__slots__, (
            f"{cls.__qualname__} must not expose __dict__."
        )

        hints = get_type_hints(cls)
        for field in dataclasses.fields(cls):
            annotation = hints[field.name]
            assert not _contains_float_annotation(annotation), (
                f"{cls.__qualname__}.{field.name} must not use float ({annotation!r})."
            )


@pytest.mark.parametrize(
    "package",
    [exitdrill, core_models, yearn_v3],
    ids=["exitdrill", "exitdrill.models", "exitdrill.protocols.yearn_v3"],
)
def test_public_packages_have_consistent_all_exports(package):
    exported = getattr(package, "__all__", None)
    assert isinstance(exported, list) and len(exported) > 0
    assert len(exported) == len(set(exported)), (
        f"Duplicate names found in {package.__name__}.__all__."
    )
    for symbol_name in exported:
        assert hasattr(package, symbol_name), (
            f"{package.__name__}.__all__ lists missing symbol {symbol_name!r}."
        )
