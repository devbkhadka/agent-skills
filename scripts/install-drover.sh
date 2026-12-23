#!/usr/bin/env bash
# Install the managed skills (and the agent-desk CLI) into a running drover environment container.
#
# Everything lands in the container's home volume (/home/agent), which `drover env up/update` keeps, so a
# drover update does not remove it; re-run this script to refresh after changing a skill.
#
#   scripts/install-drover.sh [--skill name]... [container]   # container defaults to the single running drover-<name>
#   scripts/install-drover.sh --skill smart-context-lite      # refresh only that skill (agent-desk CLI untouched)
#   EXCLUDE="a b" scripts/install-drover.sh      # override the mac-only skill list
#
# Host services (smart-context-lite on :4317, agent-desk on :4318) are reached via host.docker.internal.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
desk_src="${AGENT_DESK_SRC:-$HOME/projects/tools/agent-desk}"
toolgate_src="${TOOLGATE_SRC:-$HOME/projects/tools/toolgate}"
# Skills that need the Mac (mac-scheduler/Redis, Herdr panes driving host terminals).
EXCLUDE="${EXCLUDE:-scheduler terminal-agent-runner agent-herder}"

only=()
container=""
while [ $# -gt 0 ]; do
  case "$1" in
    --skill) [ $# -ge 2 ] || { echo "--skill needs a name" >&2; exit 1; }; only+=("$2"); shift 2 ;;
    -*) echo "Unknown option: $1" >&2; exit 1 ;;
    *) container="$1"; shift ;;
  esac
done
if [ -z "$container" ]; then
  found="$(docker ps --format '{{.Names}}' | grep -E '^drover-' | grep -vE -- '-(wg|auth)$' || true)"
  [ "$(printf '%s\n' "$found" | grep -c .)" -eq 1 ] || { echo "Pass the container name; running: ${found:-none}" >&2; exit 1; }
  container="$found"
fi
docker exec "$container" true

# Requested set: --skill names, else every skill not on the mac-only list. Dependencies (skills/<name>/dependencies.json)
# are added transitively with the same resolver `just install` uses, so an unknown name or a cycle fails here too.
requested=()
if [ "${#only[@]}" -gt 0 ]; then
  requested=("${only[@]}")
else
  for d in "$repo"/skills/*/; do
    n="$(basename "$d")"
    [ -f "$d/SKILL.md" ] || continue
    case " $EXCLUDE " in *" $n "*) continue ;; esac
    requested+=("$n")
  done
fi
closure="$(cd "$repo" && node --input-type=module -e '
  import { resolveClosure } from "./scripts/lib/skills.mjs";
  console.log((await resolveClosure(process.argv.slice(1))).join(" "));
' -- "${requested[@]}")" || exit 1
read -r -a skills <<< "$closure"
for n in "${skills[@]}"; do
  case " ${requested[*]} " in *" $n "*) ;; *) echo "  + $n (dependency)" ;; esac
done

export COPYFILE_DISABLE=1
echo "Installing ${#skills[@]} skills into $container"
tar -C "$repo/skills" --exclude __pycache__ --exclude node_modules --exclude '*.pyc' --exclude .DS_Store -cf - "${skills[@]}" |
  docker exec -i "$container" bash -c '
    set -e
    root=$HOME/.agents/skills
    mkdir -p "$root" "$HOME/.claude/skills" "$HOME/.codex/skills"
    tmp=$(mktemp -d); tar --warning=no-unknown-keyword -C "$tmp" -xf -
    for s in $(ls "$tmp"); do
      rm -rf "$root/$s"; mv "$tmp/$s" "$root/$s"
      for a in .claude .codex; do ln -sfn "$root/$s" "$HOME/$a/skills/$s"; done
    done
    rm -rf "$tmp"'

if [ "${#only[@]}" -gt 0 ]; then
  echo "Skipping agent-desk CLI and env setup (--skill given)"; exit 0
fi

if [ -f "$desk_src/dist/delivery/cli/main.js" ]; then
  echo "Installing agent-desk CLI from $desk_src"
  tar -C "$desk_src" --exclude 'dist/web' --exclude '*.map' -cf - dist package.json |
    docker exec -i "$container" bash -c '
      set -e
      d=$HOME/.local/share/agent-desk
      rm -rf "$d"; mkdir -p "$d" "$HOME/.local/bin"; tar --warning=no-unknown-keyword -C "$d" -xf -
      printf "#!/bin/sh\nexec node %s/dist/delivery/cli/main.js \"\$@\"\n" "$d" > "$HOME/.local/bin/agent-desk"
      chmod +x "$HOME/.local/bin/agent-desk"'
else
  echo "agent-desk CLI not found at $desk_src (set AGENT_DESK_SRC); skipping" >&2
fi

if [ -f "$toolgate_src/packages/cli/bin/toolgate.mjs" ]; then
  echo "Installing toolgate CLI from $toolgate_src"
  docker exec -i "$container" bash -c '
    set -e
    mkdir -p "$HOME/.local/bin"
    cat > "$HOME/.local/bin/toolgate"
    chmod +x "$HOME/.local/bin/toolgate"' < "$toolgate_src/packages/cli/bin/toolgate.mjs"
else
  echo "toolgate CLI not found at $toolgate_src (set TOOLGATE_SRC); skipping" >&2
fi

# The quick-prompt port is machine-local (see quick_prompt_server.py); without it the client URL is not written.
qp_port="${QUICK_PROMPT_PORT:-$(cat "${QUICK_PROMPT_HOME:-$HOME/.quick-prompt}/port" 2>/dev/null || true)}"
docker exec -e QP_PORT="$qp_port" "$container" bash -c '
  set -e
  mkdir -p "$HOME/.config/agent-skills"
  cat > "$HOME/.config/agent-skills/env" <<EOF
# Written by agent-skills/scripts/install-drover.sh: local services live on the Mac host.
export CE_URL=http://host.docker.internal:4317
export AGENT_DESK_URL=http://host.docker.internal:4318
EOF
  [ -z "$QP_PORT" ] || echo "export QUICK_PROMPT_URL=http://host.docker.internal:$QP_PORT" >> "$HOME/.config/agent-skills/env"
  line="[ -f ~/.config/agent-skills/env ] && . ~/.config/agent-skills/env"
  grep -qxF "$line" "$HOME/.bashrc" || echo "$line" >> "$HOME/.bashrc"'

echo "Done. Open a new shell in the container (or: . ~/.config/agent-skills/env)."
