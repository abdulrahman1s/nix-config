{ lib, runCommand, makeWrapper, python3, at-spi2-core, gobject-introspection }:

# `a11y`: drive native apps through the AT-SPI accessibility tree. The
# computer-use agent skill uses it to press buttons and fill fields, since this
# desktop has no pointer tool. Needs services.gnome.at-spi2-core (the a11y bus).
let
  python = python3.withPackages (ps: [ ps.pygobject3 ]);
in
runCommand "a11y"
{
  nativeBuildInputs = [ makeWrapper ];
  meta = {
    description = "Read and operate desktop apps through the AT-SPI accessibility tree";
    license = lib.licenses.mit;
    mainProgram = "a11y";
    platforms = lib.platforms.linux;
  };
} ''
  install -Dm644 ${./a11y.py} $out/lib/a11y.py
  makeWrapper ${python}/bin/python3 $out/bin/a11y \
    --add-flags "-I $out/lib/a11y.py" \
    --prefix GI_TYPELIB_PATH : ${at-spi2-core}/lib/girepository-1.0:${gobject-introspection}/lib/girepository-1.0
''
