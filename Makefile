.PHONY: help backend-install backend-test frontend-install frontend-check frontend-build

API_DIR := services/api
WEB_DIR := apps/web

ifeq ($(OS),Windows_NT)
	PYTHON_BIN := python
	VENV_PYTHON := $(API_DIR)/.venv/Scripts/python.exe
	VENV_PIP := $(API_DIR)/.venv/Scripts/pip.exe
	VENV_PYTEST := $(API_DIR)/.venv/Scripts/pytest.exe
	VENV_RUFF := $(API_DIR)/.venv/Scripts/ruff.exe
else
	PYTHON_BIN := python3
	VENV_PYTHON := $(API_DIR)/.venv/bin/python
	VENV_PIP := $(API_DIR)/.venv/bin/pip
	VENV_PYTEST := $(API_DIR)/.venv/bin/pytest
	VENV_RUFF := $(API_DIR)/.venv/bin/ruff
endif

help:
	@echo "Twiggy Genie — Phase 01 Commands"
	@echo "  make backend-install   Create services/api/.venv and install API + dev dependencies"
	@echo "  make backend-test      Run backend pytest suite and ruff check"
	@echo "  make frontend-install  Install frontend npm dependencies (clean lockfile install)"
	@echo "  make frontend-check    Run strict TypeScript check for apps/web"
	@echo "  make frontend-build    Run Next.js production build for apps/web"
	@echo ""
	@echo "Note: Requires GNU Make. On Windows without Make, use the PowerShell commands"
	@echo "documented in docs/DEVELOPMENT_SETUP.md."

backend-install:
	$(PYTHON_BIN) -m venv $(API_DIR)/.venv
	$(VENV_PIP) install -e "$(API_DIR)[dev]"

backend-test:
	$(VENV_PYTEST) $(API_DIR)/tests
	$(VENV_RUFF) check $(API_DIR)/app $(API_DIR)/tests

frontend-install:
	npm --prefix $(WEB_DIR) ci

frontend-check:
	npm --prefix $(WEB_DIR) run typecheck

frontend-build:
	npm --prefix $(WEB_DIR) run build
