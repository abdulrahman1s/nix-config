# Nixbox (https://github.com/abdulrahman1s/nixbox), the app store of this
# configuration: `os apps` opens the window, `os upgrade <app>` updates from the
# terminal. Runs natively: it writes the checkout, builds with the Nix daemon and
# asks polkit to activate.
#
# Every app is a folder in added-apps/. Nixbox reads app.json (source and
# permissions), package.nix (optional for apps from nixpkgs) and sandbox.nix (what
# its sandbox needs beyond app.json). A module.nix is this configuration's own: what
# the rest of the system has to know about the app.
{ configuration, isMac, lib, username, ... }:

let
  apps = ../added-apps;
  modules = lib.filter builtins.pathExists
    (map (id: apps + "/${id}/module.nix")
      (lib.subtractLists notOnMac (lib.attrNames (builtins.readDir apps))));

  # Made for the PC's hardware or its games. Apps without a release for ARM are left
  # out without being named.
  notOnMac = lib.optionals isMac [
    "linux-rtx-vsr"
    "slim"
    "umu-launcher"
    "umu-launcher-offline"
    "waydroid"
    "wireview-hwmon"
    "wireview-linux"
  ];
in
{
  imports = modules;

  programs.nixbox = {
    enable = true;
    user = username;
    flake = "/home/${username}/system-conf";
    source = ../.;
    inherit configuration;
    addedApps.exclude = notOnMac;
    pins = "versions.json";
    # The PC's home folder is emptied at every boot (system/impermanence.nix).
    impermanence.enable = !isMac;

    # Screen time, resources and permission uses of apps, kept on this computer:
    # the Activity page and `nixbox activity`.
    activity.enable = true;

    system = {
      enable = true;
      branch = "master";
      cache = "https://abdulrahman1s-nix-cache.citizen6775.workers.dev";
      # LOCK_DIGEST_KEY in .github/scripts/nix-cache.py
      cacheDigest = if isMac then "ci/macbook-flake-lock-hash" else "ci/flake-lock-hash";
      cacheWorkflow = if isMac then "build-cache-arm.yml" else "build-cache.yml";
      updateWorkflow = "update-nix-packages.yml";
    } // lib.optionalAttrs (!isMac) {
      # services/idle-update.nix
      prefetched = "/var/lib/idle-update";
      prefetchedSystem = "/nix/var/nix/gcroots/idle-update";
    };
  };
}
