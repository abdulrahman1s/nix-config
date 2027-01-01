{ lib, rustPlatform, src, version, makeWrapper, rust-analyzer }:

rustPlatform.buildRustPackage {
  pname = "rust-analyzer-mcp";
  inherit src version;

  # From the release itself, so that an update needs no second hash.
  cargoLock.lockFile = "${src}/Cargo.lock";

  nativeBuildInputs = [ makeWrapper ];

  # The test suite drives a live rust-analyzer over Cargo projects, which needs
  # crates.io access the build sandbox does not have.
  doCheck = false;

  # The rustup toolchain in ~/.cargo provides cargo/rustc for the analysed
  # projects but has no rust-analyzer component; its rust-analyzer proxy only
  # errors. Put nixpkgs' rust-analyzer ahead of it.
  postInstall = ''
    wrapProgram "$out/bin/rust-analyzer-mcp" \
      --run 'export PATH="$HOME/.cargo/bin:$PATH"' \
      --prefix PATH : ${lib.makeBinPath [ rust-analyzer ]}
  '';

  meta = {
    description = "MCP server exposing rust-analyzer to AI agents";
    homepage = "https://github.com/zeenix/rust-analyzer-mcp";
    license = lib.licenses.mit;
    mainProgram = "rust-analyzer-mcp";
    platforms = lib.platforms.linux;
  };
}
