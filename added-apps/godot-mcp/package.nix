{ lib, buildNpmPackage, importNpmLock, src, version, makeWrapper, godot }:

# `godot` is the sandboxed launcher (module.nix): every editor,
# project run and headless scene operation this server starts runs inside
# Godot's sandbox, which only reaches projects under ~/Godot.
buildNpmPackage {
  pname = "godot-mcp";
  inherit src version;

  # From the source itself, so that an update needs no second hash.
  npmDeps = importNpmLock { npmRoot = src; };
  npmConfigHook = importNpmLock.npmConfigHook;

  nativeBuildInputs = [ makeWrapper ];

  postInstall = ''
    wrapProgram "$out/bin/godot-mcp" \
      --set GODOT_PATH ${godot}/bin/godot
  '';

  meta = {
    description = "MCP server that launches, runs and edits Godot projects";
    homepage = "https://github.com/Coding-Solo/godot-mcp";
    license = lib.licenses.mit;
    mainProgram = "godot-mcp";
    platforms = lib.platforms.linux;
  };
}
