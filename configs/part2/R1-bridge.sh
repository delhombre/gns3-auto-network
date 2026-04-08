#!/bin/sh
# R1 — Central VLAN-aware bridge
# eth0=C1(VLAN2) eth1=C2(VLAN2) eth2=C3(VLAN3) eth3=C4(VLAN3)
# eth4=trunk→R2   eth5=trunk→R3

ip link add br0 type bridge
ip link set br0 type bridge vlan_filtering 1
ip link set br0 up

for iface in eth0 eth1 eth2 eth3 eth4 eth5; do
    ip link set "$iface" master br0
    ip link set "$iface" up
    bridge vlan del vid 1 dev "$iface"
done

# Access ports
bridge vlan add vid 2 dev eth0 pvid untagged
bridge vlan add vid 2 dev eth1 pvid untagged
bridge vlan add vid 3 dev eth2 pvid untagged
bridge vlan add vid 3 dev eth3 pvid untagged

# Trunk ports — carry all VLANs
for trunk in eth4 eth5; do
    bridge vlan add vid 2 dev "$trunk"
    bridge vlan add vid 3 dev "$trunk"
    bridge vlan add vid 4 dev "$trunk"
done

# Bridge self — allow VLANs
bridge vlan del vid 1 dev br0 self
bridge vlan add vid 2 dev br0 self
bridge vlan add vid 3 dev br0 self
bridge vlan add vid 4 dev br0 self
