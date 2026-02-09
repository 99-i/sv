# SPDX-License-Identifier: Apache-2.0
#
# A *basic* SystemVerilog Meson extension module (prototype).
# Put this file at: mesonbuild/modules/sv.py  (or your fork equivalent)
#
# This is intentionally small and conservative:
# - A first-class "sv_dependency" object to bundle SV sources/include dirs/defines.
# - Basic backends:
#     * Simulation: Verilator (as a run_target; optionally a custom_target via `verilator --binary` if available)
#     * Synthesis: Yosys (custom_target that produces a netlist)
# - Designed so you can extend to Vivado/Quartus/etc by adding backend adapters later.
#
# NOTE:
# Meson’s internal APIs are not officially stable for out-of-tree modules.
# This follows patterns used by in-tree modules (like cmake.py). You may need
# small adjustments depending on your Meson version.

from __future__ import annotations

import os
import typing as T

from . import ExtensionModule, ModuleReturnValue, ModuleObject, ModuleInfo

from .. import build, mesonlib
from ..interpreterbase import (
    noPosargs,
    noKwargs,
    typed_pos_args,
    typed_kwargs,
    KwargInfo,
    ContainerTypeInfo,
    InvalidArguments,
    InterpreterException,
)
from ..interpreter.type_checking import NoneType, REQUIRED_KW, INSTALL_DIR_KW, in_set_validator

if T.TYPE_CHECKING:
    from ..interpreter import Interpreter
    from ..interpreterbase import TYPE_var, TYPE_kwargs
    from . import ModuleState
    from typing_extensions import TypedDict

# ----------------------------
# Dependency object
# ----------------------------

class SvDependency(ModuleObject):
    """A lightweight bundle of SV/V sources + include dirs + defines.

    This is NOT a Meson 'dependency.Dependency' (C/C++ style),
    because HDL tools want sources/incs/defines rather than link flags.
    """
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
        # args[0] is "self" per typed_pos_args, but Meson passes it as first arg.
        base = args[0]
        others = args[1]

        src: T.List[mesonlib.File] = []
        inc: T.List[build.IncludeDirs] = []
        defs: T.List[str] = []

        def _add(d: SvDependency) -> None:
            src.extend(d._sources)
            inc.extend(d._include_dirs)
            defs.extend(d._defines)

        _add(base)
        for d in others:
            _add(d)

        # De-dup while preserving order
        def _dedup(seq: T.List[T.Any]) -> T.List[T.Any]:
            seen: set = set()
            out: T.List[T.Any] = []
            for x in seq:
                k = x
                # mesonlib.File isn't hashable; use its relative name
                if isinstance(x, mesonlib.File):
                    k = x.relative_name()
                if k in seen:
                    continue
                seen.add(k)
                out.append(x)
            return out

        return SvDependency(_dedup(src), _dedup(inc), _dedup(defs))


# ----------------------------
# Module
# ----------------------------

_SIM_BACKENDS = {'verilator'}
_SYNTH_BACKENDS = {'yosys'}

class SvModule(ExtensionModule):
    """Basic SystemVerilog toolkit module."""

    INFO = ModuleInfo('sv', '1.0.0')

    def __init__(self, interpreter: 'Interpreter') -> None:
        super().__init__(interpreter)
        self.methods.update({
            'dependency': self.dependency,
            'simulate': self.simulate,
            'synthesize': self.synthesize,
        })

    def _as_files(self, state: 'ModuleState', srcs: T.Sequence[T.Union[str, mesonlib.File]]) -> T.List[mesonlib.File]:
        out: T.List[mesonlib.File] = []
        for s in srcs:
            if isinstance(s, mesonlib.File):
                out.append(s)
            else:
                out.append(mesonlib.File.from_source_file(state.environment.source_dir, state.subdir, s))
        return out

    def _flatten_dep(self, deps: T.Sequence[SvDependency]) -> T.Tuple[T.List[mesonlib.File], T.List[build.IncludeDirs], T.List[str]]:
        src: T.List[mesonlib.File] = []
        inc: T.List[build.IncludeDirs] = []
        defs: T.List[str] = []
        for d in deps:
            src += d._sources
            inc += d._include_dirs
            defs += d._defines
        return src, inc, defs

    # ---- sv.dependency() ----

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

    # ---- sv.simulate() ----

    class _SimKw(T.TypedDict):
        backend: str
        top: str
        sources: T.List[T.Union[str, mesonlib.File]]
        deps: T.List[SvDependency]
        extra_args: T.List[str]
        workdir: T.Optional[str]
        required: bool
        name: T.Optional[str]

    @typed_pos_args('sv.simulate', str)
    @typed_kwargs(
        'sv.simulate',
        KwargInfo('backend', str, default='verilator', validator=in_set_validator(_SIM_BACKENDS)),
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, SvDependency), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('workdir', (str, NoneType), default=None),
        REQUIRED_KW,
        KwargInfo('name', (str, NoneType), default=None),
    )
    def simulate(
        self,
        state: 'ModuleState',
        args: T.Tuple[str],
        kwargs: _SimKw,
    ) -> ModuleReturnValue:
        """Create a simulation *run target*.

        For now this is a run_target that invokes the backend tool.
        You can extend this later to generate an actual build artifact (sim binary).
        """
        tgt_name = args[0]
        backend = kwargs['backend']
        top = kwargs['top']

        # Collect sources from explicit + deps
        src_files = self._as_files(state, kwargs['sources'])
        dep_src, dep_inc, dep_defs = self._flatten_dep(kwargs['deps'])
        src_files += dep_src

        # Convert include dirs to backend args (best-effort; IncludeDirs may include multiple dirs)
        inc_args: T.List[str] = []
        for inc in dep_inc:
            # IncludeDirs stores source/build paths; we pass both if present.
            for p in inc.get_incdirs():
                inc_args.append(f'-I{p}')

        def_args: T.List[str] = []
        for d in dep_defs:
            # Verilator uses +define+ or -D depending on mode; we’ll use -D.
            def_args.append(f'-D{d}')

        if backend == 'verilator':
            verilator = state.find_program('verilator', required=kwargs['required'])
            if not verilator.found():
                # required=False: return a disabled run target (Meson has no “null target” object;
                # we must raise if required; otherwise create an always-failing but named target)
                raise mesonlib.MesonException('verilator not found and required=false is not yet supported here')

            # If your Verilator supports --binary, you can upgrade this to a custom_target later.
            # For now, we just run Verilator in “lint/elab” mode as a sanity check simulation step.
            cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
            cmd += verilator.get_command()
            cmd += ['--sv', '--lint-only', '--top-module', top]
            cmd += inc_args + def_args + list(kwargs['extra_args'])
            cmd += src_files

            rt_name = kwargs['name'] or (tgt_name + '_sim')
            run = build.RunTarget(
                rt_name,
                cmd,            # (often: a list like ['prog', 'arg1', ...])
                [],             # depends
                state.subdir,   # <-- required in current signature
                state.subproject,
                state.environment,
                default_env=True,   # or False, depending on what you want
            )

            return ModuleReturnValue(run, [run])

        raise InvalidArguments(f'Unknown simulation backend: {backend}')

    # ---- sv.synthesize() ----

    class _SynthKw(T.TypedDict):
        backend: str
        top: str
        sources: T.List[T.Union[str, mesonlib.File]]
        deps: T.List[SvDependency]
        extra_args: T.List[str]
        output: str
        required: bool
        install: bool
        install_dir: T.Optional[str]

    @typed_pos_args('sv.synthesize', str)
    @typed_kwargs(
        'sv.synthesize',
        KwargInfo('backend', str, default='yosys', validator=in_set_validator(_SYNTH_BACKENDS)),
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, SvDependency), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('output', str, default='netlist.v'),
        REQUIRED_KW,
        KwargInfo('install', bool, default=False),
        INSTALL_DIR_KW,
    )
    def synthesize(
        self,
        state: 'ModuleState',
        args: T.Tuple[str],
        kwargs: _SynthKw,
    ) -> ModuleReturnValue:
        """Create a synthesis *custom target*.

        Yosys flow (basic):
          yosys -p "read_verilog -sv ...; synth -top <top>; write_verilog <out>"
        """
        tgt_name = args[0]
        backend = kwargs['backend']
        top = kwargs['top']

        src_files = self._as_files(state, kwargs['sources'])
        dep_src, dep_inc, dep_defs = self._flatten_dep(kwargs['deps'])
        src_files += dep_src

        inc_args: T.List[str] = []
        for inc in dep_inc:
            for p in inc.get_incdirs():
                inc_args.append(f'-I{p}')

        def_args: T.List[str] = []
        for d in dep_defs:
            def_args.append(f'-D{d}')

        if backend == 'yosys':
            yosys = state.find_program('yosys', required=kwargs['required'])
            if not yosys.found():
                raise mesonlib.MesonException('yosys not found and required=false is not yet supported here')

            outname = kwargs['output']
            # Build a small, explicit yosys script in one -p string.
            # For “basic features”, do not attempt FPGA-specific `synth_xilinx`, etc.
            read = 'read_verilog -sv ' + ' '.join(def_args + inc_args) + ' ' + ' '.join([f'"{f.relative_name()}"' for f in src_files])
            script = '; '.join([
                read,
                f'synth -top {top}',
                f'write_verilog {outname}',
            ])
            script += ''.join(['; ' + a for a in kwargs['extra_args']])

            # Custom target outputs live in the build dir.
            ct = build.CustomTarget(
                name=tgt_name,
                subdir=state.subdir,
                subproject=state.subproject,
                environment=state.environment,
                command=yosys.get_command() + ['-p', script],
                sources=src_files,
                outputs=[outname],
                build_by_default=True,
                install=kwargs['install'],
                install_dir=kwargs['install_dir'],
            )
            return ModuleReturnValue(ct, [ct])

        raise InvalidArguments(f'Unknown synthesis backend: {backend}')


def initialize(interp: 'Interpreter') -> SvModule:
    return SvModule(interp)
