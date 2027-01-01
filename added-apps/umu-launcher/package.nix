{ umu-launcher }:

umu-launcher.override {
  # SteamRT discovers overlays through the FHS environment's Vulkan manifests.
  # Include both architectures for 32-bit games such as San Andreas.
  extraPkgs = p: [ p.mangohud ];
}
