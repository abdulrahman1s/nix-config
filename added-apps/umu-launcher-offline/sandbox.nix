args:

import ../umu-launcher/sandbox.nix args // {
  name = "exe-offline";
  extraBinNames = [ "umu-run-offline" ];
}
