{ lib, pkgs, config, inputs, isMac, username, ... }:
let
  # These programs cannot read the Mac's GPU by themselves.
  showGpu =
    if isMac then pkgs.callPackage ../hosts/macbook/apple-gpu-nvml { } else package: _program: package;
  noctaliaPackage = showGpu inputs.noctalia.packages.${pkgs.stdenv.hostPlatform.system}.default ".noctalia-wrapped";
  aiUsagebar = pkgs.addedApps.ai-usagebar;
in
{
  services.xserver.xkb = {
    layout = "us";
    variant = "";
  };

  # Page Up, Page Down and End are in the way on the PC's keyboard only.
  services.keyd = {
    enable = !isMac;
    keyboards.default.settings.main = {
      end = "noop";
      leftcontrol = "leftcontrol";
      leftshift = "leftshift";
      pagedown = "noop";
      pageup = "noop";
      rightcontrol = "rightcontrol";
      rightshift = "rightshift";
    };
  };

  services.udev.extraRules = lib.mkIf (!isMac) ''
    # The RGB monitor has the input supplementary group; desktop apps do not.
    KERNEL=="event*", SUBSYSTEM=="input", ATTRS{name}=="keyd virtual keyboard", GROUP="input", MODE="0660", SYMLINK+="input/by-id/keyd-virtual-keyboard-%k"
  '';

  services.xserver.enable = true;
  services.displayManager.ly.enable = !isMac; # the Mac has GDM

  console = {
    font = "ter-v32n";
    packages = [ pkgs.terminus_font ];
  };

  # ── Niri (scrollable tiling Wayland compositor) ──────────
  programs.niri = {
    enable = true;
    package = pkgs.addedApps.niri.overrideAttrs (old: {
      # NIRI_NO_OPEN_ANIMATION below; niri has no rule for a single app.
      patches = (old.patches or [ ]) ++ [
        ./niri-no-open-animation.patch
        # For Ctrl+Alt+Delete (modules/task-window.nix): `spawn "socket:NAME"` sends a
        # message to a running program instead of starting one.
        inputs.task-window.lib.niriPatch
      ]
      # Three fingers on the trackpad act once instead of dragging the view along.
      ++ lib.optional isMac ./niri-swipe-trigger.patch;
      # Smithay, which niri draws with, makes the GPU wait for a fence each time a picture that was
      # just drawn is used. Only contexts that share textures need that, and niri has one. The Mac's
      # GPU driver starts work behind a fence only after the CPU has seen the fence: 0.65 ms each,
      # up to 29 times a frame, so animations ran at 60 pictures a second instead of 120.
      # Together with boot.kernelPatches in hosts/macbook/default.nix, which fixes the driver, they
      # run at 120; neither was measured without the other.
      # Remove this once Aurora's kernel has the driver fix and workspace switches still reach 120
      # without it, or once Smithay does this itself. If the text to replace is no longer found
      # after a niri update, look at how `Capability::Fencing` is used in gles/mod.rs first.
      postPatch = old.postPatch + lib.optionalString isMac ''
        substituteInPlace "$cargoDepsCopy"/source-git-0/smithay-*/src/backend/renderer/gles/mod.rs \
          --replace-fail \
            'let requested_capabilities = capabilities.into_iter().collect::<Vec<_>>();' \
            'let requested_capabilities = capabilities.into_iter().filter(|c| !matches!(c, Capability::Fencing) || context.is_shared()).collect::<Vec<_>>();'
      '';
      # niri's tests compile all of it a second time. Turn them on again to check
      # the patches after a niri update that changes the code around them.
      doCheck = false;
    });
  };

  # Keys that do something when they are pressed and released alone: Super (Command on the Mac)
  # opens the overview; Alt+Shift, and Fn on the Mac, change between English and Arabic. Not in
  # config/niri, whose files are used at once, also by a running niri older than 26.12, which
  # refuses them. `options ""` turns off Alt+Shift in input.kdl, which is for that niri: there,
  # programs never get shortcuts with Alt+Shift without the language changing too.
  environment.etc."niri/release-keys.kdl".text = ''
    input {
        keyboard {
            xkb {
                layout "us,ara"
                options ""
            }
        }
    }

    binds {
        Mod {
            release { toggle-overview; }
        }
        Alt+Shift {
            release { switch-layout "next"; }
        }
  '' + lib.optionalString isMac ''
        XF86Fn {
            release { switch-layout "next"; }
        }
  '' + ''
    }
  '' + lib.optionalString (!isMac) ''

    // The screen waits for a full-screen game's next picture. Not always on: an OLED screen can
    // flicker with it, mostly in dark pictures. Films divide evenly into 240 Hz without it.
    window-rule {
        exclude app-id=r#"^(brave-.*|mpv|stremio)$"#
        variable-refresh-rate "fullscreen-only"
    }
  '';

  # niri reads ~/.config/niri/config.kdl at startup — a symlink into this repo
  # created by nixos-activation.service (system.userActivationScripts.dotfiles).
  # impermanence wipes ~/.config every boot, so those symlinks are recreated on
  # each login. Without ordering, niri.service races the (slow) activation script
  # and on a lost race finds no config, writes a default, and loads built-in
  # defaults until the next login. Order niri after activation so the symlinks
  # always exist first.
  systemd.user.services.niri = {
    after = [ "nixos-activation.service" ];
    wants = [ "nixos-activation.service" ];
    # NVIDIA's driver times the GPU's work by default and keeps 16 bytes for every
    # fence ever made, in one list that made niri 1.6 GB in a day. This turns the
    # timing off. Only nvidia-powerd is known to use it, which does not run here.
    # The variable is undocumented; tested on 620.73.04, where a million fences
    # grew a program by 15 MB without it and by nothing with it.
    #
    # When to remove it, here and in config/niri/config.kdl: NVIDIA announced a
    # fix on 2026-12-30 for a later driver, as bug 5556719:
    # https://forums.developer.nvidia.com/t/371770
    environment.__GL_4718a5 = lib.mkIf (!isMac) "0";
    # Large memory pages. To start a program, niri forks, which copies its page
    # tables: with 1.6 GB that took 130 ms, with large pages 15 ms.
    # config/niri/config.kdl keeps this from the programs it starts.
    environment.GLIBC_TUNABLES = "glibc.malloc.hugetlb=1";
    # App IDs, separated by spaces. Terminals and the file manager should be
    # there at once.
    environment.NIRI_NO_OPEN_ANIMATION = "com.mitchellh.ghostty org.gnome.Nautilus";
  };

  systemd.user.services.noctalia = {
    description = "Noctalia desktop shell";
    wantedBy = [ "niri.service" ];
    after = [ "niri.service" ];
    partOf = [ "niri.service" ];
    unitConfig.StartLimitIntervalSec = 0;
    # The generated unit's PATH overrides the user manager's PATH; Noctalia
    # needs the profile bins to launch applications from desktop entries.
    path = [
      "${config.users.users.${username}.home}/.local"
      "${config.users.users.${username}.home}/.nix-profile"
      "/nix/profile"
      "${config.users.users.${username}.home}/.local/state/nix/profile"
      "/etc/profiles/per-user/${username}"
      "/nix/var/nix/profiles/default"
      "/run/current-system/sw"
    ];

    serviceConfig = {
      Type = "simple";
      ExecStart = "${noctaliaPackage}/bin/noctalia";
      Restart = "on-failure";
      RestartSec = 2;
      # A healthy shell exits in milliseconds. A hung one ignores SIGTERM, so
      # don't leave the desktop without a shell for the default 90s.
      TimeoutStopSec = 10;
    };
  };

  # Noctalia exits when it loses the session bus. On 2026-12-07 its
  # replacement lost the bus during startup and hung while shutting down.
  # The process never exited, so systemd kept it "active" and Restart= never
  # fired. Its IPC socket had already gone, which is what this checks.
  systemd.user.services.noctalia-watchdog = {
    description = "Restart Noctalia when it stops answering IPC";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = pkgs.writeShellScript "noctalia-watchdog" ''
        systemctl=${pkgs.systemd}/bin/systemctl

        $systemctl --user --quiet is-active noctalia.service || exit 0
        pid=$($systemctl --user show -P MainPID noctalia.service)
        # The IPC socket is named after the shell's own Wayland display; probe
        # that one so a stale manager environment can't fake a dead shell.
        display=$(${pkgs.coreutils}/bin/tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null \
          | ${pkgs.gnused}/bin/sed -n 's/^WAYLAND_DISPLAY=//p')
        [ -n "$display" ] || exit 0
        probe() {
          WAYLAND_DISPLAY=$display ${pkgs.coreutils}/bin/timeout 5 \
            ${noctaliaPackage}/bin/noctalia msg color-scheme-get >/dev/null 2>&1
        }
        probe && exit 0

        # Two misses 15s apart from the same process: a fresh instance
        # creates its socket within a second of starting.
        ${pkgs.coreutils}/bin/sleep 15
        $systemctl --user --quiet is-active noctalia.service || exit 0
        [ "$($systemctl --user show -P MainPID noctalia.service)" = "$pid" ] || exit 0
        probe && exit 0

        echo "noctalia (pid $pid) is active but not answering IPC; restarting"
        exec $systemctl --user restart noctalia.service
      '';
    };
  };

  systemd.user.timers.noctalia-watchdog = {
    description = "Check that Noctalia is responsive";
    wantedBy = [ "niri.service" ];
    partOf = [ "niri.service" ];
    timerConfig = {
      OnActiveSec = "60s";
      OnUnitActiveSec = "30s";
    };
  };

  # Desktop apps
  users.users.${username}.packages = with pkgs; [
    gnome-calculator
    gnome-disk-utility
    gnome-logs
    baobab
    gparted
    (showGpu mission-center ".missioncenter-magpie-wrapped")
    gnome-pomodoro
    gnome-text-editor
    nautilus

    nwg-look # GTK settings

    imagemagick
    (tesseract.override {
      enableLanguages = [ "eng" "ara" ];
    })
    gifski
    cliphist
    zbar # Barcode scanner
    grim
    jq
    (showGpu nvtop "nvtop")
    slurp
    wl-screenrec

    xdg-desktop-portal
    vicinae # Launcher
    ddcutil # External monitor brightness (DDC/CI)
    linux-wallpaperengine
  ];

  hjem.users.${username} = {
    # Noctalia's user service searches ~/.local/bin before the system profiles.
    files.".local/bin/ai-usagebar".source = "${aiUsagebar}/bin/ai-usagebar";

    # The wallpaper, blurred, around the workspaces in niri's overview. Noctalia merges this with
    # its config.toml. Not in there, as that is used at once: a niri that has not read the rule for
    # it in config/niri/rules.kdl would show it in front of the real wallpaper.
    xdg.config.files."noctalia/overview-backdrop.toml".text = ''
      [wallpaper.default]
      path = "~/.local/state/noctalia/wallpaper-still.png" # made by start-wallpaperengine

      [backdrop]
      enabled = true
      blur_intensity = 0.8
      tint_intensity = 0.3
    '';
  };

  # Needed for nautilus to mount partitions
  services.udisks2.enable = true;
  services.gvfs.enable = true;

  programs.gpu-screen-recorder.enable = !isMac; # needs a video encoder Linux cannot use there

  # The accessibility bus. Apps publish their widget tree on it, which the
  # `a11y` tool (computer-use agent skill) reads to press buttons and fill
  # fields without a pointer.
  services.gnome.at-spi2-core.enable = true;

  # External monitor brightness, contrast and input over DDC/CI. ddcutil talks
  # to the monitors through /dev/i2c-*, which the i2c group may open
  # (membership is in packages.nix).
  hardware.i2c.enable = true;

  # ── Noctalia (panel/shell for niri) ──────────────────────
  environment.systemPackages = [
    noctaliaPackage
    pkgs.wl-clipboard
    pkgs.xwayland-satellite
    pkgs.adw-gtk3
    pkgs.kdePackages.breeze-icons
  ];

  services.upower.enable = true;
  services.power-profiles-daemon.enable = lib.mkDefault true;

  programs.nautilus-open-any-terminal = {
    enable = true;
    terminal = "ghostty";
  };
}
