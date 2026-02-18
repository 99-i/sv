# Meson SystemVerilog module

**WARNING: 99% of the code here is vibecoded so use at your own risk.**

This is a meson "module" for RTL design. It includes some tools and simulators and synthesizers so you can use the power of the meson build system.

## Example Usage

This is from my own personal project.

```
project('cpu')

# import the sv module
sv = import('sv')

# define rtl sources to use in the next line
rtl_sources = [
  'rtl/alu.sv',
  'rtl/control_unit.sv',
  'rtl/cpu.sv',
  'rtl/hart.sv',
  'rtl/datapath.sv',
  'rtl/decoder.sv',
  'rtl/fetcher.sv',
  'rtl/fsm.sv',
  'rtl/instruction_register.sv',
  'rtl/memory.sv',
  'rtl/pc_register.sv',
  'rtl/regfile.sv',
]

# declare a SystemVerilog RTL dependency with souces and include directories (for .svh files).
rtl_dep = sv.dependency(
  sources: rtl_sources,
  include_directories: include_directories('rtl/include'),
)

# this is an example of a c++ dependency that I can easily pull into to use with the verilated sources.
riscv_dep = dependency('riscv-riscv', required: true)

# native meson c++ dependency, use it with verilator
cpu_tb_dep = declare_dependency(
  sources: files('sim/cpu/cpu_tb.cpp'),
  include_directories: include_directories('sim/cpu'),
  dependencies: [riscv_dep],
)

# current simulation backends supported: verilator and icarus (not tested with icarus).
verilator_simulation = sv.simulate(
  'sim_verilated_cpu',
  backend: 'verilator',
  mode: 'binary', # modes: 'binary' produces a binary, while 'lint' just uses the backend tool to lint the rtl code.
  top: 'cpu',
  deps: [rtl_dep, cpu_tb_dep], # it automatically sees which dependencies are RTL code and which are C++ and acts accordingly
  extra_args: ['-CFLAGS', '-g', '-O0'] # this needs some work
)


# yosys synthesis,
# and there is also vivado synthesis with the ability
# to specify .xdc constraints, fpga board, and it outputs a bitstream.
yosys_synthesis = sv.synthesize(
        'yosys_synthesis'
        backend = 'yosys',
        top = 'cpu',
        deps = [rtl_dep] # can also run sv.sv2v() which outputs a verilog dependency.
)

```

When I run `meson setup <builddir>` and `ninja -C <builddir>`, it will automatically call verilator and g++ correctly to produce the final executable.

I haven't implemented being able to have verilator c++ sources as a native meson dependency because the files that verilator produces are impossible to predict, which meson needs.

## Future Goals

- Implement the ability to consume/product encrypted IP cores.
- Add support for FPGA boards and things instead of having to manually specify?
- Add support for custom yosys/vivado build scripts (.ys and .tcl)
- Add support for more tools, e.g. quartus, svlint, verible
