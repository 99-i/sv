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
import shlex
import typing as T

from . import ExtensionModule, ModuleReturnValue, ModuleObject, ModuleInfo

from .. import build, mesonlib
from ..dependencies import Dependency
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

    def _flatten_cpp_deps(
        self,
        state: 'ModuleState',
        deps: T.Sequence[Dependency],
    ) -> T.Tuple[T.List[mesonlib.File], T.List[build.IncludeDirs], T.List[str], T.List[str]]:
        src: T.List[mesonlib.File] = []
        inc: T.List[build.IncludeDirs] = []
        cflags: T.List[str] = []
        ldflags: T.List[str] = []

        for dep in deps:
            dep_sources = dep.get_sources()
            for s in dep_sources:
                if isinstance(s, mesonlib.File):
                    src.append(s)
                elif isinstance(s, str):
                    src.append(mesonlib.File.from_source_file(state.environment.source_dir, state.subdir, s))
                else:
                    raise InvalidArguments(
                        'cpp_dependencies sources must be files or strings; '
                    )
            inc.extend(dep.get_include_dirs())
            cflags.extend(dep.get_compile_args())
            ldflags.extend(dep.get_link_args())

        return src, inc, cflags, ldflags

    def _incdir_args(self, state: 'ModuleState', incs: T.Sequence[build.IncludeDirs]) -> T.List[str]:
        """Best-effort conversion of IncludeDirs to -I args for HDL tools.

        IncludeDirs can map to both source and build paths; to_string_list()
        is the most robust internal helper if available on this Meson version.
        """
        out: T.List[str] = []
        for inc in incs:
            # Prefer Meson's own expansion if present.
            if hasattr(inc, 'to_string_list'):
                for p in inc.to_string_list(state.environment.source_dir, state.environment.build_dir):
                    out.append(f'-I{p}')
            else:
                # Fallback: raw incdirs (may be relative); still better than nothing.
                for p in inc.get_incdirs():
                    out.append(f'-I{p}')
        return out

    def _abs_src(self, state: 'ModuleState', f: mesonlib.File) -> str:
        # yosys/verilator are invoked from the build dir; absolute paths are safest.
        return f.absolute_path(state.environment.source_dir, state.environment.build_dir)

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
        cpp_files = []
        dep_src, dep_inc, dep_defs, cpp_dep_src, cpp_dep_inc, cpp_dep_cflags, cpp_dep_ldflags = self._flatten_sim_deps(
            state,
            kwargs['deps'],
        )
        src_files += dep_src
        cpp_files += cpp_dep_src

        # Convert include dirs to backend args
        inc_args = self._incdir_args(state, dep_inc)
        cpp_inc_args = self._incdir_args(state, cpp_dep_inc)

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

            mode = kwargs['mode']

            if mode == 'lint':
                # Sanity step: lint-only elaboration.
                cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
                cmd += verilator.get_command()
                cmd += ['--sv', '--lint-only', '--top-module', top]
                cmd += inc_args + def_args + list(kwargs['extra_args'])
                cmd += src_files

                rt_name = kwargs['name'] or tgt_name
                run = build.RunTarget(
                    rt_name,
                    cmd,
                    [],
                    state.subdir,
                    state.subproject,
                    state.environment,
                    default_env=True,
                )
                return ModuleReturnValue(run, [run])

            # mode == 'binary': split simulation into two build stages:
            #   1) Verilator code-generation (--cc/--exe, no --build)
            #   2) Native C++ compilation through the generated makefile
            #
            # This keeps Verilator focused on SV elaboration/codegen and lets us hook
            # into the C++ build step directly (e.g. through Bear) for richer tooling data.
            if not cpp_files:
                raise InvalidArguments(
                    'sv.simulate(mode: \'binary\') requires at least one C++ source file '
                    '(C++ sources from deps).'
                )

            rt_name = kwargs['name'] or tgt_name
            obj_dir = f'{tgt_name}'
            exe_name = f'{tgt_name}.exe' if mesonlib.is_windows() else f'{tgt_name}'
            exe_rel = os.path.join(state.subdir, obj_dir, exe_name)

            # Verilator expects paths as strings; use absolute paths to avoid cwd sensitivity.
            sv_abs = [self._abs_src(state, f) for f in src_files]
            cpp_abs = [self._abs_src(state, f) for f in cpp_files]

            cflags = cpp_dep_cflags + cpp_inc_args
            ldflags = cpp_dep_ldflags
            cflag_args = ['-CFLAGS', ' '.join(cflags)] if cflags else []
            ldflag_args = ['-LDFLAGS', ' '.join(ldflags)] if ldflags else []

            verilator_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
            verilator_cmd += verilator.get_command()
            verilator_cmd += [
                '--sv',
                '--cc',
                '--exe',
                '--top-module', top,
                '--Mdir', os.path.join(state.subdir, obj_dir),
                '-o', exe_name,
            ] + inc_args + def_args + cflag_args + ldflag_args + list(kwargs['extra_args']) + list(kwargs['cpp_args']) + sv_abs + cpp_abs

            verilated_mk = f'V{top}.mk'

            # Stage 1: generate Verilated C++ and makefiles.
            gen_ct = build.CustomTarget(
                name=f'{tgt_name}_verilate',
                subdir=state.subdir,
                subproject=state.subproject,
                environment=state.environment,
                command=verilator_cmd,
                sources=src_files + cpp_files,
                outputs=[os.path.join(obj_dir, verilated_mk)],
                build_by_default=True,
            )

            make = state.find_program('make', required=kwargs['required'])
            if not make.found():
                raise mesonlib.MesonException('make not found and required=false is not yet supported here')

            # Stage 2: build native C++ from generated makefiles.
            make_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
            make_cmd += make.get_command()
            make_cmd += ['-C', os.path.join(state.subdir, obj_dir), '-f', verilated_mk]

            # If Bear is available, run it on the make stage so compile_commands.json records
            # the actual C++ compiler invocations emitted by Verilator's generated build.
            bear = state.find_program('bear', required=False)
            if bear.found():
                build_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
                build_cmd += bear.get_command()
                build_cmd += ['--append', '--output', 'compile_commands.json', '--']
                build_cmd += make_cmd
            else:
                build_cmd = make_cmd

            # This stage is modeled as producing the simulation executable.
            build_ct = build.CustomTarget(
                name=tgt_name,
                subdir=state.subdir,
                subproject=state.subproject,
                environment=state.environment,
                command=build_cmd,
                sources=[gen_ct],
                outputs=[os.path.join(obj_dir, exe_name)],
                build_by_default=True,
            )

            # Run step (run_target): depends on the build_ct and executes the produced binary.
            run = build.RunTarget(
                rt_name,
                [exe_rel],
                [build_ct],
                state.subdir,
                state.subproject,
                state.environment,
                default_env=True,
            )

            return ModuleReturnValue(run, [gen_ct, build_ct, run])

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

        inc_args = self._incdir_args(state, dep_inc)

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
            # IMPORTANT: yosys runs from the build dir; use absolute paths for RTL files.
            # Also, keep -I/-D on read_verilog so includes/ifdefs work.
            sv_abs = [self._abs_src(state, f) for f in src_files]
            read = 'read_verilog -sv ' + ' '.join(def_args + inc_args) + ' ' + ' '.join([f'"{p}"' for p in sv_abs])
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
