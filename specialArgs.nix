# Shared arguments passed to all modules via specialArgs.
# Avoids hardcoding repeated values across the codebase.
{
  username = "abdulrahman";
  fullName = "Abdulrahman";
  email = "mail@abdulrahman.dev";
  hostname = "nixos";
  # This computer's entry in nixosConfigurations. hosts/macbook has its own.
  configuration = "default";
  isMac = false;
  lanAddress = "192.168.1.55";
  lanInterface = "enp6s0";
}
