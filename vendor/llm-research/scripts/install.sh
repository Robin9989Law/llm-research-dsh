#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GEMINI_HOME="${GEMINI_HOME:-${HOME}/.gemini}"
PLUGIN_DST="${GEMINI_HOME}/config/plugins/llm-research"
RULES_DST_DIR="${GEMINI_HOME}/config/rules"
RULE_SRC="${REPO_ROOT}/global-rules/epistemic-discipline.md"
RULE_DST="${RULES_DST_DIR}/epistemic-discipline.md"
BACKUP_DIR="${GEMINI_HOME}/config/rules-backups"

if [ ! -f "${RULE_SRC}" ]; then
  echo "Error: Global rule source not found: ${RULE_SRC}" >&2
  exit 1
fi

mkdir -p "${PLUGIN_DST}" "${RULES_DST_DIR}"

if ! [ "${REPO_ROOT}" -ef "${PLUGIN_DST}" ]; then
  rsync -a --delete --delete-excluded \
    --exclude='.git' \
    --exclude='.gitignore' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='*.pyo' \
    --exclude='*.pyd' \
    --exclude='.pytest_cache' \
    --exclude='.DS_Store' \
    --exclude='.install-meta.json' \
    "${REPO_ROOT}/" "${PLUGIN_DST}/"
  echo "Installed plugin to ${PLUGIN_DST}"
  echo "Tip: If updating an active session, refresh 'llm-research_dashboard' in Antigravity's MCP Servers settings."
else
  echo "Plugin already running from ${PLUGIN_DST}"
fi

if [ -e "${RULE_DST}" ] || [ -L "${RULE_DST}" ]; then
  if [ -f "${RULE_DST}" ] && cmp -s "${RULE_SRC}" "${RULE_DST}"; then
    echo "Global rule already up to date: ${RULE_DST}"
  else
    mkdir -p "${BACKUP_DIR}"
    BACKUP="${BACKUP_DIR}/epistemic-discipline.md.bak.$(date +%Y%m%d%H%M%S)"
    mv "${RULE_DST}" "${BACKUP}"
    cp "${RULE_SRC}" "${RULE_DST}"
    echo "Backed up existing rule to ${BACKUP} and updated ${RULE_DST}"
  fi
else
  cp "${RULE_SRC}" "${RULE_DST}"
  echo "Installed global rule to ${RULE_DST}"
fi

UPDATE_SCRIPT="${SCRIPT_DIR}/update_plugin.py"
if [ -f "${UPDATE_SCRIPT}" ] && command -v python3 >/dev/null 2>&1; then
  python3 "${UPDATE_SCRIPT}" \
    --write-install-meta \
    --source-root "${REPO_ROOT}" \
    --plugin-dst "${PLUGIN_DST}" \
    --gemini-home "${GEMINI_HOME}" \
    --branch "${LLM_RESEARCH_BRANCH:-main}"
fi

if command -v agy >/dev/null 2>&1; then
  agy plugin validate "${PLUGIN_DST}" --strict
else
  echo "Note: 'agy' CLI not found in PATH; skipped agy plugin validate."
fi
