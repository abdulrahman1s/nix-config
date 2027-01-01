{ lib, stdenv, src, version, unzip, autoPatchelfHook }:

stdenv.mkDerivation {
  pname = "intellipawn";
  inherit src version;

  nativeBuildInputs = [ unzip autoPatchelfHook ];
  unpackPhase = ''
    unzip -q "$src"
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 extension/lsp-bin/pawn-lsp $out/bin/pawn-lsp
    install -Dm644 extension/lsp-bin/docs.json $out/bin/docs.json
    install -Dm644 extension/LICENSE.txt $out/share/licenses/intellipawn/LICENSE.txt
    runHook postInstall
  '';

  meta = {
    description = "Pawn language server with variable and include analysis for SA-MP";
    homepage = "https://marketplace.visualstudio.com/items?itemName=ArSaCiAGame.intellipawn";
    license = lib.licenses.mit;
    mainProgram = "pawn-lsp";
    platforms = [ "x86_64-linux" ];
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
