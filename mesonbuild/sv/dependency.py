# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import typing as T

from .. import build, mesonlib
from ..interpreterbase import noKwargs, noPosargs, typed_pos_args
from ..modules import ModuleObject

if T.TYPE_CHECKING:
    from ..interpreterbase import TYPE_kwargs, TYPE_var
    from ..modules import ModuleState


class SvDependency(ModuleObject):
    """A lightweight bundle of SystemVerilog sources + include dirs + defines."""

    def __init__(
        self,
        sources: T.List[mesonlib.File],
        include_dirs: T.List[build.IncludeDirs],
        defines: T.List[str],
    ) -> None:
        super().__init__()
        self._sources = sources
        self._include_dirs = include_dirs
        self._defines = defines

        self.methods.update({
            'sources': self.sources_method,
            'include_directories': self.include_directories_method,
            'defines': self.defines_method,
            'merge': self.merge_method,
        })

    @noPosargs
    @noKwargs
    def sources_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[mesonlib.File]:
        return list(self._sources)

    @noPosargs
    @noKwargs
    def include_directories_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[build.IncludeDirs]:
        return list(self._include_dirs)

    @noPosargs
    @noKwargs
    def defines_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[str]:
        return list(self._defines)

    @typed_pos_args('sv_dependency.merge', 'SvDependency', varargs='SvDependency', min_varargs=0)
    @noKwargs
    def merge_method(
        self,
        state: 'ModuleState',
        args: T.Tuple['SvDependency', T.List['SvDependency']],
        kwargs: 'TYPE_kwargs',
    ) -> 'SvDependency':
        base = args[0]
        others = args[1]

        src: T.List[mesonlib.File] = []
        inc: T.List[build.IncludeDirs] = []
        defs: T.List[str] = []

        def _add(dep: 'SvDependency') -> None:
            src.extend(dep._sources)
            inc.extend(dep._include_dirs)
            defs.extend(dep._defines)

        _add(base)
        for dep in others:
            _add(dep)

        def _dedup(seq: T.List[T.Any]) -> T.List[T.Any]:
            seen: set = set()
            out: T.List[T.Any] = []
            for item in seq:
                key = item
                if isinstance(item, mesonlib.File):
                    key = item.relative_name()
                if key in seen:
                    continue
                seen.add(key)
                out.append(item)
            return out

        return SvDependency(_dedup(src), _dedup(inc), _dedup(defs))


class VerilogDependency(ModuleObject):
    """A lightweight bundle of Verilog sources.

    The dependency can point at normal source files and/or generated files.
    Generated files are tracked via `_generated` build targets while `_sources`
    stores the paths that should be passed to downstream tools.
    """

    def __init__(
        self,
        sources: T.List[str],
        generated: T.List[build.CustomTarget],
    ) -> None:
        super().__init__()
        self._sources = sources
        self._generated = generated

        self.methods.update({
            'sources': self.sources_method,
        })

    @noPosargs
    @noKwargs
    def sources_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[str]:
        return list(self._sources)


class Bitstream(ModuleObject):
    """A generated FPGA bitstream artifact."""

    def __init__(self, path: str, target: build.CustomTarget) -> None:
        super().__init__()
        self._path = path
        self._target = target

        self.methods.update({
            'path': self.path_method,
            'target': self.target_method,
        })

    @noPosargs
    @noKwargs
    def path_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> str:
        return self._path

    @noPosargs
    @noKwargs
    def target_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> build.CustomTarget:
        return self._target


class VerilatorCppDependency(ModuleObject):
    """Generated Verilator C++ bundle usable from native Meson C++ targets."""

    def __init__(
        self,
        sources: T.List[T.Union[str, mesonlib.File, build.CustomTarget]],
        include_dirs: T.List[str],
        compile_args: T.List[str],
        link_args: T.List[str],
        target: build.CustomTarget,
    ) -> None:
        super().__init__()
        self._sources = sources
        self._include_dirs = include_dirs
        self._compile_args = compile_args
        self._link_args = link_args
        self._target = target

        self.methods.update({
            'sources': self.sources_method,
            'include_directories': self.include_directories_method,
            'compile_args': self.compile_args_method,
            'link_args': self.link_args_method,
            'target': self.target_method,
        })

    @noPosargs
    @noKwargs
    def sources_method(
        self,
        state: 'ModuleState',
        args: 'TYPE_var',
        kwargs: 'TYPE_kwargs',
    ) -> T.List[T.Union[str, mesonlib.File, build.CustomTarget]]:
        return list(self._sources)

    @noPosargs
    @noKwargs
    def include_directories_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[str]:
        return list(self._include_dirs)

    @noPosargs
    @noKwargs
    def compile_args_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[str]:
        return list(self._compile_args)

    @noPosargs
    @noKwargs
    def link_args_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[str]:
        return list(self._link_args)

    @noPosargs
    @noKwargs
    def target_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> build.CustomTarget:
        return self._target
