{ lib, rustPlatform }:

# Opens an app or focuses its window, for the keys in config/niri/binds.kdl.
rustPlatform.buildRustPackage {
  pname = "niri-launch-or-focus";
  version = "1.0.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [ ./Cargo.toml ./Cargo.lock ./src ];
  };
  cargoLock.lockFile = ./Cargo.lock;

  meta = {
    description = "Open an app, or focus the window it already has, in niri";
    license = lib.licenses.mit;
    mainProgram = "niri-launch-or-focus";
    platforms = lib.platforms.linux;
  };
}
