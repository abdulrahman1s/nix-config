# What Brave finds in /etc: its extensions, and the native host of one of them.
{ config, lib, pkgs, username, ... }:

let
  vsr = import ./rtx-vsr.nix { inherit pkgs; };
  warpHosts = config.services.cloudflare-warp-proxy.braveHosts;
  warpVersion = (builtins.fromJSON (builtins.readFile ../../config/brave-warp-extension/manifest.json)).version;

  warpBackground = pkgs.writeText "background.js" (
    builtins.replaceStrings
      [ "@WARP_HOSTS@" ]
      [ (builtins.toJSON warpHosts) ]
      (builtins.readFile ../../config/brave-warp-extension/background.js.in)
  );
  warpBuildInfo = pkgs.writeText "build.js" ''
    globalThis.warpBuild = ${builtins.toJSON { version = warpVersion; hosts = warpHosts; }};
  '';
  warpExtension = pkgs.runCommandLocal "brave-warp-extension"
    { nativeBuildInputs = [ pkgs.librsvg ]; } ''
    mkdir -p "$out"
    cp ${../../config/brave-warp-extension/manifest.json} "$out/manifest.json"
    cp ${warpBackground} "$out/background.js"
    cp ${warpBuildInfo} "$out/build.js"
    cp ${../../config/brave-warp-extension/popup.html} "$out/popup.html"
    cp ${../../config/brave-warp-extension/popup.css} "$out/popup.css"
    cp ${../../config/brave-warp-extension/popup.js} "$out/popup.js"
    for size in 16 32 48 128; do
      rsvg-convert -w "$size" -h "$size" \
        ${../../config/brave-warp-extension/icon.svg} -o "$out/icon-$size.png"
    done
  '';

  instantSites = pkgs.runCommandLocal "brave-instant-sites"
    { nativeBuildInputs = [ pkgs.jq pkgs.librsvg ]; } ''
    cp -r ${../../config/brave-instant-sites} "$out"
    chmod -R u+w "$out"
    cd "$out"
    for size in 16 32 48 128; do
      rsvg-convert -w "$size" -h "$size" icon.svg -o "icon-$size.png"
    done
    rm icon.svg

    # Brave keeps running the stored copy of a background script whose path is
    # unchanged, even with a new version: name it by the extension's content.
    hash=$(cat * | sha256sum | cut -c1-12)
    mv background.js "background-$hash.js"
    jq --arg script "background-$hash.js" --arg version "1.0.$((16#''${hash:0:4}))" \
      '.background.service_worker = $script | .version = $version' manifest.json > manifest.new
    mv manifest.new manifest.json
  '';
in
{
  imports = [ ./covers.nix ./pause.nix ];

  environment.etc."brave-warp-extension".source = warpExtension;
  environment.etc."brave-instant-sites".source = instantSites;
  # Gives Kammil the text around the field: it cannot look into this browser.
  environment.etc."kammil-browser".source = "${config.services.kammil.package}/share/kammil/browser";
  # RTX video needs the PC's NVIDIA card.
  environment.etc."linux-rtx-vsr/extension" = lib.mkIf pkgs.stdenv.hostPlatform.isx86_64 {
    source = vsr.extension;
  };
  environment.etc."linux-rtx-vsr/native-messaging-hosts/${vsr.vsrManifestName}" = lib.mkIf pkgs.stdenv.hostPlatform.isx86_64 {
    source = vsr.vsrManifest;
  };

  # Starts Brave without a window at login; opening one then takes a fraction of
  # a full start. It ends with "Exit" in Brave's menu, as closing windows does not.
  systemd.user.services.brave-ready = {
    description = "Keep Brave ready in the background";
    unitConfig.ConditionUser = username;
    wantedBy = [ "niri.service" ];
    partOf = [ "niri.service" ];
    # The sandbox takes over the session's sockets when it starts: without
    # these Brave would have no sound or file dialogs until its next start.
    wants = [ "xdg-document-portal.service" ];
    after = [
      "niri.service"
      "pipewire.socket"
      "pipewire-pulse.socket"
      "xdg-document-portal.service"
    ];
    enableDefaultPath = false; # the session's PATH
    # A rebuild must not close the running browser.
    restartIfChanged = false;
    stopIfChanged = false;
    serviceConfig = {
      # Not a store path, which would tie the login to one version.
      ExecStart = "/run/current-system/sw/bin/brave --no-startup-window";
      Slice = "session.slice"; # with the essential apps (system/essential-apps.nix)
    };
  };

  xdg.mime.defaultApplications = {
    "text/html" = "com.sandboxed.brave.desktop";
    "application/xhtml+xml" = "com.sandboxed.brave.desktop";
    "x-scheme-handler/http" = "com.sandboxed.brave.desktop";
    "x-scheme-handler/https" = "com.sandboxed.brave.desktop";
    "x-scheme-handler/about" = "com.sandboxed.brave.desktop";
    "x-scheme-handler/unknown" = "com.sandboxed.brave.desktop";
  };
}
