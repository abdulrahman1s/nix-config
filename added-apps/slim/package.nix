{ lib
, stdenv
, src, version
, autoPatchelfHook
}:

stdenv.mkDerivation {
  pname = "slim";
  inherit src version;

  sourceRoot = ".";
  nativeBuildInputs = [ autoPatchelfHook ];

  installPhase = ''
    runHook preInstall

    install -Dm755 slim $out/bin/slim

    runHook postInstall
  '';

  meta = {
    description = "Give localhost services clean HTTPS domains";
    homepage = "https://github.com/nilbuild/slim";
    license = lib.licenses.unfreeRedistributable; # PolyForm Shield 1.0.0
    mainProgram = "slim";
    platforms = [ "x86_64-linux" ];
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
