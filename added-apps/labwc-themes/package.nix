{ lib, stdenvNoCC, src, version }:

stdenvNoCC.mkDerivation {
  pname = "labwc-themes";
  inherit src version;

  # Upstream's Makefile and meson.build only copy each theme directory into
  # place, so this data-only package copies them itself without a toolchain.
  dontBuild = true;

  installPhase = ''
    runHook preInstall
    install -d "$out/share/themes"
    cp -r lab* "$out/share/themes/"
    runHook postInstall
  '';

  meta = {
    description = "Server-side decoration themes for labwc";
    homepage = "https://github.com/labwc/labwc-themes";
    license = lib.licenses.cc-by-sa-40;
    platforms = lib.platforms.all;
  };
}
