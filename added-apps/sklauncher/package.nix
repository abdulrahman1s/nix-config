{ lib, appimageTools, src, version }:

let
  pname = "sklauncher";
  contents = appimageTools.extract {
    inherit pname version src;
    postExtract = ''
      # The upstream AppRun silently adds --no-sandbox when its nested
      # user-namespace probe fails inside NixPak. Keep Electron sandboxing on.
      substituteInPlace "$out/AppRun" \
        --replace-fail 'NO_SANDBOX=(--no-sandbox)' 'NO_SANDBOX=()'
    '';
  };
in
appimageTools.wrapAppImage {
  inherit pname version src contents;
  meta = {
    description = "Minecraft launcher with instance and modpack management";
    homepage = "https://skmedix.pl";
    license = lib.licenses.unfree;
    platforms = [ "x86_64-linux" ];
    mainProgram = pname;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
