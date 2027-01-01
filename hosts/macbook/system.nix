# The MacBook Pro (14 inch, M4 Pro) with Aurora Silicon NixOS. Only Apple's hardware
# and the Mac's own settings are here; the rest is shared with the PC.
{ inputs, userArgs }:

let
  inherit (inputs) aurora;
  stock = aurora.inputs.nixpkgs.legacyPackages.aarch64-linux;
in
aurora.inputs.nixpkgs.lib.nixosSystem {
  system = "aarch64-linux";
  specialArgs = { inherit inputs; } // removeAttrs userArgs [ "lanAddress" "lanInterface" ] // {
    hostname = "macbook";
    configuration = "macbook";
    isMac = true;
  };
  modules = [
    aurora.inputs.apple-silicon.nixosModules.default
    aurora.nixosModules.default
    aurora.nixosModules.image
    aurora.nixosModules.installed
    {
      nixpkgs.overlays = [
        aurora.inputs.apple-silicon.overlays.default
        aurora.overlays.default
        # Some packages draw with Mesa in the tests of their build. With Aurora's Mesa there,
        # Blender and what it needs would not be in the NixOS cache and compile here.
        (_: prev: { mesa = prev.mesa // { inherit (stock.mesa) llvmpipeHook; }; })
      ];
    }
    inputs.agenix.nixosModules.default
    inputs.qsh.nixosModules.default
    inputs.steam-cleaner.nixosModules.default
    inputs.github-fs.nixosModules.default
    inputs.nixbox.nixosModules.default
    inputs.kammil.nixosModules.default
    inputs.iclip.nixosModules.default
    inputs.task-window.nixosModules.default
    inputs.linux-snitch.nixosModules.default
    inputs.linux-island.nixosModules.default
    inputs.hjem.nixosModules.default
    ./default.nix
  ];
}
