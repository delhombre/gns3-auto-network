# GNS3 Auto Network

Déploiement automatisé de topologies réseau GNS3 via l'API REST.
Zero config manuelle — les templates manquants (routeurs, switches, PCs) sont auto-provisionnés.

## Prérequis

- **Python 3.10+**
- **GNS3 Server** en cours d'exécution (local ou distant)
- **Docker** installé et actif sur la machine GNS3 (pour les routeurs FRRouting)

> Les routeurs utilisent [FRRouting](https://frrouting.org/) (open-source, CLI compatible Cisco).
> L'image Docker `frrouting/frr:latest` est pullée automatiquement au premier lancement.
> VPCS et Ethernet switch sont intégrés à GNS3 — rien à installer.

## Quickstart

```bash
# Setup
make setup

# Vérifier la connexion GNS3
make check

# Déployer Part 1 — routage statique (65%)
make part1

# Déployer Part 2 — VLANs (35%)
make part2

# Serveur distant ?
GNS3_SERVER=http://10.0.0.5:3080 make part1
```

## Ce que fait le script

1. **Vérifie** la connexion au serveur GNS3 et la disponibilité Docker
2. **Auto-provisionne** les templates manquants (FRRouting, VPCS, Ethernet switch)
3. **Crée** le projet et instancie tous les nœuds
4. **Configure** les VLANs (access/trunk) sur les switches (Part 2)
5. **Câble** tous les liens
6. **Démarre** les nœuds, uploade les configs, redémarre les routeurs FRR
7. **Affiche** le plan de tests ping

## Structure

```
.
├── Makefile
├── requirements.txt
├── deploy.py                        # Orchestrateur principal
├── topologies/
│   ├── part1_routing.yaml           # 4 routeurs, 5 switches, 3 PCs
│   └── part2_vlans.yaml             # 3 switches, 6 PCs
└── configs/
    ├── part1/
    │   ├── R1.conf … R4.conf        # FRR configs (routage statique)
    │   └── PC1.vpc … PC3.vpc        # VPCS configs
    └── part2/
        └── C1.vpc … C6.vpc          # VPCS configs (VLANs)
```

## Part 1 — Routage statique

```
PC1 (.1) ──[192.168.1.0/24]── R1 (.254) ──[192.168.0.0/24]── R2 (.2)
                                │                                │
              R4 (.253) ────────┘                         (.254) R2
               │                                                 │
         [193.1.1.0/24]                                  [192.168.2.0/24]
               │                                                 │
         R3 (.2)                                               PC2 (.1)
               │
         [192.168.3.0/24]
               │
             PC3 (.1)
```

### Plan d'adressage

| Réseau | Nœud | Interface | IP |
|---|---|---|---|
| 192.168.1.0/24 | R1 | eth0 | .254 |
| | R4 | eth0 | .253 |
| | PC1 | — | .1 |
| 192.168.0.0/24 | R1 | eth1 | .1 |
| | R2 | eth0 | .2 |
| 192.168.2.0/24 | R2 | eth1 | .254 |
| | PC2 | — | .1 |
| 193.1.1.0/24 | R4 | eth1 | .1 |
| | R3 | eth0 | .2 |
| 192.168.3.0/24 | R3 | eth1 | .254 |
| | PC3 | — | .1 |

### Tests ping

```
# Depuis PC1 (console VPCS)
ping 192.168.2.1    # → PC2 (via R1 → R2)
ping 192.168.3.1    # → PC3 (via R1 → R4 → R3)

# Depuis PC2
ping 192.168.1.1    # → PC1
ping 192.168.3.1    # → PC3

# Depuis PC3
ping 192.168.1.1    # → PC1
ping 192.168.2.1    # → PC2
```

### Vérifier les routes FRR

Clic droit sur un routeur dans GNS3 → Console, puis :
```
vtysh
show ip route
show running-config
```

## Part 2 — VLANs

```
  C1(V2)  C3(V3)
    \      /
     [SW1]
    / |  | \
  C2  |  |  C4
(V2) trunk trunk (V3)
     /      \
  [SW2]    [SW3]
    |        |
   C5       C6
  (V4)     (V4)
```

| VLAN | Machines | Réseau |
|---|---|---|
| 2 | C1, C2 | 10.0.2.0/24 |
| 3 | C3, C4 | 10.0.3.0/24 |
| 4 | C5, C6 | 10.0.4.0/24 |

### Tests

```
C1> ping 10.0.2.2    # → C2 (VLAN 2) ✓
C3> ping 10.0.3.2    # → C4 (VLAN 3) ✓
C5> ping 10.0.4.2    # → C6 (VLAN 4, cross-switch via trunk) ✓
C1> ping 10.0.3.1    # → C3 (inter-VLAN, doit échouer) ✗
```

## Wireshark

Pour capturer les trames : clic droit sur un lien dans GNS3 → *Start Capture*.
Le fichier `.pcap` s'ouvre automatiquement dans Wireshark.

## Nettoyage

```bash
make clean          # Supprime les deux projets
make clean-part1    # Part 1 uniquement
make clean-part2    # Part 2 uniquement
```

## Personnalisation

Le YAML est la seule source de vérité. Pour ajouter un sous-réseau :
1. Ajouter le nœud dans `nodes`
2. Ajouter les liens dans `links`
3. Créer le fichier config dans `configs/`
4. Référencer le fichier dans `configs` du YAML
5. `make part1 --clean`
