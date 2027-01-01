# What app.json cannot say; Nixbox joins the two.
{ pkgs, package, ... }:

{
  # Installed as "Minecraft", with a desktop entry of its own.
  package = pkgs.symlinkJoin {
    name = "minecraft";
    paths = [
      (
        pkgs.writeShellScriptBin "minecraft" ''
          exec ${package}/bin/sklauncher "$@"
        ''
      )
      (pkgs.makeDesktopItem {
        name = "minecraft";
        exec = "minecraft";
        icon = "applications-games";
        desktopName = "Minecraft";
        categories = [ "Game" ];
      })
    ];
  };
  name = "minecraft";
  binPath = "bin/minecraft";
  displayName = "Minecraft";
  wmClass = "pl.skmedix.sklauncher";

  # The worlds. Not in app.json, whose folders Nixbox offers to delete
  # along with the app.
  persist.directories = [
    "/.minecraft"
    "/best-minecraft-ever"
  ];
  homeBinds.rw = [
    "/.openjfx" # JavaFX native lib cache
    "/minecraft-rtx"
  ];

  extraPerms = {
    # Minecraft 1.20.1's GLFW reports Wayland's missing window-position and
    # focus features as errors, which Forge packs treat as fatal at startup.
    # nixpkgs' Minecraft-patched GLFW only warns. Instances opt in with
    # -Dorg.lwjgl.glfw.libname=/run/minecraft-glfw/libglfw.so; /run is used
    # because SKlauncher's inner FHS sandbox replaces /etc and /usr.
    bubblewrap.bind.ro = [
      [ "${pkgs.glfw3-minecraft}/lib" "/run/minecraft-glfw" ]
    ];
    # NVIDIA's EGL finds its Wayland platform plugins only through
    # /etc/egl/egl_external_platform.d, which the sandbox lacks; without them
    # Wayland GLFW silently falls back to Mesa's llvmpipe software renderer.
    bubblewrap.env.__EGL_EXTERNAL_PLATFORM_CONFIG_DIRS =
      "/run/opengl-driver/share/egl/egl_external_platform.d";
  };
}
