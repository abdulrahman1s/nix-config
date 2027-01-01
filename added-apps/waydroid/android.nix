# The Android that Waydroid runs. Nothing else is ever downloaded, and Android cannot update itself.
#
# Now: Android 13 (LineageOS 20) of 27 September 2026, with the Play Store.
# To change it, copy filename (without .zip) and id of an entry of one of these lists:
#   https://ota.waydro.id/system/lineage/waydroid_x86_64/GAPPS.json     with the Play Store
#   https://ota.waydro.id/system/lineage/waydroid_x86_64/VANILLA.json   without it
# Apps and their data stay. The other half, the graphics drivers (vendor image), is pinned in
# package.nix with the release it belongs to.
#
# waydroid-update.service downloads it (1.2 GB) to /var/lib/waydroid/images and checks it. It is
# no part of the system, so that neither the Nix store nor the binary cache keeps copies.
rec {
  name = "lineage-20.0-20260927-GAPPS-waydroid_x86_64-system";
  sha256 = "1d79df0b17ab8f79d66fd3b5f94500cc02f1abe149cf8caa391380092ede6e2a";
  url = "https://downloads.sourceforge.net/project/waydroid/images/system/lineage/waydroid_x86_64/${name}.zip";
}
