#!/usr/bin/env python3
"""
timelog_extract.py - Deterministic git extraction for time-log data

Extracts commits authored by TARGET_AUTHOR_EMAIL, deduplicates across
git worktrees/clones by commit SHA and canonical repository, and extracts
accurate ticket IDs from commit messages and containing branches.
"""

import subprocess
import json
import sys
import argparse
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Dict, Any, Set
import re
import logging
import os

TICKET_PATTERN = r"(?<![\w-])[A-Z][A-Z0-9]*-[1-9][0-9]*(?![\w])"

# Configuration
def _load_env() -> None:
    current = Path.cwd().resolve()
    candidate_paths = [
        current / ".env",
        *(parent / ".env" for parent in current.parents),
        Path(__file__).resolve().parent / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ]
    for env_path in candidate_paths:
        if env_path.is_file():
            for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].lstrip()
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k:
                    os.environ.setdefault(k, v.strip().strip("'\""))
            break

_load_env()
DEFAULT_AUTHOR_PATTERN = os.environ.get("TARGET_AUTHOR_EMAIL", "")
DEFAULT_EXCLUDED_CO_AUTHORS = [
    p.strip()
    for p in os.environ.get("TIMELOG_EXCLUDE_CO_AUTHORS", "").split(",")
    if p.strip()
]

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)


def log_to_file(log_file: Optional[Path], message: str):
    logger.info(message)
    if log_file:
        with open(log_file, "a") as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")


def get_canonical_repo_name(repo_path: Path) -> str:
    """Get canonical repository name from git remote or folder name."""
    try:
        remote = subprocess.check_output(
            ["git", "-C", str(repo_path), "config", "--get", "remote.origin.url"],
            stderr=subprocess.DEVNULL,
            text=True
        ).strip()
        if remote:
            # Extract name from url: git@github.com:org/repo.git or https://.../repo
            clean = remote.rstrip("/").removesuffix(".git")
            repo_name = clean.split("/")[-1].split(":")[-1]
            if repo_name:
                return repo_name
    except Exception:
        pass
    
    # Fallback: strip worktree suffixes
    name = repo_path.name
    name = re.sub(r"-(?:worktree|slot-\d+).*$", "", name, flags=re.IGNORECASE)
    return name


def ticket_keys(text: str, *, branch: bool = False) -> list[str]:
    """Read Jira-shaped keys without matching parts of product identifiers."""
    if branch:
        # Branch prefixes/suffixes commonly use hyphens around a lowercase key.
        matches = re.findall(r"(?:^|[/_-])([A-Z][A-Z0-9]*-[1-9][0-9]*)(?=$|[/_-])", text, re.IGNORECASE)
        return sorted({key.upper() for key in matches})
    return sorted(set(re.findall(TICKET_PATTERN, text)))


def commit_ticket_evidence(message: str) -> tuple[str, dict[str, list[str]]]:
    subject, _, body = message.partition("\n")
    evidence = {
        "subject": ticket_keys(subject),
        "trailer": ticket_keys("\n".join(re.findall(
            r"^(?:Jira|Ticket|Issue)\s*:\s*(.+)$", body, flags=re.MULTILINE | re.IGNORECASE
        ))),
        "body": ticket_keys(body),
    }
    primary = set(evidence["subject"] + evidence["trailer"])
    return (next(iter(primary)) if len(primary) == 1 else ""), evidence


def is_excluded_co_authored(message: str, excluded_co_authors: List[str]) -> bool:
    """Return True if the commit message contains a Co-authored-by trailer matching any excluded pattern."""
    if not message or not excluded_co_authors:
        return False
    lowered_patterns = [p.lower() for p in excluded_co_authors if p.strip()]
    if not lowered_patterns:
        return False
    for raw_line in message.splitlines():
        match = re.match(r"^\s*\**\s*co-authored-by\s*:\s*(.+)$", raw_line, flags=re.IGNORECASE)
        if match:
            trailer_value = match.group(1).lower()
            if any(pat in trailer_value for pat in lowered_patterns):
                return True
    return False


def estimate_hours(files_changed: int, lines_added: int, lines_removed: int, message_length: int, is_merge: bool) -> float:
    """Deterministic heuristic for commit weight estimation."""
    base = 0.5
    files_factor = min(1.0 + (files_changed / 5.0), 2.0) if files_changed > 0 else 1.0
    total_lines = lines_added + lines_removed
    lines_factor = min(1.0 + (total_lines / 400.0), 1.5) if total_lines > 0 else 1.0
    
    if message_length > 100:
        complexity = 1.2
    elif message_length < 20:
        complexity = 0.7
    else:
        complexity = 1.0
    
    merge_factor = 0.1 if is_merge else 1.0
    total = base * files_factor * lines_factor * complexity * merge_factor
    return max(0.25, min(total, 8.0))


def get_commits_for_repo(
    repo_path: Path,
    canonical_repo: str,
    seen_shas: Set[str],
    author_patterns: List[str],
    since_date: Optional[str] = None,
    until_date: Optional[str] = None,
    excluded_co_authors: Optional[List[str]] = None
) -> List[Dict[str, Any]]:
    """Extract unique commits for repository."""
    commits = []
    if excluded_co_authors is None:
        excluded_co_authors = DEFAULT_EXCLUDED_CO_AUTHORS
    
    cmd = [
        "git", "-C", str(repo_path), "log", "--all", "-z",
        "--format=%H%x00%an%x00%ae%x00%aI%x00%P%x00%B",
    ]
    cmd.extend(f"--author={pattern}" for pattern in author_patterns)
    head = subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "--verify", "--quiet", "HEAD"],
        capture_output=True, text=True,
    )
    if head.returncode == 0:
        cmd.append(head.stdout.strip())

    # Git's date filters use committer time. Walk the refs and compare author dates
    # so rebases, imports, and clock differences cannot exclude in-range work.
    try:
        output = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True, errors="replace")
    except subprocess.CalledProcessError:
        logger.warning(f"Failed to get commits from {repo_path}")
        return []

    records = output.split("\x00")
    since_day = since_date[:10] if since_date else None
    until_day = until_date[:10] if until_date else None
    for i in range(0, len(records) - 1, 6):
        sha, author, email, date, parents, message = records[i:i + 6]
        message = message.strip()

        if not sha or not date or sha in seen_shas:
            continue

        author_day = date[:10]
        if (since_day and author_day < since_day) or (until_day and author_day > until_day):
            continue
        
        # Mark SHA as seen across all worktrees
        seen_shas.add(sha)

        if is_excluded_co_authored(message, excluded_co_authors):
            continue
        
        is_merge = len(parents.split()) > 1
        files_changed = lines_added = lines_removed = 0
        if not is_merge:
            diff_result = subprocess.run(
                ["git", "-C", str(repo_path), "diff-tree", "--root", "-r", "--no-commit-id", "--numstat", sha],
                capture_output=True,
                text=True,
                errors="replace",
            )
            for line in diff_result.stdout.splitlines():
                added, removed, _ = line.split("\t", 2)
                files_changed += 1
                lines_added += int(added) if added != "-" else 0
                lines_removed += int(removed) if removed != "-" else 0

        ticket, evidence = commit_ticket_evidence(message)
        if not ticket:
            try:
                refs = subprocess.check_output(
                    ["git", "-C", str(repo_path), "for-each-ref", "--contains", sha,
                     "--format=%(refname:short)", "refs/heads", "refs/remotes"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    errors="replace",
                )
            except subprocess.CalledProcessError:
                # A broken ref must not drop the commit or stop the scan.
                logger.warning(f"Failed to read branches containing {sha[:12]} in {repo_path}")
                refs = ""
            evidence["branch"] = sorted({key for ref in refs.splitlines() for key in ticket_keys(ref, branch=True)})

        # Estimate hours
        hours = estimate_hours(files_changed, lines_added, lines_removed, len(message), is_merge)
        
        commit = {
            "sha": sha,
            "author": author,
            "email": email,
            "date": date,
            "message": message,
            "ticket_id": ticket,
            "ticket_evidence": evidence,
            "is_merge": is_merge,
            "files_changed": files_changed,
            "lines_added": lines_added,
            "lines_removed": lines_removed,
            "estimated_hours": hours,
            "repository": canonical_repo,
            "repository_path": str(repo_path)
        }
        
        commits.append(commit)
    
    return commits


def main():
    parser = argparse.ArgumentParser(description="Extract commits for time logging")
    parser.add_argument(
        "--target",
        action="append",
        dest="targets",
        help="Repository root to scan; may be supplied more than once"
    )
    parser.add_argument("--output", default="data/states/.extracted.json", help="Output file")
    parser.add_argument("--log", help="Log file")
    parser.add_argument("--since", help="Since date (YYYY-MM-DD)")
    parser.add_argument("--until", help="Until date (YYYY-MM-DD)")
    parser.add_argument(
        "--author",
        action="append",
        dest="author_patterns",
        help="Git author name or email pattern; may be supplied more than once"
    )
    parser.add_argument(
        "--exclude-co-author",
        action="append",
        dest="exclude_co_authors",
        help="Co-author name or email pattern to exclude; may be supplied more than once"
    )
    
    args = parser.parse_args()
    
    output = Path(args.output)
    log_file = Path(args.log) if args.log else None
    raw_targets = args.targets or [p for p in os.environ.get("TIMELOG_TARGETS", ".").split(":") if p] or ["."]
    targets = [Path(target).expanduser() for target in raw_targets]
    
    output.parent.mkdir(parents=True, exist_ok=True)
    
    for target in targets:
        if not target.is_dir():
            logger.error(f"Target path not found: {target}")
            sys.exit(1)

    log_to_file(log_file, "Starting extraction from: " + ", ".join(str(target) for target in targets))
    author_patterns = args.author_patterns or ([DEFAULT_AUTHOR_PATTERN] if DEFAULT_AUTHOR_PATTERN else [])
    if author_patterns:
        log_to_file(log_file, f"Filtering commits by author: {', '.join(author_patterns)}")
    else:
        log_to_file(log_file, "No author filter specified; extracting commits for all authors.")
    excluded_co_authors = list(DEFAULT_EXCLUDED_CO_AUTHORS)
    if args.exclude_co_authors:
        for pat in args.exclude_co_authors:
            if pat not in excluded_co_authors:
                excluded_co_authors.append(pat)
    if excluded_co_authors:
        log_to_file(log_file, f"Excluding commits co-authored by: {', '.join(excluded_co_authors)}")
    
    def find_git_repos(search_target: Path) -> List[Path]:
        found = []
        skip_dirs = {".git", "node_modules", "build", "dist", ".next", ".turbo", "venv", ".venv", "__pycache__"}
        for root, dirs, files in os.walk(search_target):
            if ".git" in dirs or ".git" in files or ({"HEAD", "objects", "refs"} <= set(dirs + files)):
                found.append(Path(root))
            dirs[:] = [d for d in dirs if d not in skip_dirs]
        return sorted(found)

    repos_by_path: Dict[str, Path] = {}
    for target in targets:
        for repo in find_git_repos(target):
            repos_by_path[str(repo.resolve())] = repo
    # Registered worktrees can be outside the scanned folders or detached.
    for repo in list(repos_by_path.values()):
        result = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list", "--porcelain", "-z"],
            capture_output=True, text=True,
        )
        for field in result.stdout.split("\x00"):
            if field.startswith("worktree "):
                path = Path(field.removeprefix("worktree "))
                if path.is_dir():
                    repos_by_path[str(path.resolve())] = path
    repos = [repos_by_path[path] for path in sorted(repos_by_path)]

    if not repos:
        logger.error("No git repositories found in the configured targets")
        sys.exit(1)

    log_to_file(log_file, f"Found {len(repos)} repository directories/worktrees")
    
    all_commits = []
    seen_shas: Set[str] = set()
    
    for repo_path in sorted(repos):
        canonical_repo = get_canonical_repo_name(repo_path)
        log_to_file(log_file, f"Scanning {repo_path.name} (canonical: {canonical_repo})")
        
        commits = get_commits_for_repo(
            repo_path,
            canonical_repo,
            seen_shas,
            author_patterns,
            args.since,
            args.until,
            excluded_co_authors,
        )
        all_commits.extend(commits)
        
        log_to_file(log_file, f"  Extracted {len(commits)} unique commits")
    
    with open(output, "w") as f:
        json.dump(all_commits, f, indent=2)
    
    log_to_file(log_file, "Extraction complete")
    print(f"EXTRACTED: {len(all_commits)} unique commits across canonical repositories")


if __name__ == "__main__":
    main()
