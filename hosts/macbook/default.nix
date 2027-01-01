# Left out on purpose: recovery, WireView, Waydroid, semantic search, Podman and Docker,
# the PC's other game programs, and what is tied to the PC's network card or graphics card.
#
# Nothing is emptied at boot here, unlike on the PC: system/impermanence.nix is not used.
{ config, hostname, lib, pkgs, username, ... }:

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

  # Included by config/ghostty/config, whose size is for the PC's large screen.
  environment.etc."ghostty/host".text = "font-size = 16\n";

  # Read by config/justfile.
  environment.sessionVariables.NIXOS_CONFIGURATION = "macbook";

  # Parts of ~/.config that differ. The rest is linked to config/, as on the PC.
  hjem.users.${username}.xdg.config.files = {
    "niri/host.kdl".source = ./niri.kdl;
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
      # very top, with nothing in the middle, so windows start below the notch.
      substituteInPlace config.toml \
        --replace-fail 'center = ["active_window"]' 'center = []' \
        --replace-fail 'thickness = 34' 'thickness = 33' \
        --replace-fail 'max_length = 300' 'max_length = 240' \
        --replace-fail 'type = "abdulrahman1s/linux-snitch:traffic"' \
                       $'type = "abdulrahman1s/linux-snitch:traffic"\nstyle = "compact"\nshow = "down"' \
        --replace-fail 'margin_edge = 4' 'margin_edge = 0' \
        --replace-fail $'auto_hide = true\nauto_hide_delay_ms' $'auto_hide = false\nauto_hide_delay_ms' \
        --replace-fail '"airpods", "wireview", ' '"airpods", ' \
        --replace-fail '"systemconf/wireview", ' "" \
        --replace-fail ', "davinci13/containers"' "" \
        --replace-fail '"vicinae-semantic-search", ' "" \
        --replace-fail 'fingerprint = false' $'fingerprint = true\nlock_before_suspend = true'
      # Without input: dark after 5 minutes, locked a minute later, and asleep after 15, but
      # only on battery, so that builds and SSH go on while it charges. A playing video
      # holds all of it off.
      substituteInPlace config.toml \
        --replace-fail $'[idle.behavior.lock]\nenabled = false\ntimeout = 660' \
                       $'[idle.behavior.lock]\nenabled = true\ntimeout = 360' \
        --replace-fail $'[idle.behavior.screen-off]\nenabled = false\ntimeout = 600' \
                       $'[idle.behavior.screen-off]\nenabled = true\ntimeout = 300'
      cat >> config.toml <<'EOF'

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
