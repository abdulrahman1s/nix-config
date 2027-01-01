{ anydesk, lib, gdk-pixbuf, librsvg, runCommandCC, libx11, libxext }:

let
  noXshm = runCommandCC "anydesk-no-xshm" {
    buildInputs = [ libx11 libxext ];
  } ''
    mkdir -p "$out/lib"
    $CC -shared -fPIC -Wall -Wextra -Werror ${./anydesk-no-xshm.c} \
      -o "$out/lib/anydesk-no-xshm.so"
  '';
in
anydesk.overrideAttrs (finalAttrs: previousAttrs: {
  # Growing the RPATH and replacing the interpreter in one patchelf call can
  # put .dynamic under an overlapping read-only LOAD segment, crashing ld.so.
  # Grow the RPATH first so the upstream fixup keeps .dynamic writable.
  postFixup = ''
    patchelf --set-rpath "${lib.makeLibraryPath finalAttrs.buildInputs}" "$out/bin/anydesk"
  '' + previousAttrs.postFixup + ''
    # Desktop launchers do not supply Ghostty's GdkPixbuf loader cache.
    # Keep IPC isolation while avoiding Cairo's cross-namespace XShm crashes.
    wrapProgram "$out/bin/anydesk" \
      --set GDK_PIXBUF_MODULE_FILE "${librsvg}/${gdk-pixbuf.binaryDir}/loaders.cache" \
      --prefix LD_PRELOAD : "${noXshm}/lib/anydesk-no-xshm.so"
  '';
})
