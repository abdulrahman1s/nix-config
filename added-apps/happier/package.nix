{
  lib,
  stdenv,
  src,
  version,
  autoPatchelfHook,
  makeWrapper,
}:

let
  # "x64" or "arm64", as in the names of the prebuilt Node addons.
  cpu = stdenv.hostPlatform.node.arch;
  foreignCpu = if stdenv.hostPlatform.isAarch64 then "x86" else "ARM";
in
stdenv.mkDerivation {
  pname = "happier";
  inherit src version;

  nativeBuildInputs = [
    autoPatchelfHook
    makeWrapper
  ];
  # libstdc++ and libgcc_s for the node-pty and sharp native addons.
  buildInputs = [ stdenv.cc.cc.lib ];

  dontConfigure = true;
  dontBuild = true;
  # Rewriting sharp's libvips-cpp with patchelf corrupts it: Happier then
  # segfaults (SIGSEGV in libvips-cpp's init) whenever it loads sharp,
  # mid-session, and leaves Claude running with dead hooks. The library needs
  # only libstdc++/libgcc_s, which sharp's addon (patched below) loads first,
  # so it is left untouched and every other ELF file is patched explicitly.
  dontAutoPatchelf = true;
  postFixup = ''
    lib="$out/lib/happier"
    addAutoPatchelfSearchPath "$lib/node_modules/@img/sharp-libvips-linux-${cpu}/lib"
    autoPatchelf \
      "$lib/happier" \
      "$lib/node_modules/node-pty" \
      "$lib/node_modules/@homebridge" \
      "$lib/node_modules/@img/sharp-linux-${cpu}" \
      "$lib/tools"
  '';
  # A Bun single-file executable keeps its JavaScript bundle in the `.bun`
  # ELF section; stripping would remove it and leave a bare Bun runtime.
  dontStrip = true;

  installPhase = ''
    runHook preInstall

    # The executable loads package-dist/, node_modules/, scripts/ and tools/
    # from beside itself, so the release directory is kept whole.
    mkdir -p "$out/lib"
    cp -r . "$out/lib/happier"

    # Prebuilt addons for musl and ${foreignCpu} can never load here, and their
    # libraries cannot be resolved by autoPatchelf.
    rm -rf "$out"/lib/happier/node_modules/@img/*linuxmusl*
    find "$out/lib/happier/node_modules/@homebridge/node-pty-prebuilt-multiarch/prebuilds" \
      -mindepth 1 -maxdepth 1 ! -name linux-${cpu} -exec rm -rf {} +

    # Happier stops its hook server while Claude is still exiting, so
    # Claude's SessionEnd hook always finds the port closed and prints
    # "Hook request failed (ECONNREFUSED)". The session is over by then and
    # there is nobody left to notify; stay quiet in that one case.
    substituteInPlace "$out/lib/happier/scripts/session_hook_forwarder.cjs" \
      --replace-fail "reportFailure('Hook request failed', error);" \
        "if (hookEventName === 'SessionEnd' && error?.code === 'ECONNREFUSED') return;
        reportFailure('Hook request failed', error);"

    # Versions are pinned here; the CLI's own update check would only tell
    # the user to reinstall from npm or the curl installer.
    # NODE_NO_WARNINGS hides a url.parse() DeprecationWarning that a bundled
    # dependency prints at the start of every session.
    makeWrapper "$out/lib/happier/happier" "$out/bin/happier" \
      --set-default HAPPIER_CLI_UPDATE_CHECK 0 \
      --set-default NODE_NO_WARNINGS 1

    runHook postInstall
  '';

  meta = {
    description = "Run, watch and steer coding agents from any device";
    homepage = "https://github.com/happier-dev/happier";
    license = lib.licenses.mit;
    mainProgram = "happier";
    platforms = [ "x86_64-linux" "aarch64-linux" ];
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
