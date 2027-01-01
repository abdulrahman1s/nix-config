# DesktopMedia.java as a program for Android. What Google provides here is needed only to build it.
{ androidenv, fetchurl, jdk_headless, lib, runCommand }:

let
  version = "36"; # of the interfaces; what is used of them exists since Android 12
  sdk = (androidenv.override { licenseAccepted = true; }).composeAndroidPackages { platformVersions = [ version ]; };
  library = "${lib.head sdk.platforms}/libexec/android-sdk/platforms/android-${version}/android.jar";
  # Translates to Android's kind of program. Alone, because the SDK's copy comes with a compiler and another Java.
  r8 = fetchurl {
    url = "https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.13.19/r8-8.13.19.jar";
    hash = "sha256-dxLtuuanHzWTf/wb1fTCApGe8qXljTw1RAFahoo89Fc=";
  };
in
runCommand "desktop-media.jar" {
  nativeBuildInputs = [ jdk_headless ];
  allowedReferences = [ ];
} ''
  mkdir classes
  cp ${./DesktopMedia.java} DesktopMedia.java
  javac --release 11 -cp ${library} -d classes DesktopMedia.java
  java -cp ${r8} com.android.tools.r8.D8 --release --min-api 33 --lib ${library} --output media.jar classes/*.class
  cp media.jar $out
''
