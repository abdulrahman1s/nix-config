# Nixpkgs' package with the pinned release instead of its own.
{ claude-code, pin }:

claude-code.override {
  manifest = {
    inherit (pin) version;
    platforms.linux-x64 = {
      binary = "claude.zst";
      checksum = pin.sha256;
    };
    platforms.linux-arm64 = {
      binary = "claude.zst";
      checksum = pin.hashes.aarch64-linux;
    };
  };
}
