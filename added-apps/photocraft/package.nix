{ lib, stdenv, src, autoPatchelfHook, makeWrapper, version
, libGL, libxkbcommon, wayland, libx11, libxcb, libxcursor, libxi, libxrandr
, vulkan-loader
}:

stdenv.mkDerivation rec {
  pname = "photocraft";
  inherit src version;

  nativeBuildInputs = [ autoPatchelfHook makeWrapper ];
  buildInputs = [
    libGL libxkbcommon wayland libx11 libxcb libxcursor libxi libxrandr
    vulkan-loader stdenv.cc.cc.lib
  ];
  dontBuild = true;
  dontStrip = true;

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/bin" "$out/libexec/photocraft" "$out/share"
    install -m755 bin/photocraft bin/photocraft-cli "$out/libexec/photocraft/"
    cp -r share/. "$out/share/"

    for binary in photocraft photocraft-cli; do
      makeWrapper "$out/libexec/photocraft/$binary" "$out/bin/$binary" \
        --prefix LD_LIBRARY_PATH : "/run/opengl-driver/lib:${lib.makeLibraryPath buildInputs}"
    done
    runHook postInstall
  '';

  meta = {
    description = "Native image editor with layered PSD support";
    homepage = "https://github.com/storytold/photocraft";
    license = with lib.licenses; [ asl20 mit ];
    platforms = [ "x86_64-linux" "aarch64-linux" ];
    mainProgram = "photocraft";
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
