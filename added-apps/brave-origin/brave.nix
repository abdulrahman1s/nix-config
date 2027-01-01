# The launcher and sandbox that Brave (sandbox.nix) and Brave Agent
# (../brave-agent) share, as arguments for the sandbox.
{ pkgs, presets }:

{ name
, configDir ? "BraveSoftware/Brave-Origin-Nightly"
, extraBraveArgs ? [ ]
, integrations ? true # RTX video and the WARP extension
, policy ? null # managed policy file
}:

let
  inherit (pkgs) lib;
  inherit (import ./rtx-vsr.nix { inherit pkgs; }) vsrManifest vsrManifestName;
  braveOrigin = pkgs.addedApps.brave-origin;

  # The PC has an NVIDIA card; the ARM computer does not.
  nvidia = pkgs.stdenv.hostPlatform.isx86_64;
  vsr = integrations && nvidia; # RTX video

  # WaylandUnscaledTouchpadScrolling: otherwise the MacBook's touchpad scrolls in steps
  # twelve times as large as the movement. With it, pages follow the fingers as GTK apps do.
  chromiumWaylandArgs = [
    "--enable-features=UseOzonePlatform,WaylandWindowDecorations${lib.optionalString nvidia ",VaapiVideoDecoder,VaapiVideoEncoder,VaapiIgnoreDriverChecks,AcceleratedVideoDecodeLinuxGL,AcceleratedVideoEncoder,VaapiOnNvidiaGPUs"}${lib.optionalString (!nvidia) ",WaylandUnscaledTouchpadScrolling"}"
    "--ozone-platform-hint=auto"
  ] ++ lib.optionals nvidia [
    # Keep NVIDIA's accelerated video path available to the browser.
    "--use-gl=angle"
    "--use-angle=gl"
  ] ++ [
    # Retain the package wrapper's disabled features when adding Vulkan.
    "--disable-features=OutdatedBuildDetector,UseChromeOSDirectVideoDecoder,Vulkan"
    "--ignore-gpu-blocklist"
    "--enable-gpu-rasterization"
    "--enable-zero-copy"
  ];

  # Keep the profile path stable; TMPDIR is a short bind of its shared
  # singleton directory so separate launches can reach the same socket.
  wrappedBrave = pkgs.writeShellScriptBin name ''
    ${pkgs.coreutils}/bin/mkdir -p "$TMPDIR"
    ${lib.optionalString (integrations && nvidia) ''
      export LIBVA_DRIVER_NAME=nvidia
    ''}
    exec ${braveOrigin}/bin/brave-origin \
      --user-data-dir="$HOME/.config/${configDir}" \
      ${lib.escapeShellArgs (
        lib.optionals (builtins.elem "wayland" presets) chromiumWaylandArgs
        ++ extraBraveArgs
      )} \
      "$@"
  '';

  bravePackage = pkgs.symlinkJoin {
    name = "brave-wrapped-${name}";
    paths = [ wrappedBrave ];
    postBuild = ''
      ln -s ${braveOrigin}/share $out/share
    '';
  };
in
{
  inherit name configDir;
  package = bravePackage;
  binPath = "bin/${name}";
  wmClass = "brave-origin";
  homeBinds.rw = lib.optionals vsr [
    "/.config/linux-rtx-vsr"
    "/.local/state/linux-rtx-vsr"
    "/.local/share/linux-rtx-vsr"
  ] ++ [
    "/.pki/nssdb"
    # Chromium puts the HTTP disk cache under ~/.cache/<configDir>, NOT in
    # the user-data-dir. Without binding it through, the cache writes to the
    # sandbox's ephemeral root and is lost on every browser exit.
    "/.cache/BraveSoftware"
    # Reuse the persisted fontconfig index instead of rescanning fonts
    # inside each short-lived browser sandbox.
    "/.cache/fontconfig"
  ];
  extraPackages = [
    pkgs.cosmic-files
    pkgs.brotab
  ];

  # Unix socket paths must fit in 107 bytes. Keep the shared directory
  # outside /tmp: nixpak mounts its private /tmp after the bind mounts,
  # which would hide the singleton socket from subsequent launches.
  extraPerms =
    { sloth, ... }:
    {
      bubblewrap.env.TMPDIR = "/run/${name}-singleton";
      bubblewrap.bind.rw = [
        [
          (sloth.mkdir (sloth.concat' sloth.homeDir "/.config/${configDir}/.singleton-tmp"))
          "/run/${name}-singleton"
        ]
      ] ++ lib.optionals (integrations && nvidia) [
        # Create the persisted cache before binding, including on first launch.
        (sloth.mkdir (sloth.concat' sloth.homeDir "/.cache/nvidia/ComputeCache"))
      ];
      bubblewrap.bind.ro = lib.optionals (policy != null) [
        [ (toString policy) "/etc/brave/policies/managed/sandbox.json" ]
      ] ++ lib.optionals integrations [
        "/etc/brave-warp-extension"
        "/etc/brave-instant-sites"
        "/etc/kammil-browser"
      ] ++ lib.optionals vsr [
        "/etc/linux-rtx-vsr/extension"
        # Origin searches its compiled default profile for native hosts,
        # even with --user-data-dir. Bind the actual store file: the /etc
        # registry contains symlinks through /etc/static, absent in nixpak.
        [
          (toString vsrManifest)
          (sloth.concat' sloth.homeDir "/.config/BraveSoftware/Brave-Origin/NativeMessagingHosts/${vsrManifestName}")
        ]
      ];
    };
}
