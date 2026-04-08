#!/bin/sh
# R2 — VLAN-aware bridge
# eth0=C5(VLAN4)  eth1=trunk→R1

ip link add br0 type bridge
ip link set br0 type bridge vlan_filtering 1
ip link set br0 up

for iface in eth0 eth1; do
    ip link set "$iface" master br0
    ip link set "$iface" up
    bridge vlan del vid 1 dev "$iface"
done

# Access port
bridge vlan add vid 4 dev eth0 pvid untagged

# Trunk port
bridge vlan add vid 2 dev eth1
bridge vlan add vid 3 dev eth1
bridge vlan add vid 4 dev eth1

# Bridge self
bridge vlan del vid 1 dev br0 self
bridge vlan add vid 2 dev br0 self
bridge vlan add vid 3 dev br0 self
bridge vlan add vid 4 dev br0 self
