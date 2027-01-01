# What app.json cannot say; Nixbox joins the two.
# Also used by umu-launcher-offline, which has no `network` in its app.json.
{ lib, presets, ... }:

{
  name = "exe";
  extraBinNames = [ "umu-run" ];
  displayName = null; # the package's own
  pathBinding = "dir";
  # Presets: Wine/DXVK render through Xwayland unless PROTON_ENABLE_WAYLAND is
  # set, and Wine/Proton look up the user's identity (`accounts`).

  # Not in app.json: both launchers share these, and Nixbox offers to delete
  # an app's folders along with it.
  persist.directories = [
    "/.local/share/umu"
    # Preserve partial SteamRT downloads so interrupted updates can resume.
    "/.cache/umu"
  ];
  homeBinds.rw = [
    "/.local/share/Steam/compatibilitytools.d"
    "/.config/protonfixes"
    "/Games/umu"
  ];

  # umu's documented launch inputs, often supplied as shell assignments, and
  # MangoHud's switches (`MANGOHUD=1 umu-run …`: only Steam turns it on itself).
  envPassthrough = [
    "PROTONPATH" "STORE" "UMU_LOG"
    "PROTON_LOG" "PROTON_ENABLE_WAYLAND" "PROTON_USE_WINED3D"
    "PROTON_NO_ESYNC" "PROTON_NO_FSYNC" "DXVK_HUD"
    "DXVK_CONFIG_FILE" "VKD3D_CONFIG" "WINEDLLOVERRIDES"
    "MANGOHUD" "MANGOHUD_CONFIG" "DISABLE_MANGOHUD"
  ];

  extraPerms =
    { sloth, ... }:
    {
      # MIT-SHM (X11 shared memory) passes SysV shm segment IDs between
      # client and X server; --unshare-ipc breaks that because the X server
      # can't attach to a segment from a different IPC namespace. Wine/DXVK
      # uses MIT-SHM via Xwayland, so the game errors out with
      # "BadValue ... X_ShmPutImage" without this.
      bubblewrap.shareIpc = true;

      bubblewrap.env = {
        GST_DEBUG = "0";
        GAMEID = sloth.envOr "GAMEID" "umu-default";
        WINEPREFIX = sloth.envOr "WINEPREFIX" (sloth.concat [
          sloth.homeDir "/Games/umu/" (sloth.envOr "GAMEID" "umu-default")
        ]);
        # WINEDEBUG = "-all";

        # SECURITY: Shares home inside Pressure Vessel's nested container.
        # Safe here because our outer bubblewrap sandbox already restricts
        # which host paths are visible as "home".
        PRESSURE_VESSEL_SHARE_HOME = "1";
      } // lib.optionalAttrs (!lib.elem "network" presets) {
        # Sandbox has no network: skip the per-launch steamrt3 update check,
        # which otherwise hangs trying to reach repo.steampowered.com.
        # Requires the runtime to already be installed in ~/.local/share/umu.
        UMU_RUNTIME_UPDATE = "0";
      };
    };
}
