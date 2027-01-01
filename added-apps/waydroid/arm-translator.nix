# Lets Android run apps made for phones only (ARM), which is most games: Google's
# libndk_translation, taken from ChromeOS (R136, board zork) by volunteers. Closed source.
# It runs inside the ARM apps, with their permissions, in Android's sandbox.
#
# To remove it, set armTranslator to null in module.nix.
{ fetchFromGitHub, runCommand }:

let
  source = fetchFromGitHub {
    owner = "supremegamers";
    repo = "vendor_google_proprietary_ndk_translation-prebuilt";
    rev = "68734c52556d3d7a6db34c603dd9276915c29f2f";
    hash = "sha256-hYpCOuyL/XkjONU7KfE6CU+14jbSzp9JBc8NmET6jXw=";
  };
in
# Without init/ and binfmt_misc/, which would register ARM programs with this computer's
# kernel. Apps load their ARM code as libraries and do not need that.
runCommand "ndk-translation-0.2.3" { } ''
  mkdir -p $out/bin $out/etc
  cp -r ${source}/prebuilts/{lib,lib64} $out/
  cp -r ${source}/prebuilts/bin/{arm,arm64} $out/bin/
  cp ${source}/prebuilts/etc/{cpuinfo,ld.config}.arm{,64}.txt $out/etc/
''
