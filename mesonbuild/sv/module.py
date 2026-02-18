# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
import typing as T

from .. import build, mesonlib
from ..dependencies import Dependency
from ..interpreter.type_checking import INSTALL_DIR_KW, NoneType, REQUIRED_KW, in_set_validator
from ..interpreterbase import (
    ContainerTypeInfo,
    InvalidArguments,
    KwargInfo,
    noPosargs,
    typed_kwargs,
    typed_pos_args,
)
from ..modules import ExtensionModule, ModuleInfo, ModuleReturnValue
from .backends.sim.icarus import simulate as simulate_icarus
from .backends.sim.verilator import simulate as simulate_verilator
from .backends.synth.vivado import synthesize as synthesize_vivado
from .backends.synth.yosys import synthesize as synthesize_yosys
from .dependency import SvDependency, VerilogDependency
from .tools.sv2v import create_sv2v_target

if T.TYPE_CHECKING:
    from typing_extensions import TypedDict

    from ..interpreter import Interpreter
    from ..interpreterbase import TYPE_var
    from ..modules import ModuleState

_SIM_BACKENDS = {'icarus', 'verilator'}
_SYNTH_BACKENDS = {'yosys', 'vivado'}


class SvModule(ExtensionModule):
    """Basic SystemVerilog toolkit module."""

    INFO = ModuleInfo('sv', '1.0.0')

    def __init__(self, interpreter: 'Interpreter') -> None:
        super().__init__(interpreter)
        self.methods.update({
            'dependency': self.dependency,
            'sv2v': self.sv2v,
            'simulate': self.simulate,
            'synthesize': self.synthesize,
        })

    def _as_files(self, state: 'ModuleState', srcs: T.Sequence[T.Union[str, mesonlib.File]]) -> T.List[mesonlib.File]:
        out: T.List[mesonlib.File] = []
        for source in srcs:
            if isinstance(source, mesonlib.File):
                out.append(source)
            else:
                out.append(mesonlib.File.from_source_file(state.environment.source_dir, state.subdir, source))
        return out

    def _flatten_dep(
        self,
        deps: T.Sequence[T.Union[SvDependency, VerilogDependency]],
    ) -> T.Tuple[T.List[mesonlib.File], T.List[str], T.List[build.CustomTarget], T.List[build.IncludeDirs], T.List[str]]:
        sv_src: T.List[mesonlib.File] = []
        v_src: T.List[str] = []
        generated: T.List[build.CustomTarget] = []
        inc: T.List[build.IncludeDirs] = []
        defs: T.List[str] = []
        for dep in deps:
            if isinstance(dep, SvDependency):
                sv_src += dep._sources
                inc += dep._include_dirs
                defs += dep._defines
                continue
            v_src += dep._sources
            generated += dep._generated
        return sv_src, v_src, generated, inc, defs

    def _flatten_sim_deps(
        self,
        state: 'ModuleState',
        deps: T.Sequence[T.Union[SvDependency, Dependency]],
    ) -> T.Tuple[
        T.List[mesonlib.File],
        T.List[build.IncludeDirs],
        T.List[str],
        T.List[mesonlib.File],
        T.List[build.IncludeDirs],
        T.List[str],
        T.List[str],
    ]:
        sv_src: T.List[mesonlib.File] = []
        sv_inc: T.List[build.IncludeDirs] = []
        sv_defs: T.List[str] = []
        cpp_src: T.List[mesonlib.File] = []
        cpp_inc: T.List[build.IncludeDirs] = []
        cpp_cflags: T.List[str] = []
        cpp_ldflags: T.List[str] = []

        for dep in deps:
            if isinstance(dep, SvDependency):
                sv_src += dep._sources
                sv_inc += dep._include_dirs
                sv_defs += dep._defines
                continue

            dep_src, dep_inc, dep_cflags, dep_ldflags = self._flatten_cpp_deps(state, [dep])
            cpp_src += dep_src
            cpp_inc += dep_inc
            cpp_cflags += dep_cflags
            cpp_ldflags += dep_ldflags

        return sv_src, sv_inc, sv_defs, cpp_src, cpp_inc, cpp_cflags, cpp_ldflags

    def _flatten_cpp_deps(self, state, deps):
        src, inc, cflags, ldflags = [], [], [], []
        seen: T.Set[int] = set()
    
        def visit(dep: Dependency) -> None:
            if id(dep) in seen:
                return
            seen.add(id(dep))
    
            # Direct properties (what you already do)
            for source in dep.get_sources():
                if isinstance(source, mesonlib.File):
                    src.append(source)
                elif isinstance(source, str):
                    src.append(mesonlib.File.from_source_file(
                        state.environment.source_dir, state.subdir, source))
                else:
                    raise InvalidArguments('cpp_dependencies sources must be files or strings; ')
            inc.extend(dep.get_include_dirs())
            cflags.extend(dep.get_compile_args())
            ldflags.extend(dep.get_link_args())
    
            # --- NEW: recurse into transitive deps for internal deps ---
            # declare_dependency() returns an InternalDependency, which keeps nested deps
            # in internal lists (names vary by Meson version).
            for attr in ('dependencies', 'ext_deps', 'compile_deps'):
                sub = getattr(dep, attr, None)
                if sub:
                    for d in sub:
                        if isinstance(d, Dependency):
                            visit(d)
    
        for d in deps:
            visit(d)
    
        return src, inc, cflags, ldflags

    def _incdir_args(self, state: 'ModuleState', incs: T.Sequence[build.IncludeDirs]) -> T.List[str]:
        out: T.List[str] = []
        for inc in incs:
            if hasattr(inc, 'to_string_list'):
                for path in inc.to_string_list(state.environment.source_dir, state.environment.build_dir):
                    out.append(f'-I{path}')
            else:
                for path in inc.get_incdirs():
                    out.append(f'-I{path}')
        return out

    def _abs_src(self, state: 'ModuleState', source: mesonlib.File) -> str:
        return source.absolute_path(state.environment.source_dir, state.environment.build_dir)

    class _DepKw(T.TypedDict):
        sources: T.List[T.Union[str, mesonlib.File]]
        include_directories: T.List[build.IncludeDirs]
        defines: T.List[str]

    @noPosargs
    @typed_kwargs(
        'sv.dependency',
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('include_directories', ContainerTypeInfo(list, build.IncludeDirs), default=[], listify=True),
        KwargInfo('defines', ContainerTypeInfo(list, str), default=[], listify=True),
    )
    def dependency(self, state: 'ModuleState', args: 'TYPE_var', kwargs: _DepKw) -> SvDependency:
        src_files = self._as_files(state, kwargs['sources'])
        return SvDependency(src_files, list(kwargs['include_directories']), list(kwargs['defines']))

    class _Sv2vKw(T.TypedDict):
        dep: SvDependency
        output: str
        extra_args: T.List[str]
        required: bool

    @typed_pos_args('sv.sv2v', str)
    @typed_kwargs(
        'sv.sv2v',
        KwargInfo('dep', SvDependency, required=True),
        KwargInfo('output', str, default='converted.v'),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        REQUIRED_KW,
    )
    def sv2v(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _Sv2vKw) -> ModuleReturnValue:
        tgt_name = args[0]
        return create_sv2v_target(
            self,
            state,
            tgt_name,
            kwargs['dep'],
            kwargs['output'],
            kwargs['extra_args'],
            kwargs['required'],
        )

    class _SimKw(T.TypedDict):
        backend: str
        mode: str
        top: str
        sources: T.List[T.Union[str, mesonlib.File]]
        cpp_args: T.List[str]
        deps: T.List[T.Union[SvDependency, Dependency]]
        extra_args: T.List[str]
        workdir: T.Optional[str]
        required: bool
        name: T.Optional[str]

    @typed_pos_args('sv.simulate', str)
    @typed_kwargs(
        'sv.simulate',
        KwargInfo('backend', str, default='verilator', validator=in_set_validator(_SIM_BACKENDS)),
        KwargInfo('mode', str, default='binary', validator=in_set_validator({'lint', 'binary'})),
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('cpp_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, (SvDependency, Dependency)), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('workdir', (str, NoneType), default=None),
        REQUIRED_KW,
        KwargInfo('name', (str, NoneType), default=None),
    )
    def simulate(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _SimKw) -> ModuleReturnValue:
        tgt_name = args[0]
        backend = kwargs['backend']
        top = kwargs['top']

        src_files = self._as_files(state, kwargs['sources'])
        cpp_files: T.List[mesonlib.File] = []
        dep_src, dep_inc, dep_defs, cpp_dep_src, cpp_dep_inc, cpp_dep_cflags, cpp_dep_ldflags = self._flatten_sim_deps(
            state,
            kwargs['deps'],
        )
        src_files += dep_src
        cpp_files += cpp_dep_src

        inc_args = self._incdir_args(state, dep_inc)
        cpp_inc_args = self._incdir_args(state, cpp_dep_inc)

        def_args = [f'-D{value}' for value in dep_defs]

        if backend == 'verilator':
            return simulate_verilator(
                self,
                state,
                tgt_name,
                top,
                kwargs['mode'],
                src_files,
                cpp_files,
                inc_args,
                def_args,
                cpp_inc_args,
                cpp_dep_cflags,
                cpp_dep_ldflags,
                kwargs['extra_args'],
                kwargs['cpp_args'],
                kwargs['required'],
                kwargs['name'] or tgt_name,
            )

        if backend == 'icarus':
            return simulate_icarus(
                self,
                state,
                tgt_name,
                top,
                kwargs['mode'],
                src_files,
                cpp_files,
                inc_args,
                def_args,
                cpp_inc_args,
                cpp_dep_cflags,
                cpp_dep_ldflags,
                kwargs['extra_args'],
                kwargs['cpp_args'],
                kwargs['required'],
                kwargs['name'] or tgt_name,
            )

        raise InvalidArguments(f'Unknown simulation backend: {backend}')

    class _SynthKw(T.TypedDict):
        backend: str
        top: str
        sources: T.List[T.Union[str, mesonlib.File]]
        deps: T.List[T.Union[SvDependency, VerilogDependency]]
        constraints: T.List[T.Union[str, mesonlib.File]]
        extra_args: T.List[str]
        output: str
        part: T.Optional[str]
        project_name: T.Optional[str]
        project_dir: T.Optional[str]
        required: bool
        install: bool
        install_dir: T.Optional[str]

    @typed_pos_args('sv.synthesize', str)
    @typed_kwargs(
        'sv.synthesize',
        KwargInfo('backend', str, default='yosys', validator=in_set_validator(_SYNTH_BACKENDS)),
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, (SvDependency, VerilogDependency)), default=[], listify=True),
        KwargInfo('constraints', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('output', str, default='netlist.v'),
        KwargInfo('part', (str, NoneType), default=None),
        KwargInfo('project_name', (str, NoneType), default=None),
        KwargInfo('project_dir', (str, NoneType), default=None),
        REQUIRED_KW,
        KwargInfo('install', bool, default=False),
        INSTALL_DIR_KW,
    )
    def synthesize(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _SynthKw) -> ModuleReturnValue:
        tgt_name = args[0]
        backend = kwargs['backend']
        top = kwargs['top']

        explicit_src = self._as_files(state, kwargs['sources'])
        dep_sv_src, dep_v_src, dep_generated, dep_inc, dep_defs = self._flatten_dep(kwargs['deps'])
        sv_src = explicit_src + dep_sv_src

        inc_args = self._incdir_args(state, dep_inc)
        def_args = [f'-D{value}' for value in dep_defs]

        if backend == 'yosys':
            return synthesize_yosys(
                state,
                tgt_name,
                top,
                sv_src,
                dep_v_src,
                dep_generated,
                def_args,
                inc_args,
                kwargs['output'],
                kwargs['extra_args'],
                kwargs['required'],
                kwargs['install'],
                kwargs['install_dir'],
                self._abs_src,
            )

        if backend == 'vivado':
            constraints = self._as_files(state, kwargs['constraints'])
            return synthesize_vivado(
                state,
                tgt_name,
                top,
                sv_src,
                dep_v_src,
                dep_generated,
                constraints,
                kwargs['output'],
                kwargs['part'],
                kwargs['project_name'],
                kwargs['project_dir'],
                kwargs['extra_args'],
                kwargs['required'],
                kwargs['install'],
                kwargs['install_dir'],
                self._abs_src,
            )

        raise InvalidArguments(f'Unknown synthesis backend: {backend}')


def initialize(interp: 'Interpreter') -> SvModule:
    return SvModule(interp)
