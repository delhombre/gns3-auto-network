# =============================================================================
# GNS3 Auto Network — Makefile
# =============================================================================
# Usage:
#   make setup          Install Python deps in a venv
#   make part1          Deploy Part 1 (routage statique)
#   make part2          Deploy Part 2 (VLANs)
#   make all            Deploy both
#   make clean          Delete both projects from GNS3
#   make clean-part1    Delete Part 1 only
#   make clean-part2    Delete Part 2 only
# =============================================================================

PYTHON      := .venv/bin/python
PIP         := .venv/bin/pip
GNS3_SERVER ?= http://gns3.orb.local:3080
GNS3_TOKEN  ?= $(shell echo $$GNS3_TOKEN)
DEPLOY_ARGS  = --server $(GNS3_SERVER) --token $(GNS3_TOKEN)

.PHONY: all setup part1 part2 clean clean-part1 clean-part2 check help

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'

setup: .venv ## Install dependencies
.venv:
	python3 -m venv .venv
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt
	@echo "\n✓ Setup complete. Run: make part1"

check: setup ## Verify GNS3 server is reachable
	@$(PYTHON) -c "import requests; r = requests.get('$(GNS3_SERVER)/v3/version'); print(f'GNS3 Server: {r.json()[\"version\"]}') if r.ok else print('FAIL')"

part1: setup ## Deploy Part 1 — routage statique (65%)
	$(PYTHON) deploy.py topologies/part1_routing.yaml $(DEPLOY_ARGS) -v

part2: setup ## Deploy Part 2 — VLANs (35%)
	$(PYTHON) deploy.py topologies/part2_vlans.yaml $(DEPLOY_ARGS) -v

all: part1 part2 ## Deploy both parts

clean-part1: setup ## Delete Part 1 project
	$(PYTHON) deploy.py topologies/part1_routing.yaml $(DEPLOY_ARGS) --clean
	@echo "Part 1 cleaned"

clean-part2: setup ## Delete Part 2 project
	$(PYTHON) deploy.py topologies/part2_vlans.yaml $(DEPLOY_ARGS) --clean
	@echo "Part 2 cleaned"

clean: clean-part1 clean-part2 ## Delete both projects

