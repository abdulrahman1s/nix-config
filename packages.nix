{ isMac, lib, pkgs, username, ... }:

let
  inherit (pkgs.addedApps) chrome-devtools-mcp rea-agents a11y rust-analyzer-mcp;
in

{


  # ── Nix LD (dynamic library fix for unpackaged binaries) ───
  programs.nix-ld.enable = true;
  programs.nix-ld.libraries = with pkgs; [
    libGL
    zlib
  ];

  programs.steam-cleaner.enable = !isMac; # no Steam there

  # ── Virtualisation ────────────────────────────────────────
  virtualisation.libvirtd.enable = true;
  programs.virt-manager.enable = true;

  programs.coolercontrol.enable = !isMac; # the PC's fans

  # ── User Packages ─────────────────────────────────────────
  users.users.${username} = {
    # i2c: ddcutil sets external monitor brightness over DDC/CI (modules/desktop.nix).
    extraGroups = [ "plugdev" "i2c" ];
    packages = (with pkgs; [
      blender
      wtype
      # Agents press buttons in native apps through the accessibility tree
      # (computer-use skill); there is no pointer tool.
      a11y
      opencode
      hcxtools
      # mosquitto

      # Reverse engineering & security
      metasploit
      # aircrack-ng
      # hashcat
      # hashcat-utils
      # wifite2

      # Internet & Communication
      qbittorrent

      # Media
      vlc
      loupe # GNOME image viewer (native, unsandboxed by request)

      scrcpy

      # Tools
      ethtool
      just
      nh
      rtk
      waycorner # hot-corner daemon for Wayland
    ]);
  };

  users.groups.plugdev = { };

  # A stable launcher also lets MCP registration survive package path changes.
  hjem.users.${username}.files = {
    ".local/bin/rea".source = "${rea-agents}/bin/rea";
    ".local/bin/chrome-devtools-mcp".source = "${chrome-devtools-mcp}/bin/chrome-devtools-mcp";
    ".local/bin/rust-analyzer-mcp".source = "${rust-analyzer-mcp}/bin/rust-analyzer-mcp";
  };

  # ── Desktop associations ──────────────────────────────────
  xdg.mime.defaultApplications =
    let
      loupe = "org.gnome.Loupe.desktop";
    in
    {
      "image/jpeg" = loupe;
      "image/png" = loupe;
      "image/gif" = loupe;
      "image/webp" = loupe;
      "image/tiff" = loupe;
      "image/bmp" = loupe;
      "image/svg+xml" = loupe;
      "image/avif" = loupe;
      "image/heif" = loupe;
      "image/heic" = loupe;
      "image/jxl" = loupe;
    };

  # ── System Packages ───────────────────────────────────────
  environment.systemPackages = with pkgs; [
    openssl
    yubikey-personalization
    fuse3
  ];


  # ── Udev Rules ────────────────────────────────────────────
  services.udev.packages = with pkgs; [
    libfido2
    yubikey-personalization
  ];
}
