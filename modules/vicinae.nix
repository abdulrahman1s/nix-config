{ isMac, pkgs, lib, username, ... }:

let
  extensionsRepo = pkgs.fetchFromGitHub {
    owner = "vicinaehq";
    repo = "extensions";
    rev = "77e680840be57246023a60b4b3a5898e117bc1aa";
    hash = "sha256-eVWtcqCL+ipCwugK0T9Kk98T1MmWd56X2quMCuuwtTE=";
  };

  mkVicinaeExtension =
    { pname, version ? "0", src, ... }@attrs:
    pkgs.buildNpmPackage (
      (removeAttrs attrs [ "pname" "version" "src" ])
      // {
        inherit pname version src;
        npmDeps = attrs.npmDeps or (pkgs.importNpmLock { npmRoot = src; });
        npmConfigHook = attrs.npmConfigHook or pkgs.importNpmLock.npmConfigHook;
        buildPhase = attrs.buildPhase or "npm run build -- --out=$out";
        dontNpmInstall = attrs.dontNpmInstall or true;
      }
    );

  mkRayCastExtension =
    {
      name,
      lockRoot,
      src ? null,
      rev ? null,
      hash ? null,
      sha256 ? null,
      ...
    }@attrs:
    let
      resolvedSrc =
        if src != null then
          src
        else
          pkgs.fetchFromGitHub
            {
              owner = "raycast";
              repo = "extensions";
              rev =
                if rev != null then
                  rev
                else
                  throw "mkRayCastExtension: `rev` is required when src isn't supplied";
              hash =
                if hash != null then
                  hash
                else if sha256 != null then
                  sha256
                else
                  throw "mkRayCastExtension: `hash` or `sha256` is required";
              sparseCheckout = [ "/extensions/${name}" ];
            }
          + "/extensions/${name}";
    in
    pkgs.buildNpmPackage (
      (removeAttrs attrs [
        "name"
        "lockRoot"
        "src"
        "rev"
        "hash"
        "sha256"
      ])
      // {
        inherit name;
        src = resolvedSrc;
        # Keep lock metadata in the flake so evaluation does not have to realize
        # the fetched extension source before it can calculate this derivation.
        npmDeps = attrs.npmDeps or (pkgs.importNpmLock { npmRoot = lockRoot; });
        npmConfigHook = attrs.npmConfigHook or pkgs.importNpmLock.npmConfigHook;
        installPhase = attrs.installPhase or ''
          runHook preInstall

          pkgName=$(node -p "require('./package.json').name")
          extensionDir="''${XDG_CONFIG_HOME:-$HOME/.config}/raycast/extensions/$pkgName"
          test -d "$extensionDir"
          mkdir -p $out
          cp -r "$extensionDir"/. $out/

          runHook postInstall
        '';
      }
    );

  # Opens a search result at its page, moment or line; the same derivation is
  # on PATH through modules/semantic-search.nix.
  semsearchOpen = pkgs.addedApps.semsearch-open;

  # The Mac has neither the file search nor containers.
  extensions = removeAttrs allExtensions (lib.optionals isMac [ "semantic-search" "podman" ]);

  allExtensions = {
    # Front end of the local semantic file search (modules/semantic-search.nix
    # runs the service it talks to).
    semantic-search = mkVicinaeExtension {
      pname = "vicinae-extension-semantic-search";
      src = ../config/vicinae/extensions/semantic-search;
      postPatch = ''
        substituteInPlace src/open.ts \
          --replace-fail '@semsearchOpen@' '${semsearchOpen}/bin/semsearch-open'
      '';
    };

    stocks = mkVicinaeExtension {
      pname = "vicinae-extension-stocks";
      src = "${extensionsRepo}/extensions/stocks";
    };
    port-killer = mkVicinaeExtension {
      pname = "vicinae-extension-port-killer";
      src = "${extensionsRepo}/extensions/port-killer";
    };

    nix = mkVicinaeExtension {
      pname = "vicinae-extension-nix";
      src = "${extensionsRepo}/extensions/nix";
    };

    podman = mkVicinaeExtension {
      pname = "vicinae-extension-podman";
      src = "${extensionsRepo}/extensions/podman";
    };

    google-search = mkRayCastExtension {
      name = "google-search";
      lockRoot = ../config/vicinae/locks/google-search;
      rev = "870667fc671801a467deb7c4c7fc72992efe3820";
      hash = "sha256-yqY2OliYYHHW7TiCsrbb8qxEHJhY2gRZ90ZlDxHmUng=";
    };

    google-translate = mkRayCastExtension {
      name = "google-translate";
      lockRoot = ../config/vicinae/locks/google-translate;
      rev = "870667fc671801a467deb7c4c7fc72992efe3820";
      hash = "sha256-xTA6Aa+cTmpGu80BokfFaHCGWOLCSWE1SrYhqSOi/Jo=";
    };
  };

  extDir = "/home/${username}/.local/share/vicinae/extensions";

  # Pinned in the Noctalia dock. The packaged vicinae.desktop runs
  # `vicinae server --replace`, which would restart the running server instead
  # of opening the window. Noctalia skips NoDisplay entries when resolving pins,
  # so this one has to stay visible.
  dockEntry = pkgs.makeDesktopItem {
    name = "vicinae-toggle";
    desktopName = "Vicinae Launcher";
    comment = "Open or close the Vicinae launcher";
    exec = "vicinae toggle";
    icon = "vicinae";
    categories = [ "Utility" ];
    startupNotify = false;
  };

  # Second dock pin: same deeplink as the Ctrl+Shift+Space niri bind.
  semanticSearchDockEntry = pkgs.makeDesktopItem {
    name = "vicinae-semantic-search";
    desktopName = "Search Files by Meaning";
    comment = "Open Vicinae semantic file search";
    exec = ''vicinae "vicinae://launch/@local/semantic-search/search?toggle=true"'';
    icon = "${../config/vicinae/extensions/semantic-search/assets/extension_icon.png}";
    categories = [ "Utility" ];
    startupNotify = false;
  };
in
{
  users.users.${username}.packages = [ dockEntry ] ++ lib.optional (!isMac) semanticSearchDockEntry;

  # Niri starts the packaged service after importing its Wayland environment.
  # Recover promptly after crashes instead of leaving the launcher unavailable.
  systemd.user.services.vicinae = {
    overrideStrategy = "asDropin";
    # NixOS generates a unit PATH; retain the profiles used to launch apps.
    path = [
      "/home/${username}/.local"
      "/home/${username}/.nix-profile"
      "/nix/profile"
      "/home/${username}/.local/state/nix/profile"
      "/etc/profiles/per-user/${username}"
      "/nix/var/nix/profiles/default"
      "/run/current-system/sw"
    ];
    serviceConfig = {
      RestartSec = 2;
    };
  };

  # The extension directory persists across boots, so removing its tmpfiles
  # rule alone leaves the old store symlink installed.
  system.userActivationScripts.removePersonalAiVicinaeExtension.text = ''
    extension_link="$HOME/.local/share/vicinae/extensions/personal-ai"
    if [ -L "$extension_link" ]; then
      case "$(readlink "$extension_link")" in
        /nix/store/*-vicinae-extension-personal-ai-*)
          rm -- "$extension_link"
          ;;
      esac
    fi
  '';

  systemd.tmpfiles.rules =
    [
      "d /home/${username}/.local/share/vicinae 0700 ${username} users -"
      "d ${extDir} 0755 ${username} users -"
    ]
    ++ lib.mapAttrsToList (name: drv: "L+ ${extDir}/${name} - - - - ${drv}") extensions;
}
