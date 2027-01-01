{ lib, stdenv, stdenvNoCC, src, version, autoPatchelfHook, makeWrapper, runCommand
, importNpmLock, nodejs_24, ghidra, openjdk21, coreutils, procps, which, bash }:

let
  # REA's newer Node requirement, independent of the development toolchain.
  nodeRuntime = nodejs_24;
  unpacked = runCommand "rea-agents-${version}-source" { } "mkdir $out; tar -xzf ${src} -C $out --strip-components=1";
in
stdenvNoCC.mkDerivation {
  pname = "rea-agents";
  inherit src version;

  # The release includes compiled JavaScript, and since 6.9.0 its lock file.
  npmDeps = importNpmLock {
    inherit version;
    pname = "rea-agents";
    package = lib.importJSON "${unpacked}/package.json";
    packageLock = lib.importJSON "${unpacked}/npm-shrinkwrap.json";
  };
  npmRebuildFlags = [ "--ignore-scripts" ];
  nativeBuildInputs = [
    nodeRuntime
    importNpmLock.npmConfigHook
    autoPatchelfHook
    makeWrapper
  ];
  buildInputs = [ stdenv.cc.cc.lib ];
  dontBuild = true;
  dontStrip = true;

  postPatch = ''
    # npm would prefer this to the lock that npmConfigHook makes for a build
    # without network. The bundled copies of the dependencies come from there too.
    rm -rf npm-shrinkwrap.json node_modules
    # Both `update` and `--update` reach this bundled command implementation.
    substituteInPlace dist/cli-runtime/Update-*.js \
      --replace-fail 'runUpdate = async (currentVersion, host, output = "human") => {' \
        'runUpdate = async (currentVersion, host, output = "human") => { throw new Error("REA is managed by Nix; update os upgrade rea-agents instead");'
  '';

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/lib/rea-agents" "$out/bin"
    cp -a . "$out/lib/rea-agents/"
    # npm's rewritten lockfiles refer to build-only dependency archives.
    rm -f "$out/lib/rea-agents/package-lock.json" \
      "$out/lib/rea-agents/node_modules/.package-lock.json"
    makeWrapper ${nodeRuntime}/bin/node "$out/bin/rea" \
      --add-flags "$out/lib/rea-agents/scripts/rea.mjs" \
      --prefix PATH : ${lib.makeBinPath [ nodeRuntime openjdk21 coreutils procps which bash ]} \
      --set GHIDRA_INSTALL_DIR ${ghidra}/lib/ghidra \
      --set JAVA_HOME ${openjdk21} \
      --set REA_ANALYSIS_PROVIDER ghidra
    ln -s rea "$out/bin/rea-agents"
    runHook postInstall
  '';

  meta = {
    description = "Reverse engineering CLI and MCP server with the Ghidra provider";
    homepage = "https://github.com/morluto/rea";
    license = lib.licenses.mit;
    mainProgram = "rea";
    platforms = [ "x86_64-linux" "aarch64-linux" ];
    sourceProvenance = [ lib.sourceTypes.binaryBytecode ];
  };
}
