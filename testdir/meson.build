project('testdir')
sv = import('sv')

rtl = sv.dependency(
  sources: ['rtl/top.sv', 'rtl/alu.sv'],
  include_directories: include_directories('rtl/include'),
  defines: ['SYNTHESIS'],
)

sv.simulate('lint_rtl',
  backend: 'verilator',
  top: 'top',
  deps: [rtl],
  cpp_sources: 'sim/main.cpp'
)

# net = sv.synthesize('synth_rtl',
#   backend: 'yosys',
#   top: 'top',
#   deps: [rtl],
#   output: 'top_netlist.v',
#   install: false,
# )
