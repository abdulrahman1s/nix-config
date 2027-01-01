# `showAppleGpu package` is the package with the Mac's GPU visible to it: its
# programs load apple-gpu-nvml.c instead of NVIDIA's library. Nothing is
# compiled again. The library is added to the programs themselves, not through
# an environment variable, which every app started by Noctalia would inherit.
{ lib, runCommand, runCommandCC, patchelf }:
let
  library = runCommandCC "apple-gpu-nvml" { } ''
    mkdir -p $out/lib
    $CC -O2 -Wall -Wextra -Werror -fvisibility=hidden -shared -fPIC \
      -Wl,-soname,libnvidia-ml.so.1 ${./apple-gpu-nvml.c} -o $out/lib/libnvidia-ml.so.1
  '';
in
package: program:
runCommand package.name
  {
    nativeBuildInputs = [ patchelf ];
    inherit (package) meta;
  } ''
  cp -r --no-preserve=ownership ${package} $out
  chmod -R u+w $out
  patchelf --add-needed ${library}/lib/libnvidia-ml.so.1 $out/bin/${program}

  # Its files name each other. Both paths have the same length, so that this is
  # safe in programs too.
  old=${package}
  [ ''${#old} = ''${#out} ]
  { grep -rlF "$old" $out || true; } | while read -r file; do
    sed -i "s|$old|$out|g" "$file"
  done
''
