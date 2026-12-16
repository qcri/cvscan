"""The storage layer and the pure types load without any module that calls a model or the network.

`uv run lint-imports` checks the static imports. This checks what actually runs: the mixed packages
re-export lazily, and a lazy re-export that quietly turned eager would pass the import contracts
(they ignore the type-checking imports) while loading every behaviour module behind the store.
"""

from __future__ import annotations

import importlib
import subprocess
import sys

import pytest

LAZY = ["cvscan.focus", "cvscan.interview", "cvscan.research", "cvscan.scholar"]
PURE = {
    "cvscan.focus.models",
    "cvscan.interview.models",
    "cvscan.research.models",
    "cvscan.scholar.models",
    "cvscan.scholar.names",
}


def test_the_store_loads_only_pure_modules():
    code = "import sys, cvscan.store; print(*sorted(m for m in sys.modules if m.startswith('cvscan.')))"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = set(run.stdout.split())
    inside = {name for name in loaded if any(name.startswith(package + ".") for package in LAZY)}
    assert inside <= PURE, inside - PURE
    assert not loaded & {"cvscan.extract", "cvscan.llm", "cvscan.chat", "cvscan.similar", "cvscan.pipeline"}


@pytest.mark.parametrize("package", LAZY)
def test_a_fresh_package_lists_its_lazy_names(package):
    """Before anything is resolved: `dir()` must advertise names that are not loaded yet."""
    code = f"import {package} as p; print(set(p.__all__) <= set(dir(p)))"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "True"


@pytest.mark.parametrize("package", LAZY)
def test_every_exported_name_resolves(package):
    module = importlib.import_module(package)
    assert len(set(module.__all__)) == len(module.__all__)
    for name in module.__all__:
        assert getattr(module, name) is not None or name.isupper()
    assert set(module.__all__) <= set(dir(module))
    with pytest.raises(AttributeError):
        module.no_such_name  # noqa: B018
