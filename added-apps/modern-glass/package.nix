{ lib, mpvScripts, src, version, coreutils, ffmpeg }:

mpvScripts.buildLua (finalAttrs: {
  pname = "modern-glass";
  inherit src version;

  scriptPath = "modernz.lua";
  extraScriptsToCopy = [ "thumbz.lua" ];
  postInstall = ''
    install -Dm644 fonts/Inter-Medium.ttf "$out/share/fonts/truetype/Inter-Medium.ttf"
    install -Dm644 fonts/Inter-SemiBold.ttf "$out/share/fonts/truetype/Inter-SemiBold.ttf"
  '';

  passthru = {
    extraScriptsToLoad = [ "thumbz.lua" ];
    fontDirectories = [ "${finalAttrs.finalPackage}/share/fonts" ];
    extraWrapperArgs = [
      "--prefix" "PATH" ":" (lib.makeBinPath [ coreutils ffmpeg ])
      # ModernGlass adjusts subtitle placement; restoring sub-pos conflicts with it.
      "--add-flags" "--osc=no --video-sync=display-resample --watch-later-options-remove=sub-pos"
    ];
  };

  meta = {
    description = "Glass-style mpv controls with menus and thumbnail previews";
    homepage = "https://github.com/Demetter/ModernGlass";
    license = with lib.licenses; [ lgpl21Plus ofl mit asl20 ];
    platforms = lib.platforms.all;
  };
})
