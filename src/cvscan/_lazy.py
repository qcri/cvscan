"""Package re-exports that load their submodule on first use (PEP 562).

A package such as `cvscan.research` keeps its pure types in `models` and the code that calls a model
or the network beside them. Importing `cvscan.research.models` runs the package's `__init__` first,
so an `__init__` that imported every submodule eagerly would drag the behaviour modules into the
storage layer the moment it asked for a dataclass. Re-exporting through a module `__getattr__`
keeps `from cvscan.research import Researcher` working while `cvscan.research.models` stays pure.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from importlib import import_module


def exports(
    package: str, where: Mapping[str, tuple[str, ...]]
) -> tuple[Callable[[str], object], Callable[[], list[str]]]:
    """A `__getattr__` and `__dir__` for `package`, re-exporting each submodule's listed names.

    A name is looked up in its submodule the first time it is asked for and then kept on the
    package, so it is the same object `from package.submodule import name` returns.
    """
    located = {name: module for module, names in where.items() for name in names}

    def __getattr__(name: str) -> object:
        module = located.get(name)
        if module is None:
            raise AttributeError(f"module {package!r} has no attribute {name!r}")
        value = getattr(import_module(f"{package}.{module}"), name)
        setattr(sys.modules[package], name, value)
        return value

    def __dir__() -> list[str]:
        return sorted({*vars(sys.modules[package]), *located})

    return __getattr__, __dir__
