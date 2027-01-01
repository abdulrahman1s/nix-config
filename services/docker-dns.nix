# Lets Docker containers use this machine's DNS (resolved → dnsproxy → NextDNS).
#
# The system's resolvers listen on loopback only, which means the container
# itself inside a container. Docker then passes on no nameserver at all, and a
# container that needs one, such as cloudflared, fails and restarts forever.
{ ... }:

let
  # docker0's default address. Containers on every Docker network can reach it.
  address = "172.17.0.1";
  dnsPorts = {
    allowedTCPPorts = [ 53 ];
    allowedUDPPorts = [ 53 ];
  };
in
{
  # Works before Docker has created the interface.
  services.resolved.settings.Resolve.DNSStubListenerExtra = address;

  virtualisation.docker.daemon.settings.dns = [ address ];

  # Only from containers; the LAN stays closed.
  networking.firewall.interfaces = {
    docker0 = dnsPorts;
    docker_gwbridge = dnsPorts; # Swarm services
    "br-+" = dnsPorts; # Compose and other custom networks
  };
}
