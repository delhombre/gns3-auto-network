#!/usr/bin/env python3
"""
GNS3 Network Topology Deployer — Auto-Provisioning Edition
============================================================
Reads a YAML topology definition, auto-provisions missing templates
(Docker FRRouting, VPCS, Ethernet switch), and deploys the full
topology to a GNS3 server via the REST API.

Usage:
    python deploy.py topologies/part1_routing.yaml
    python deploy.py topologies/part2_vlans.yaml --server http://gns3-server:3080
    python deploy.py topologies/part1_routing.yaml --clean --verbose
"""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests
import yaml

log = logging.getLogger("gns3-deploy")

# ---------------------------------------------------------------------------
# Built-in template definitions for auto-provisioning
# ---------------------------------------------------------------------------

BUILTIN_TEMPLATES: dict[str, dict[str, Any]] = {
    "FRRouting": {
        "template_type": "docker",
        "image": "frrouting/frr:latest",
        "name": "FRRouting",
        "category": "router",
        "symbol": ":/symbols/router.svg",
        "adapters": 4,
        "start_command": "",
        "console_type": "telnet",
        "environment": "",
    },
    "FRRouting-VLAN": {
        "template_type": "docker",
        "image": "frrouting/frr:latest",
        "name": "FRRouting-VLAN",
        "category": "router",
        "symbol": ":/symbols/router.svg",
        "adapters": 6,
        "start_command": "/bin/sh -c '[ -f /etc/frr/bridge-setup.sh ] && sh /etc/frr/bridge-setup.sh; exec /usr/lib/frr/docker-start'",
        "console_type": "telnet",
        "environment": "",
    },
    "VPCS": {
        "template_type": "vpcs",
        "name": "VPCS",
        "category": "guest",
        "symbol": ":/symbols/vpcs_guest.svg",
    },
    "Ethernet switch": {
        "template_type": "ethernet_switch",
        "name": "Ethernet switch",
        "category": "switch",
        "symbol": ":/symbols/ethernet_switch.svg",
        "ports_mapping": [
            {"name": f"Ethernet{i}", "port_number": i, "type": "access", "vlan": 1}
            for i in range(8)
        ],
    },
}

# FRR daemons file — enables zebra + staticd (needed for static routes)
FRR_DAEMONS = """\
zebra=yes
bgpd=no
ospfd=no
ospf6d=no
ripd=no
ripngd=no
isisd=no
pimd=no
ldpd=no
nhrpd=no
eigrpd=no
babeld=no
sharpd=no
pbrd=no
bfdd=no
fabricd=no
vrrpd=no
pathd=no
staticd=yes
"""


class GNS3Deployer:
    """Deploys a full network topology to GNS3 from a YAML definition."""

    def __init__(self, server_url: str, topology_path: str, token: str = ""):
        self.server = server_url.rstrip("/")
        self.api = f"{self.server}/v3"
        self.session = requests.Session()
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        self.topo_path = Path(topology_path)
        self.topo: dict[str, Any] = yaml.safe_load(self.topo_path.read_text())
        self.base_dir = self.topo_path.parent.parent  # project root
        self.project_id: str = ""
        self.nodes: dict[str, str] = {}        # name -> node_id
        self.node_types: dict[str, str] = {}   # name -> type key
        self._template_cache: dict[str, str] = {}

    # ==================================================================
    # Public API
    # ==================================================================

    def deploy(self) -> None:
        name = self.topo["project_name"]
        log.info("=" * 60)
        log.info("Deploying: %s", name)
        log.info("=" * 60)

        self._check_server()
        self._provision_templates()
        self._create_project()
        self._create_nodes()
        self._configure_switches()
        self._create_links()
        self._start_all()
        self._upload_configs()
        self._reload_frr()
        self._print_summary()

    def cleanup(self) -> None:
        name = self.topo["project_name"]
        for p in self._get(f"{self.api}/projects"):
            if p["name"] == name:
                pid = p["project_id"]
                if p.get("status") == "opened":
                    self.session.post(f"{self.api}/projects/{pid}/close")
                self.session.delete(f"{self.api}/projects/{pid}")
                log.info("Deleted existing project '%s'", name)
                return
        log.info("No existing project '%s' to delete", name)

    # ==================================================================
    # Step 0 — Connectivity check
    # ==================================================================

    def _check_server(self) -> None:
        try:
            info = self._get(f"{self.api}/version")
            log.info("GNS3 Server v%s at %s", info.get("version", "?"), self.server)
        except requests.exceptions.ConnectionError:
            log.error("Cannot reach GNS3 server at %s", self.server)
            log.error("Make sure GNS3 server is running and the URL is correct.")
            sys.exit(1)

        # Check Docker availability
        try:
            images = self._get(f"{self.api}/computes/local/docker/images")
            log.info("Docker support: OK (%d images available)", len(images))
        except Exception:
            log.warning(
                "Could not verify Docker support. "
                "Docker must be running for FRRouting containers."
            )

    # ==================================================================
    # Step 1 — Auto-provision missing templates
    # ==================================================================

    def _provision_templates(self) -> None:
        log.info("--- Checking templates ---")
        existing = {t["name"]: t for t in self._get(f"{self.api}/templates")}
        templates_cfg = self.topo["templates"]

        for type_key, tcfg in templates_cfg.items():
            tname = tcfg["name"]

            if tname in existing:
                log.info("  ✓ '%s' already exists", tname)
                self._template_cache[tname] = existing[tname]["template_id"]
                continue

            # Auto-create from built-in definitions
            if tname in BUILTIN_TEMPLATES:
                log.info("  ↓ Creating template '%s' ...", tname)
                definition = BUILTIN_TEMPLATES[tname].copy()

                # For Docker images, check if pulled
                if definition.get("template_type") == "docker":
                    self._ensure_docker_image(definition["image"])

                resp = self._post(f"{self.api}/templates", definition)
                self._template_cache[tname] = resp["template_id"]
                log.info("  ✓ '%s' created (id=%s)", tname, resp["template_id"])
            else:
                log.error(
                    "  ✗ Template '%s' not found and no auto-provision rule.\n"
                    "    Available on server : %s\n"
                    "    Auto-provisionable  : %s",
                    tname,
                    ", ".join(sorted(existing.keys())) or "(none)",
                    ", ".join(sorted(BUILTIN_TEMPLATES.keys())),
                )
                sys.exit(1)

    def _ensure_docker_image(self, image: str) -> None:
        """Check if Docker image exists on GNS3 compute; log a warning if not."""
        try:
            images = self._get(f"{self.api}/computes/local/docker/images")
            image_names = []
            for img in images:
                if isinstance(img, dict):
                    image_names.append(img.get("image", img.get("name", "")))
                else:
                    image_names.append(str(img))

            base_name = image.split(":")[0]
            for name in image_names:
                if base_name in name:
                    log.info("  ✓ Docker image '%s' present", image)
                    return

            log.info(
                "  ↓ Docker image '%s' not found locally — "
                "GNS3 will pull it on first node start (may take ~1 min)",
                image,
            )
        except Exception as e:
            log.warning("  ? Could not check Docker images: %s", e)

    # ==================================================================
    # Step 2 — Project
    # ==================================================================

    def _create_project(self) -> None:
        name = self.topo["project_name"]
        existing = [p for p in self._get(f"{self.api}/projects") if p["name"] == name]

        if existing:
            self.project_id = existing[0]["project_id"]
            if existing[0].get("status") != "opened":
                self.session.post(f"{self.api}/projects/{self.project_id}/open")
            log.info("Reusing project '%s' (%s)", name, self.project_id)
        else:
            resp = self._post(f"{self.api}/projects", {"name": name})
            self.project_id = resp["project_id"]
            log.info("Created project '%s' (%s)", name, self.project_id)

    # ==================================================================
    # Step 3 — Nodes
    # ==================================================================

    def _create_nodes(self) -> None:
        log.info("--- Creating nodes ---")
        templates_cfg = self.topo["templates"]

        for node_def in self.topo["nodes"]:
            name = node_def["name"]
            ntype = node_def["type"]
            template_name = templates_cfg[ntype]["name"]
            template_id = self._resolve_template(template_name)

            payload = {
                "name": name,
                "x": node_def.get("x", 0),
                "y": node_def.get("y", 0),
                "compute_id": "local",
            }

            resp = self._post(
                f"{self.api}/projects/{self.project_id}/templates/{template_id}",
                payload,
            )
            self.nodes[name] = resp["node_id"]
            self.node_types[name] = ntype
            log.info("  + %-8s (type=%-8s template=%s)", name, ntype, template_name)

    # ==================================================================
    # Step 4 — Switch VLAN config (Part 2)
    # ==================================================================

    def _configure_switches(self) -> None:
        switch_cfg = self.topo.get("switch_config", {})
        if not switch_cfg:
            return

        log.info("--- Configuring VLANs ---")
        for sw_name, cfg in switch_cfg.items():
            node_id = self.nodes[sw_name]
            ports_mapping = []

            for pdef in cfg["ports"]:
                entry = {
                    "name": f"Ethernet{pdef['port']}",
                    "port_number": pdef["port"],
                    "type": pdef["type"],
                    "vlan": pdef["vlan"],
                }
                if pdef["type"] == "dot1q":
                    entry["ethertype"] = "0x8100"
                ports_mapping.append(entry)

            self._put(
                f"{self.api}/projects/{self.project_id}/nodes/{node_id}",
                {"properties": {"ports_mapping": ports_mapping}},
            )
            log.info("  * %-8s → %d ports configured", sw_name, len(ports_mapping))

    # ==================================================================
    # Step 5 — Links
    # ==================================================================

    def _create_links(self) -> None:
        log.info("--- Creating links ---")
        for link in self.topo["links"]:
            na, nb = link["node_a"], link["node_b"]
            pa, pb = link["port_a"], link["port_b"]

            payload = {
                "nodes": [
                    {"node_id": self.nodes[na], "adapter_number": pa[0], "port_number": pa[1]},
                    {"node_id": self.nodes[nb], "adapter_number": pb[0], "port_number": pb[1]},
                ]
            }
            self._post(f"{self.api}/projects/{self.project_id}/links", payload)
            log.info("  ~ %-6s [%d/%d] <-> %-6s [%d/%d]", na, pa[0], pa[1], nb, pb[0], pb[1])

    # ==================================================================
    # Step 6 — Start nodes, then upload configs
    # ==================================================================

    def _start_all(self) -> None:
        log.info("--- Starting all nodes ---")
        self.session.post(
            f"{self.api}/projects/{self.project_id}/nodes/start",
            json={},
        ).raise_for_status()

        # Docker containers need a moment to boot
        templates_cfg = self.topo["templates"]
        has_docker = any(
            tcfg.get("needs_daemons") for tcfg in templates_cfg.values()
        )
        if has_docker:
            log.info("Waiting 8s for Docker containers to boot...")
            time.sleep(8)
        else:
            time.sleep(2)

        log.info("All nodes started ✓")

    def _upload_configs(self) -> None:
        """Upload configs AFTER nodes are started (Docker filesystem must exist)."""
        configs = self.topo.get("configs", {})
        if not configs:
            return

        log.info("--- Uploading configs ---")
        templates_cfg = self.topo["templates"]

        for node_name, config_rel_path in configs.items():
            full_path = self.base_dir / config_rel_path
            if not full_path.exists():
                log.warning("  ! Config not found: %s", full_path)
                continue

            content = full_path.read_text()
            node_id = self.nodes[node_name]
            ntype = self.node_types[node_name]
            file_path = templates_cfg[ntype].get("config_path", "startup.vpc")

            self._upload_file(node_id, file_path, content)
            log.info("  > %-8s → %s", node_name, file_path)

            # FRR routers also need the daemons file
            if templates_cfg[ntype].get("needs_daemons"):
                self._upload_file(node_id, "/etc/frr/daemons", FRR_DAEMONS)
                log.info("  > %-8s → /etc/frr/daemons", node_name)

            # VLAN bridge routers need the bridge-setup script
            if templates_cfg[ntype].get("bridge_config_path"):
                bridge_rel = templates_cfg[ntype]["bridge_config_path"]
                # Per-node override via bridge_configs section
                bridge_configs = self.topo.get("bridge_configs", {})
                if node_name in bridge_configs:
                    bridge_rel = bridge_configs[node_name]
                bridge_full = self.base_dir / bridge_rel
                if bridge_full.exists():
                    self._upload_file(node_id, "/etc/frr/bridge-setup.sh", bridge_full.read_text())
                    log.info("  > %-8s → /etc/frr/bridge-setup.sh", node_name)

    def _upload_file(self, node_id: str, file_path: str, content: str) -> None:
        url = f"{self.api}/projects/{self.project_id}/nodes/{node_id}/files/{file_path}"
        resp = self.session.post(
            url, data=content, headers={"Content-Type": "application/octet-stream"}
        )
        resp.raise_for_status()

    def _reload_frr(self) -> None:
        """Restart FRR routers so they pick up the uploaded configs."""
        templates_cfg = self.topo["templates"]
        frr_nodes = [
            name for name, ntype in self.node_types.items()
            if templates_cfg.get(ntype, {}).get("needs_daemons")
        ]
        if not frr_nodes:
            return

        log.info("--- Restarting FRR nodes to apply configs ---")
        for name in frr_nodes:
            node_id = self.nodes[name]
            # Stop then start to trigger config reload
            self.session.post(
                f"{self.api}/projects/{self.project_id}/nodes/{node_id}/stop",
                json={},
            ).raise_for_status()
            time.sleep(1)
            self.session.post(
                f"{self.api}/projects/{self.project_id}/nodes/{node_id}/start",
                json={},
            ).raise_for_status()
            log.info("  ↻ %-8s restarted", name)

        log.info("Waiting 5s for FRR daemons to converge...")
        time.sleep(5)
        log.info("FRR routers ready ✓")

    # ==================================================================
    # Summary
    # ==================================================================

    def _print_summary(self) -> None:
        templates_cfg = self.topo["templates"]
        frr_nodes = [
            name for name, ntype in self.node_types.items()
            if templates_cfg.get(ntype, {}).get("needs_daemons")
        ]

        print()
        print("=" * 60)
        print(f"  Project : {self.topo['project_name']}")
        print(f"  Server  : {self.server}")
        print(f"  Nodes   : {len(self.nodes)}")
        print(f"  Links   : {len(self.topo['links'])}")
        print(f"  GUI     : {self.server}")
        print("=" * 60)

        if frr_nodes:
            print()
            print("FRR Routers — open Console in GNS3, then:")
            print("  vtysh              # enter Cisco-like CLI")
            print("  show ip route      # verify routing table")
            print("  show running-config")

        if "tests" in self.topo:
            print()
            print("Ping tests (run inside VPCS consoles):")
            for t in self.topo["tests"]:
                print(f"  {t['from']:>6} → {t['to']:<18}  # {t.get('desc', '')}")

        print()

    # ==================================================================
    # Helpers
    # ==================================================================

    def _resolve_template(self, name: str) -> str:
        if name in self._template_cache:
            return self._template_cache[name]
        for t in self._get(f"{self.api}/templates"):
            if t["name"] == name:
                self._template_cache[name] = t["template_id"]
                return t["template_id"]
        raise ValueError(f"Template '{name}' not found after provisioning")

    def _get(self, url: str) -> Any:
        r = self.session.get(url)
        r.raise_for_status()
        return r.json()

    def _post(self, url: str, data: dict | None = None) -> Any:
        r = self.session.post(url, json=data)
        r.raise_for_status()
        return r.json()

    def _put(self, url: str, data: dict) -> Any:
        r = self.session.put(url, json=data)
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deploy GNS3 topologies from YAML — with auto-provisioning",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s topologies/part1_routing.yaml
  %(prog)s topologies/part2_vlans.yaml --server http://10.0.0.5:3080
  %(prog)s topologies/part1_routing.yaml --clean -v
        """,
    )
    parser.add_argument("topology", help="Path to topology YAML file")
    parser.add_argument(
        "--server",
        default=os.environ.get("GNS3_SERVER", "http://gns3.orb.local:3080"),
        help="GNS3 server URL (default: $GNS3_SERVER or http://gns3.orb.local:3080)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("GNS3_TOKEN", ""),
        help="GNS3 API access token (default: $GNS3_TOKEN)",
    )
    parser.add_argument("--clean", action="store_true", help="Delete project before deploying")
    parser.add_argument("-v", "--verbose", action="store_true", help="Debug logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    deployer = GNS3Deployer(args.server, args.topology, token=args.token)

    if args.clean:
        deployer.cleanup()
        deployer = GNS3Deployer(args.server, args.topology, token=args.token)

    try:
        deployer.deploy()
    except requests.exceptions.ConnectionError:
        log.error("Cannot reach GNS3 server at %s — is it running?", args.server)
        sys.exit(1)
    except requests.exceptions.HTTPError as e:
        log.error("GNS3 API error: %s", e)
        if e.response is not None:
            log.error("Response: %s", e.response.text)
        sys.exit(1)
    except ValueError as e:
        log.error(str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
