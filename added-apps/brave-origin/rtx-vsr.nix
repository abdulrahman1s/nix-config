# How Brave reaches Linux RTX VSR: a native messaging host, and its manifest.
{ pkgs }:

let
  rtxVsr = pkgs.addedApps.linux-rtx-vsr;
  vsrHost = pkgs.writeShellScript "linux-rtx-vsr-native-host" ''
    # CUDA's default ~/.nv cache is ephemeral inside the browser sandbox.
    export CUDA_CACHE_PATH="$HOME/.cache/nvidia/ComputeCache"
    ${pkgs.coreutils}/bin/mkdir -p "$CUDA_CACHE_PATH"
    exec ${rtxVsr}/bin/linux-rtx-vsr native-host "$@"
  '';
  vsrManifestName = "io.github.abdulrahman1s.linux_rtx_vsr.json";
  vsrManifest = pkgs.writeText vsrManifestName (builtins.toJSON {
    name = "io.github.abdulrahman1s.linux_rtx_vsr";
    description = "Linux RTX VSR native integration";
    path = toString vsrHost;
    type = "stdio";
    allowed_origins = [ "chrome-extension://pdobgdmlfcnimbnndkchfocncchfoadm/" ];
  });
in
{
  inherit vsrManifest vsrManifestName;
  extension = "${rtxVsr}/share/linux-rtx-vsr/extension";
}
