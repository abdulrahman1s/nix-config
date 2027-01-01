# Written by Aurora's installer as /etc/nixos/machine.nix: the disks of this Mac. Aurora's
# modules bring the kernel, drivers, speakers, Touch ID and the boot loader.
{ lib, ... }:

{
  nixpkgs.hostPlatform = "aarch64-linux";

  aurora.imageLayout = lib.mkForce {
    rootUUID = "72609f73-8cc8-40f0-b114-8a831f4e2a6d";
    bootUUID = "45297436-7a71-4096-ba22-936d26a03484";
    efiUUID = "81D0-74ED";
    perInstallDevices = true;
  };

  # /boot has 974 MB, and every generation with a kernel of its own takes about 100.
  boot.loader.grub.configurationLimit = lib.mkDefault 6;

  # Kept at 80 %, the battery lasts for more years. With the cable in, the Mac then runs from the
  # adapter alone: the battery is neither charged nor used. To charge fully until the next start:
  # echo 100 | sudo tee /sys/class/power_supply/macsmc-battery/charge_control_end_threshold
  services.udev.extraRules = ''
    ACTION=="add", SUBSYSTEM=="power_supply", KERNEL=="macsmc-battery", ATTR{charge_control_end_threshold}="80"
  '';
}
