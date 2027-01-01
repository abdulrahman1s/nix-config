# Stremio Web in a browser window, with its streaming server beside it. `src` and
# `version` are of the service package, which holds that server. Only files that
# run on any processor are taken from it, so ARM uses the amd64 package too.
{ pkgs, src, version }:

let
  braveOrigin = pkgs.addedApps.brave-origin;

  # Use Stremio's official prebuilt service package, but keep only the web
  # streaming server and artwork. The Rust tray application is unnecessary for
  # this web-only launcher and would otherwise need to be compiled by nixpkgs.
  stremioServiceAssets = pkgs.stdenvNoCC.mkDerivation {
    pname = "stremio-web-service-assets";
    inherit src version;

    nativeBuildInputs = [ pkgs.dpkg ];

    unpackPhase = ''
      runHook preUnpack
      dpkg-deb -x "$src" source
      runHook postUnpack
    '';

    dontBuild = true;

    installPhase = ''
      runHook preInstall

      install -Dm644 source/usr/share/stremio-service/server.js \
        "$out/share/stremio-service/server.js"
      install -Dm644 source/usr/share/icons/hicolor/scalable/apps/com.stremio.service.svg \
        "$out/share/icons/hicolor/scalable/apps/stremio.svg"
      install -Dm644 source/usr/share/licenses/stremio-service/LICENSE.md \
        "$out/share/licenses/stremio-service/LICENSE.md"

      runHook postInstall
    '';

    meta = {
      description = "Official Stremio streaming-server assets for Stremio Web";
      homepage = "https://github.com/Stremio/stremio-service";
      license = with pkgs.lib.licenses; [ gpl2Only unfree ];
      platforms = [ "x86_64-linux" "aarch64-linux" ];
      sourceProvenance = with pkgs.lib.sourceTypes; [ binaryNativeCode ];
    };
  };

  # Stremio Web has no setting for default addons, and the app's profile is
  # emptied at every boot. This extension installs them through Stremio's own
  # core, once per account and profile, so one removed in Stremio stays removed
  # for as long as the profile lives. The interface zoom is set the same way, so
  # it can still be changed in Stremio's settings. It also keeps promotions from opening over
  # the start page.
  # The addons' links hold a key, so the launcher adds them to its own copy of
  # the extension (`os secret edit stremio-addons`, one link per line). sandbox.nix names the
  # file in $STREMIO_ADDONS.
  defaultZoom = 150; # percent, one of the steps in Stremio's settings

  # Modern Glass, made for the Stremio Enhanced app. Only its stylesheet: its
  # plugins are separate programs, and one downloads code while running.
  glassTheme = pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/Fxy6969/Stremio-Glass-Theme/ffaa5573b1133365f985dce5513f8a88aed3818c/themes/liquid-glass.theme.css";
    hash = "sha256-ljzn6xASLAnWiUrfCvBdRO0aiY+gN92A0ILtAuprXvA=";
  };
  # What the theme leaves to its plugins: the menu belongs in the top bar, and
  # pages have to start below it.
  glassThemeFixes = pkgs.writeText "glass-theme-fixes.css" ''
    /* Holiday decorations: they shine through the glass. */
    html[data-seasonal] [class*="nav-bar-container"]::before,
    html[data-seasonal] [class*="nav-bar-container"]::after,
    html[data-seasonal] [class*="intro-container"]::before,
    html[data-seasonal] [class*="intro-container"]::after {
      display: none !important;
    }
    html[data-seasonal] [class*="settings-content"] {
      background-image: none !important;
    }
    html[data-seasonal] [class*="logo-container"] img {
      content: normal !important;
    }

    /* Top bar: pages scroll under it, so it fades them out. */
    [class*="main-nav-bars-container"] {
      container-type: inline-size;
    }
    [class*="main-nav-bars-container"] > [class*="horizontal-nav-bar"] {
      background: linear-gradient(rgba(20, 20, 20, 0.95) 45%, transparent) !important;
    }
    [class*="nav-content-container"] > [class*="board-content"],
    [class*="settings-content"] > [class*="pane-"] {
      padding-top: 5.5rem !important;
    }

    /* Menu: one glass capsule in the middle of the top bar. */
    #app [class*="main-nav-bars-container"] > nav[class*="vertical-nav-bar-container"] {
      position: absolute !important;
      top: 1rem !important;
      right: auto !important;
      bottom: auto !important;
      left: 50% !important;
      transform: translateX(-50%) !important;
      z-index: 2 !important;
      box-sizing: border-box !important;
      width: max-content !important;
      height: 3.5rem !important;
      padding: 0.35rem !important;
      gap: 0.25rem !important;
      justify-content: center !important;
      overflow: hidden !important;
      border: 1px solid rgba(255, 255, 255, 0.12) !important;
      border-radius: 999px !important;
      background: rgba(45, 45, 48, 0.55) !important;
      backdrop-filter: blur(20px) saturate(180%) !important;
      box-shadow: 0 8px 32px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.1) !important;
    }
    #app nav[class*="vertical-nav-bar-container"]::before {
      display: none !important;
    }
    #app nav[class*="vertical-nav-bar-container"] > a[class*="nav-tab-button"] {
      display: flex !important;
      flex: none !important;
      flex-direction: row !important;
      align-items: center !important;
      justify-content: center !important;
      gap: 0.6rem !important;
      box-sizing: border-box !important;
      width: auto !important;
      min-width: 3.2rem !important;
      height: 100% !important;
      min-height: 0 !important;
      margin: 0 !important;
      padding: 0 0.85rem !important;
      border: none !important;
      border-radius: 999px !important;
      background: transparent !important;
      box-shadow: none !important;
      backdrop-filter: none !important;
      transform: none !important;
      transition: background-color 0.15s ease-out !important;
    }
    #app nav[class*="vertical-nav-bar-container"] > a[class*="nav-tab-button"]:hover {
      background: rgba(255, 255, 255, 0.1) !important;
    }
    #app nav[class*="vertical-nav-bar-container"] > a[class*="nav-tab-button"].selected {
      background: rgba(255, 255, 255, 0.18) !important;
    }
    #app nav[class*="vertical-nav-bar-container"] > a > svg {
      width: 1.5rem !important;
      height: 1.5rem !important;
      margin: 0 !important;
      color: #fff !important;
      opacity: 0.6 !important;
    }
    #app nav[class*="vertical-nav-bar-container"] > a:hover > svg,
    #app nav[class*="vertical-nav-bar-container"] > a.selected > svg {
      opacity: 1 !important;
    }
    /* The other pages' names are in their tooltips. */
    #app nav[class*="vertical-nav-bar-container"] > a > div {
      display: none !important;
    }
    #app nav[class*="vertical-nav-bar-container"] > a.selected > div {
      display: block !important;
      padding: 0 !important;
      color: #fff !important;
      font-size: 1rem !important;
      opacity: 1 !important;
    }

    /* Search: beside the profile button instead of over the posters. */
    #app nav[class*="horizontal-nav-bar-container"] > [class*="search-bar"] {
      position: absolute !important;
      top: 1.25rem !important;
      right: 11.5rem !important;
      bottom: auto !important;
      left: auto !important;
      transform: none !important;
      box-sizing: border-box !important;
      min-width: 3rem !important;
      height: 3rem !important;
      background: rgba(45, 45, 48, 0.9) !important;
    }

    #app nav[class*="horizontal-nav-bar-container"] > [class*="search-bar"]:is(:hover, :focus-within) {
      width: min(17rem, 50cqw - 25rem) !important;
    }

    /* No room for both: the menu gives way while the search box is open. */
    @container (max-width: 75rem) {
      #app [class*="main-nav-bars-container"] > nav[class*="vertical-nav-bar-container"] {
        left: 5.5rem !important;
        transform: none !important;
        transition: opacity 0.15s ease-out !important;
      }
      #app nav[class*="vertical-nav-bar-container"] > a.selected > div {
        display: none !important;
      }
      #app nav[class*="horizontal-nav-bar-container"] > [class*="search-bar"]:is(:hover, :focus-within) {
        width: 17rem !important;
      }
      #app nav[class*="horizontal-nav-bar-container"]:has(> [class*="search-bar"]:is(:hover, :focus-within)) ~ nav[class*="vertical-nav-bar-container"] {
        opacity: 0 !important;
        pointer-events: none !important;
      }
    }
    /* Stremio's own narrow layout keeps a strip free at the bottom. */
    @container (max-width: 640px) {
      #app [class*="main-nav-bars-container"] > nav[class*="vertical-nav-bar-container"] {
        top: auto !important;
        bottom: 1.25rem !important;
        left: 50% !important;
        transform: translateX(-50%) !important;
      }
      #app nav[class*="horizontal-nav-bar-container"]:has(> [class*="search-bar"]:is(:hover, :focus-within)) ~ nav[class*="vertical-nav-bar-container"] {
        opacity: 1 !important;
        pointer-events: auto !important;
      }
      #app nav[class*="horizontal-nav-bar-container"] > [class*="search-bar"] {
        right: 8rem !important;
      }
    }

    /* Discover's side panel starts below the bar instead of behind its buttons. */
    #app [class*="discover-content"] > [class*="meta-preview"] {
      margin-top: 5.5rem !important;
    }

    /* Menus open over posters, so their text needs a dark background. */
    #app [class*="menu-container"][class*="menu-direction"] {
      border-radius: 1rem !important;
      background: rgba(28, 28, 30, 0.96) !important;
      box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5) !important;
    }

    /* The theme lets posters grow, so a row with one or two (Continue watching)
       showed them huge. Keep the size they have in a full row. */
    #app [class*="meta-row-container"] [class*="meta-items-container"] > [class*="poster-shape-poster"] {
      flex: 0 0 250px !important;
    }
  '';

  stremioExtension = let
    manifest = pkgs.writeText "manifest.json" (builtins.toJSON {
      manifest_version = 3;
      name = "Stremio defaults";
      version = "1.0";
      content_scripts = [{
        matches = [ "https://web.stremio.com/*" ];
        js = [ "defaults.js" "theme.js" ];
        run_at = "document_start";
        world = "MAIN"; # window.core belongs to the page
      }];
    });
    script = pkgs.writeText "defaults.js" ''
      (() => {
        const urls = defaultAddons; // from the launcher
        const zoom = ${toString defaultZoom};
        let running = Promise.resolve();

        async function setZoom() {
          const { profile } = await window.core.getState("ctx");
          const key = "defaultZoom:" + (profile.auth ? profile.auth.user._id : "guest");
          if (localStorage.getItem(key)) return;
          // 100 is Stremio's own default; anything else was chosen by hand.
          if (profile.settings.interfaceScale === 100) {
            await window.core.dispatch({
              action: "Ctx",
              args: { action: "UpdateSettings", args: { ...profile.settings, interfaceScale: zoom } },
            });
          }
          localStorage.setItem(key, "1");
        }

        async function install(pulled) {
          const { profile } = await window.core.getState("ctx");
          // An account's own list has to arrive first: installing sends the
          // whole list back and would replace it.
          if (profile.auth && !pulled) return;
          const user = profile.auth ? profile.auth.user._id : "guest";
          for (const url of urls) {
            const key = "defaultAddon:" + user + ":" + url;
            if (localStorage.getItem(key)) continue;
            const response = await fetch(url);
            if (!response.ok) throw new Error(url + " answered " + response.status);
            const manifest = await response.json();
            // The same addon from an earlier default link.
            for (const addon of profile.addons) {
              if (addon.manifest.id === manifest.id && !urls.includes(addon.transportUrl)
                && localStorage.getItem("defaultAddon:" + user + ":" + addon.transportUrl)) {
                await window.core.dispatch({
                  action: "Ctx",
                  args: { action: "UninstallAddon", args: addon },
                });
              }
            }
            await window.core.dispatch({
              action: "Ctx",
              args: {
                action: "InstallAddon",
                args: { manifest, transportUrl: url, flags: { official: false, protected: false } },
              },
            });
            localStorage.setItem(key, "1");
          }
        }

        function run(pulled) {
          running = running.then(setZoom).catch((error) => {
            console.error("The default zoom was not set", error);
          }).then(() => install(pulled)).catch((error) => {
            console.error("Default addons were not installed", error);
          });
        }

        function start() {
          const onCoreEvent = window.onCoreEvent;
          window.onCoreEvent = (message) => {
            const event = message && message.name === "CoreEvent" && message.args;
            if (event && event.event === "AddonsPulledFromAPI") run(true);
            return onCoreEvent(message);
          };
          run(false);
        }

        // The page sets window.core once, right before it draws anything.
        let core;
        Object.defineProperty(window, "core", {
          configurable: true,
          get: () => core,
          set(value) {
            core = value;
            const dispatch = core.dispatch;
            core.dispatch = (action, ...rest) => {
              // Only fetches Stremio's current promotion (popup and banner).
              if (action?.args?.action === "GetEvents") return Promise.resolve();
              return dispatch(action, ...rest);
            };
            queueMicrotask(start); // window.onCoreEvent is set right after
          },
        });
      })();
    '';
  in
  # Copies, because Chromium ignores scripts that are links out of the folder.
  pkgs.runCommandLocal "stremio-defaults" { nativeBuildInputs = [ pkgs.jq ]; } ''
    install -Dm644 ${manifest} "$out/manifest.json"
    install -Dm644 ${script} "$out/defaults.js"
    # Added after the page's own styles, which the theme has to override.
    cat ${glassTheme} ${glassThemeFixes} | jq -Rsr '"document.addEventListener(\"DOMContentLoaded\", () => {
      const style = document.createElement(\"style\");
      style.textContent = \(@json);
      document.head.append(style);
    });"' > "$out/theme.js"
  '';

  # TorBox's download servers. The direct route to many of them times out, which
  # Stremio shows as "Video is not supported"; through WARP they answer.
  warpSuffixes = [ ".tb-cdn.st" ];
  warpPort = "40000"; # services/cloudflare.nix
  proxyPort = "40001"; # inside the sandbox only
  proxyPac = "data:application/x-ns-proxy-autoconfig;base64," + "$(base64 -w0 ${pkgs.writeText "stremio.pac" ''
    function FindProxyForURL(url, host) {
      return ${builtins.toJSON warpSuffixes}.some((suffix) => host.endsWith(suffix))
        ? "PROXY 127.0.0.1:${proxyPort}" : "DIRECT";
    }
  ''})";

  stremioLauncher = pkgs.writeShellApplication {
    name = "stremio";
    runtimeInputs = with pkgs; [
      coreutils
      curl
      jq
      nodejs
      procps
    ];
    text = ''
      config_dir="$HOME/.config/stremio-web"
      cache_dir="$HOME/.cache/stremio-web"
      local_state="$config_dir/Local State"
      server_pid=""
      proxy_pid=""

      mkdir -p "$config_dir" "$cache_dir" "$HOME/.stremio-server" "$HOME/Downloads"

      # Brave Origin's startup gate is independent of Chromium's first-run
      # switches. Accept Linux's free tier in this dedicated app profile so the
      # gate cannot replace Stremio on every launch.
      if ! jq --exit-status \
        '.brave.origin.free_tier_accepted == true or .brave.origin.purchase_validated == true' \
        "$local_state" >/dev/null 2>&1; then
        local_state_tmp=$(mktemp "$config_dir/.local-state.XXXXXX")
        if [ -s "$local_state" ]; then
          jq '.brave.origin.free_tier_accepted = true' \
            "$local_state" > "$local_state_tmp"
        else
          jq --null-input \
            '{ brave: { origin: { free_tier_accepted: true } } }' \
            > "$local_state_tmp"
        fi
        mv "$local_state_tmp" "$local_state"
      fi

      cleanup() {
        if [ -n "$server_pid" ] && kill -0 "$server_pid" 2>/dev/null; then
          kill "$server_pid" 2>/dev/null || true
          wait "$server_pid" 2>/dev/null || true
        fi
        if [ -n "$proxy_pid" ]; then
          kill "$proxy_pid" 2>/dev/null || true
        fi
      }
      trap cleanup EXIT HUP INT TERM

      # Reuse an already-running server when a second launcher window opens.
      if ! curl --silent --output /dev/null --connect-timeout 0.2 --max-time 0.5 \
        http://127.0.0.1:11470/; then
        export FFMPEG_BIN=${pkgs.jellyfin-ffmpeg}/bin/ffmpeg
        export FFPROBE_BIN=${pkgs.jellyfin-ffmpeg}/bin/ffprobe
        export NODE_ENV=production
        export NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt

        node ${./proxy.js} ${proxyPort} ${warpPort} ${toString warpSuffixes} &
        proxy_pid=$!

        # ffmpeg reads only http_proxy; the server's own requests follow the proxy
        # only with NODE_USE_ENV_PROXY.
        http_proxy=http://127.0.0.1:${proxyPort} \
        https_proxy=http://127.0.0.1:${proxyPort} \
        no_proxy=127.0.0.1,localhost \
        NODE_USE_ENV_PROXY=1 \
          node ${stremioServiceAssets}/share/stremio-service/server.js &
        server_pid=$!

        # Give Stremio Web a live streaming endpoint on its first probe.
        for _attempt in $(seq 1 50); do
          if curl --silent --output /dev/null --connect-timeout 0.2 --max-time 0.5 \
            http://127.0.0.1:11470/; then
            break
          fi
          if ! kill -0 "$server_pid" 2>/dev/null; then
            break
          fi
          sleep 0.1
        done
      fi

      target_url=https://web.stremio.com
      case "''${1-}" in
        stremio://*)
          addon_url="https://''${1#stremio://}"
          encoded_addon=$(jq -nr --arg value "$addon_url" '$value | @uri')
          target_url="https://web.stremio.com/#/addons?addon=$encoded_addon"
          ;;
      esac

      extension="$config_dir/defaults-extension"
      addon_links=''${STREMIO_ADDONS:-/dev/null}
      if ! addons=$(jq -Rsc 'split("\n") | map(select(length > 0))' "$addon_links"); then
        echo "stremio: no default addons, cannot read $addon_links" >&2
        addons='[]'
      fi
      rm -rf "$extension"
      install -d -m 0700 "$extension"
      install -m 0600 ${stremioExtension}/* "$extension/"
      {
        printf '{ const defaultAddons = %s;\n' "$addons"
        cat ${stremioExtension}/defaults.js
        echo '}'
      } > "$extension/defaults.js"

      ${braveOrigin}/bin/brave-origin \
        --app="$target_url" \
        --class=stremio \
        --name=stremio \
        --user-data-dir="$config_dir" \
        --disk-cache-dir="$cache_dir" \
        --load-extension="$extension" \
        --proxy-pac-url="${proxyPac}" \
        --disable-background-mode \
        --no-first-run \
        --no-default-browser-check \
        --enable-features=UseOzonePlatform,WaylandWindowDecorations,VaapiVideoDecoder,VaapiVideoEncoder,VaapiIgnoreDriverChecks \
        --ozone-platform-hint=auto \
        --ignore-gpu-blocklist \
        --enable-gpu-rasterization \
        --enable-zero-copy
    '';
  };

  desktopItem = pkgs.makeDesktopItem {
    name = "stremio";
    desktopName = "Stremio";
    comment = "Stremio Web with the local streaming service";
    exec = "stremio %U";
    icon = "stremio";
    startupWMClass = "stremio";
    categories = [
      "AudioVideo"
      "Video"
      "Player"
      "TV"
    ];
    mimeTypes = [ "x-scheme-handler/stremio" ];
  };
in
pkgs.symlinkJoin {
  name = "stremio-${version}";
  passthru = {
    pname = "stremio";
    inherit version;
  };
  paths = [
    stremioLauncher
    stremioServiceAssets
    desktopItem
  ];
  meta = {
    description = "Sandboxed Stremio Web client with its local streaming service";
    homepage = "https://web.stremio.com";
    license = with pkgs.lib.licenses; [ gpl2Only unfree ];
    mainProgram = "stremio";
    platforms = [ "x86_64-linux" "aarch64-linux" ];
  };
}
