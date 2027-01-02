# Left out on purpose: recovery, WireView, Waydroid, semantic search, Podman and Docker,
# the PC's other game programs, and what is tied to the PC's network card or graphics card.
#
# Nothing is emptied at boot here, unlike on the PC: system/impermanence.nix is not used.
{ config, hostname, lib, pkgs, username, ... }:

let
  # That of linux-island, as it is started for sleep too. Nothing happens if it is there already.
  lock = "${config.systemd.package}/bin/systemctl --user start linux-island-lock.service";
in
{
  imports = [
    ./hardware.nix
    ./touch-id.nix

    ../../packages.nix
    ../../services/avahi.nix
    ../../services/cloudflare.nix

    ../../modules/desktop.nix
    ../../modules/development.nix
    ../../modules/ios.nix
    ../../modules/niri-dynamic-float.nix
    ../../modules/vicinae.nix
    ../../modules/task-window.nix
    ../../modules/linux-snitch.nix
    ../../modules/linux-island.nix
    ../../modules/airdrop.nix
    ../../modules/clef-watch.nix
    ../../modules/nixbox.nix
    ../../modules/happier.nix
    ../../modules/kammil.nix

    ../../system/common.nix
    ../../system/bluetooth.nix
    ../../system/dns.nix
    ../../system/security.nix
    ../../system/optimization.nix
    ../../system/essential-apps.nix

    ../../terminal/shell.nix
    ../../terminal/packages.nix
    ../../terminal/dotfiles.nix
    ../../terminal/skills.nix
    ../../terminal/ghostty.nix
  ];

  networking.hostName = hostname;

  # GNOME stays as a second session in the login screen, in case niri does not start.
  aurora.desktop = "gnome";
  services.displayManager.defaultSession = "niri";
  # GNOME turns on IBus. Only one input method can run, and here that is Kammil.
  i18n.inputMethod.enable = lib.mkForce false;

  # Aurora's own updater is not used: `os upgrade` moves this flake.
  aurora.update.flake = config.programs.nixbox.flake;

  # Reached from the PC.
  aurora.openssh.startAtBoot = true;
  services.openssh.settings = {
    PasswordAuthentication = false;
    KbdInteractiveAuthentication = false;
    PermitRootLogin = "no";
  };
  users.users.${username} = {
    openssh.authorizedKeys.keys = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILv5vppwYRT/3ZM2Xl3xZafIb3FCeZdOSalMo/FOybHm"
    ];
    packages = with pkgs; [
      brightnessctl
      pavucontrol
      (callPackage ./cursors.nix { })
    ];
  };

  # Secrets are encrypted to the SSH host key as well (secrets/secrets.nix), which only
  # root can read. No key of the PC is on this computer.
  age.identityPaths = [ "/etc/ssh/ssh_host_ed25519_key" ];

  # The sign-in for the private binary cache. On the PC it is a file in the home folder.
  age.secrets.nix-cache-netrc = {
    file = ../../secrets/nix-cache-netrc.age;
    owner = username; # Nix also reads it when it evaluates as the user
    mode = "0400";
  };
  nix.settings = {
    netrc-file = lib.mkForce config.age.secrets.nix-cache-netrc.path;
    # Three packages at once: the last step of many programs uses one or two of the 13 cores.
    # No more, for the 24 GB of memory.
    max-jobs = lib.mkForce 3;
    cores = lib.mkForce 6;
    # Joins the list of system/common.nix, which replaces the one of Aurora.
    substituters = lib.mkForce [ "https://pkgs.aurorasilicon.org/nixos-aurora/cache" ];
  };

  # Aurora suspends deeply when the lid closes or the power button is pressed. An almost
  # empty battery must end in a clean shutdown: there is no swap to hibernate to.
  services.upower = {
    percentageLow = 15;
    percentageCritical = 5;
    percentageAction = 2;
    criticalPowerAction = "PowerOff";
  };

  # Compressed swap the size of the 24 GB of memory, as on the PC; Aurora stops at 8 GB. The
  # Mac's pages have 16 KB and compress to less than a quarter, so a full one takes about 6 GB.
  zramSwap.memoryMax = null;
  boot.kernel.sysctl = {
    # The graphics card uses the same memory. Starting to swap earlier, in the background,
    # keeps some free, so that programs do not have to wait for it.
    "vm.watermark_scale_factor" = 125;
    "vm.watermark_boost_factor" = 0;
  };

  # Native exception, as on the PC: Steam makes its own sandbox for each game. Aurora replaces
  # the client with Valve's for ARM, which the first start downloads, and adds a Proton for it.
  # Not modules/gaming.nix: its drivers, overlays and compatibility tools are for the PC.
  programs.steam = {
    enable = true;
    package = pkgs.steam.override { extraArgs = "-system-composer"; }; # as in modules/gaming.nix
  };

  # The clipboard shared with the iPhone. Pair with `iclip-setup`.
  services.iclip = {
    enable = true;
    user = username;
    interface = "wld0";
    # At home and through the iPhone's own hotspot, in no other Wi-Fi.
    networks = [ "192.168.1.0/24" "172.20.10.0/28" ];
    # A Mac has no TPM. Until the disk is encrypted, whoever has the Mac can read the key.
    keyProtection = "host";
  };

  # libinput ignores touches that it takes for too small, so light fingertips stopped scrolling
  # halfway. Aurora's own fix (its libinput patch 0008), which is only for the MacBook Air M5.
  environment.etc."libinput/local-overrides.quirks".text = ''
    [MacBook Pro trackpad, light touches]
    MatchUdevType=touchpad
    MatchName=Apple*MTP*
    MatchVendor=0x05AC
    MatchDeviceTree=*apple,j614*
    AttrTouchSizeRange=20:10
  '';

  # TEMPORARY: a fix for the GPU driver that Aurora has merged, but not released in aurora29.
  # The driver's entry for the M4 Pro lacks CHIP_F_RENDER_CROSS_WAITS, which that of the M4 Max has.
  # Each GPU job that waits for another then goes through the CPU, which takes 0.65 ms. niri splits
  # a picture into about 16 jobs, so animations ran at 56 to 67 pictures a second instead of 120.
  # See also postPatch of niri in modules/desktop.nix.
  #
  # Remove it when Aurora's kernel contains https://github.com/aurora-silicon/linux/pull/8315
  # (merged on 2026-12-25). The build then stops with "Reversed (or previously applied) patch", or
  # drivers/gpu/drm/aurora/chip.rs has the flag at "Apple G16S (M4 Pro)". Remove all of:
  #   1. boot.kernelPatches and gpu-render-waits.patch
  #   2. boot.kernelPackages below
  #   3. aurora-apfs-engine in nixpkgs.overlays below
  # The Mac then gets Aurora's finished kernel again. Until then it compiles its own, which takes
  # 20 minutes after each kernel update and each change of the patch file, even of its text.
  boot.kernelPatches = [
    {
      name = "gpu-render-waits";
      patch = ./gpu-render-waits.patch;
    }
  ];
  # The same kernel as without this line, which is only needed with boot.kernelPatches: the Asahi
  # module adds the patches too, and NixOS would then apply each of them twice.
  boot.kernelPackages = lib.mkForce pkgs.linux-asahi;

  # Included by config/ghostty/config, whose size is for the PC's large screen.
  # Programs in the terminal get no AURORA_MESA_DEBUG (below): 0 stands for nothing.
  environment.etc."ghostty/host".text = "font-size = 16\nenv = AURORA_MESA_DEBUG=0\n";

  systemd.user.services =
    # The login screen is a session of GNOME and starts the services of all users. These need niri,
    # the files of the user or what GNOME does itself there, and failed at each boot.
    lib.genAttrs [
      "kammil"
      "librepods"
      "niri-dynamic-float"
      "polkit-gnome-authentication-agent-1"
      "systembus-notify"
    ] (_: {
      unitConfig = {
        ConditionUser = "!gdm-greeter";
        ConditionEnvironment = "!XDG_SESSION_CLASS=greeter";
      };
    })
    // {
      # Stopped by systemd, it ends with 128 + SIGTERM. That is no failure.
      brave-ready.serviceConfig.SuccessExitStatus = 143;
      # Without a login at GitHub it tried again every five seconds, for hours.
      ghfs.serviceConfig = {
        RestartSteps = 8;
        RestartMaxDelaySec = "10min";
      };
    };
  # As brave-ready. It is stopped for each sleep.
  systemd.services."aurora-cec@".serviceConfig.SuccessExitStatus = 143;

  # The graphics driver has 32 queues for all programs together, of which one gets 16 on a busy
  # computer. Ghostty took two for each window, so that the seventh or eighth stayed empty and no
  # further one opened. With this, all its windows share one.
  systemd.packages = [
    (pkgs.writeTextDir "lib/systemd/user/app-com.mitchellh.ghostty.service.d/one-gpu-queue.conf" ''
      [Service]
      Environment=AURORA_MESA_DEBUG=1queue
    '')
  ];

  # The wallpaper was 2.25 times too large after each change of the refresh rate (below). If the
  # patch no longer applies, see whether `mode` in WaylandOutputViewport.cpp is fixed upstream.
  nixpkgs.overlays = lib.mkAfter [
    (_: prev: {
      linux-wallpaperengine = prev.linux-wallpaperengine.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ./wallpaper-mode-change.patch ];
      });
    })
    # Aurora compiles its APFS module with the kernel, but pins one that is too old for Linux 7.4.
    # This is the version in its finished kernel (.github/kernel-dist/apfs.json in its sources).
    # Aurora's finished kernel does not need this: remove it together with boot.kernelPatches. If the
    # APFS module fails to compile after an update of Aurora, take the commit from that file again.
    # `mkAfter` above, as this changes a package of Aurora's overlay.
    (final: prev: {
      aurora-apfs-engine = prev.aurora-apfs-engine.override (old: rec {
        pin = old.pin // { commit = "65e54ae3b0cdb7dc875172030b01d1988e84a5e5"; };
        src = final.fetchurl {
          name = "apfs-${pin.commit}.tar.gz";
          url = "https://codeload.github.com/aurora-silicon/apfs/tar.gz/${pin.commit}";
          hash = "sha256-xiDVUF0wnrkUk9uOwSVP6mQL/V8k5jryg1poVhjQGyo=";
        };
      });
    })
  ];

  # Read by config/justfile.
  environment.sessionVariables.NIXOS_CONFIGURATION = "macbook";

  # Parts of ~/.config that differ. The rest is linked to config/, as on the PC.
  hjem.users.${username}.xdg.config.files = {
    "niri/host.kdl" = {
      source = ./niri.kdl;
      clobber = true;
    };
    # Battery saving also halves the refresh rate. Noctalia merges this with its config.toml.
    "noctalia/battery-saving.toml".source = (pkgs.formats.toml { }).generate "battery-saving.toml" {
      hooks = lib.genAttrs [ "started" "power_profile_changed" ] (_: "${pkgs.writeShellScript "refresh-rate" ''
        case "$(powerprofilesctl get)" in
          power-saver) rate=60.000 ;;
          *) rate=120.000 ;;
        esac
        # Setting a mode blanks the screen for a moment, even if it is the current one.
        niri msg --json outputs | ${lib.getExe pkgs.jq} -e --argjson rate "$rate" \
          '."eDP-1" | .modes[.current_mode].refresh_rate == $rate * 1000' >/dev/null \
          || niri msg output eDP-1 mode "3024x1964@$rate"
      ''}");
    };
    "noctalia/config.toml".source = lib.mkForce (pkgs.runCommandLocal "noctalia-config.toml" { } ''
      cp ${../../config/noctalia/config.toml} config.toml
      chmod +w config.toml
      # The notch is 33 points high at the scale of niri.kdl. The bar fills exactly that strip, always and from the
      # very top, with nothing in the middle, so windows start below the notch. linux-island shows volume and brightness.
      substituteInPlace config.toml \
        --replace-fail 'center = ["active_window"]' 'center = []' \
        --replace-fail 'thickness = 34' 'thickness = 33' \
        --replace-fail 'max_length = 300' 'max_length = 240' \
        --replace-fail $'volume = true\nvolume_output = true' $'volume = true\nvolume_output = false' \
        --replace-fail $'[notification]\nenable_daemon = true' \
                       $'[notification]\nenable_daemon = true\nfilter_order = ["noctalia", "island"]' \
        --replace-fail $'\nbrightness = true\nwifi' $'\nbrightness = false\nwifi' \
        --replace-fail 'type = "abdulrahman1s/linux-snitch:traffic"' \
                       $'type = "abdulrahman1s/linux-snitch:traffic"\nstyle = "compact"\nshow = "down"' \
        --replace-fail 'margin_edge = 4' 'margin_edge = 0' \
        --replace-fail $'auto_hide = true\nauto_hide_delay_ms' $'auto_hide = false\nauto_hide_delay_ms' \
        --replace-fail '"airpods", "wireview", ' '"airpods", ' \
        --replace-fail '"systemconf/wireview", ' "" \
        --replace-fail ', "davinci13/containers"' "" \
        --replace-fail '"vicinae-semantic-search", ' "" \
        --replace-fail $'[lockscreen]\nenabled = true' $'[lockscreen]\nenabled = false' \
        --replace-fail $'action = "lock"\nenabled = true' \
                       $'action = "command"\nlabel = "Lock"\nglyph = "lock"\ncommand = "${lock}"\nenabled = true' \
        --replace-fail $'action = "lock_and_suspend"\nenabled = true' \
                       $'action = "lock_and_suspend"\nenabled = false'
      # Without input: dark after 5 minutes, locked a minute later, and asleep after 15, but
      # only on battery, so that builds and SSH go on while it charges. A playing video
      # holds all of it off.
      substituteInPlace config.toml \
        --replace-fail $'[idle.behavior.lock]\nenabled = false\ntimeout = 660' \
                       $'[idle.behavior.lock]\nenabled = true\ncommand = "${lock}"\ntimeout = 360' \
        --replace-fail $'timeout = 360\naction = "lock"' $'timeout = 360\naction = "command"' \
        --replace-fail $'[idle.behavior.screen-off]\nenabled = false\ntimeout = 600' \
                       $'[idle.behavior.screen-off]\nenabled = true\ntimeout = 300'
      # linux-island shows the notifications of programs. noctalia keeps them in its history and
      # shows only its own.
      cat >> config.toml <<'EOF'

      [notification.filter.noctalia]
      match = "noctalia"

      [notification.filter.island]
      match_content = ".*"
      show_toast = false
      play_sound = false
      save_history = true

      [idle.behavior.sleep]
      enabled = true
      timeout = 900
      action = "command"
      command = "systemd-ac-power || systemctl suspend"
      EOF
      cp config.toml $out
    '');
  };

  # The version this system was installed with. Do not change it.
  system.stateVersion = "26.05";
}
