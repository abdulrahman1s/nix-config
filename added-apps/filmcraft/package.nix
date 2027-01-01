{ lib, stdenv, src, autoPatchelfHook, makeWrapper, version, alsa-lib
, libGL, libxkbcommon, wayland, libx11, libxcb, vulkan-loader
}:

stdenv.mkDerivation rec {
  pname = "filmcraft";
  inherit src version;

  nativeBuildInputs = [ autoPatchelfHook makeWrapper ];
  buildInputs = [ alsa-lib libGL libxkbcommon wayland libx11 libxcb vulkan-loader stdenv.cc.cc.lib ];
  dontBuild = true;
  dontStrip = true;

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/bin" "$out/libexec/filmcraft" "$out/share"
    install -m755 bin/filmcraft bin/filmcraft-cli "$out/libexec/filmcraft/"
    cp -r share/. "$out/share/"

    for binary in filmcraft filmcraft-cli; do
      makeWrapper "$out/libexec/filmcraft/$binary" "$out/bin/$binary" \
        --prefix LD_LIBRARY_PATH : "/run/opengl-driver/lib:${lib.makeLibraryPath buildInputs}"
    done
    runHook postInstall
  '';

  meta = {
    description = "Native nonlinear video editor";
    homepage = "https://github.com/storytold/filmcraft";
    license = with lib.licenses; [ asl20 mit ];
    platforms = [ "x86_64-linux" "aarch64-linux" ];
    mainProgram = "filmcraft";
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
