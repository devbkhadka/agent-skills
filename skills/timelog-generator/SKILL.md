---
name: timelog-generator
description: "Generate concise daily Git-based time logs or deterministic monthly Jira worklog CSVs, grouped by ticket or feature."
trigger: /timelog
---

# /timelog — Time Log Generator

Extracts Git history across project repositories and worktrees, deduplicates commits by SHA, groups work by ticket or feature, and normalizes each logged weekday to exactly 8h in 0.5h increments.

## Usage

```bash
/timelog                                                      # scan ~/projects/incyt for recent commits
/timelog <path>                                               # scan specific project folder
/timelog <path> --since <date>                                # scan commits since YYYY-MM-DD
/timelog <path> --since <date> --until <date>                # inclusive author-date range
/timelog <path> --author <name-or-email>                     # repeat for multiple Git identities
/timelog <path> --exclude-co-author <name-or-email>          # exclude commits co-authored by pattern
/timelog <path> --weekend-target <friday|monday>             # shift Saturday/Sunday logs
/timelog <path> --dry-run                                     # show what would be processed without writing
/timelog --jira-monthly                                       # export the current month's Jira worklogs as CSV
/timelog --jira-monthly --month 2026-07                       # export a specific month
```

## Default Incyt Scan Scope

For Git-based estimates, the default scan scope is explicitly configured through `TIMELOG_TARGETS` so the agent does not fall back to its current working directory and miss a project:

```bash
export TIMELOG_TARGETS="$HOME/projects/repo-a:$HOME/projects/repo-b"
```

`TIMELOG_TARGETS` is colon-delimited. The bundled `run.sh` uses the two paths above when the variable is unset; use repeated `--target <path>` flags to override the list for one run. Always state the exact folders and repositories found in the generated-report summary.

---

## Weekend Handling Rule (MANDATORY)

> [!IMPORTANT]
> **Agent Directive on Weekend Commits**:
> Whenever commits on weekends (Saturday or Sunday) are detected during a run, the agent **MUST ALWAYS ask the user** how they want weekend work allocated:
> - **Option 1**: Shift weekend logs to **Previous Friday**
> - **Option 2**: Shift weekend logs to **Following Monday**
>
> Pass `--weekend-target friday` or `--weekend-target monday` according to the user's choice. Weekend dates are not rendered as standalone headers; their tickets and work items roll into the chosen weekday.

---

## Directory Structure & Storage Constraints

All generated files and state data **MUST** be placed directly under the `data/` directory. The contents of `data/` are git-ignored with `.gitkeep` files preserved.

```
data/
├── daily-summaries/
│   ├── 2026-08-daily-time-log.md
│   └── 2026-07-daily-time-log.md
├── scan-results/
│   ├── 2026-08-scan-result.json
│   └── 2026-07-scan-result.json
├── monthly-worklogs/
│   └── 2026-08-jira-hour-log.csv
└── states/
    ├── .extracted.json
    ├── .inferred.json
    ├── .timelog_last_run.json
    ├── run.log
    └── timelog_summary.md
```

### Folder Responsibilities

1. **`data/daily-summaries/`**:
   - Contains monthly daily time logs named `YYYY-MM-daily-time-log.md`.
   - Formatted in plain English grouped by date (ascending) with clean bullet points and quantized hours.

2. **`data/scan-results/`**:
   - Contains machine-readable scan data named `YYYY-MM-scan-result.json`.
   - Stores raw commit metadata, shas, authors, timestamps, and weekend mapping.

3. **`data/states/`**:
    - Used by the skill to store execution state, run logs, cached checkpoints, and summaries.

4. **`data/monthly-worklogs/`**:
   - Contains deterministic Jira exports named `YYYY-MM-jira-hour-log.csv`.
   - Each row is one worklog date and Jira issue, with that ticket's hours and the overall `daily_total_hours` for verification. Rows are ordered by date, then ticket.

---

## Monthly Jira Worklog CSV Branch

Use this branch when the user asks for a monthly Jira time, hour, or worklog report. It is separate from Git commit inference: Jira's recorded worklogs are the source of truth, and the default period is the current calendar month.

1. The exporter automatically loads Jira credentials from `.env` in the working directory or its parents, then from the skill directory, without overriding already-exported environment values. Use `JIRA_USER`, `JIRA_EMAIL`, `JIRA_ACCOUNT_ID`, or `JIRA_USERNAME` for the identity to match. Alternatively, pass an account ID, username, email, or display name with `--author`. Use `--env-file <path>` to select one exact file.
2. Run the deterministic exporter from this skill directory:

   ```bash
   python3 scripts/jira_monthly_worklog_csv.py
   # or: python3 scripts/jira_monthly_worklog_csv.py --month 2026-07 --author 'user@example.com'
   ```

   It first uses this narrow JQL to find candidate tickets, then reads each candidate's raw worklogs and sums only logs by the requested user whose `started` date falls in the target month:

   ```jql
   worklogAuthor = currentUser() AND worklogDate >= "YYYY-MM-01" AND worklogDate <= "YYYY-MM-DD"
   ```

3. Verify `data/monthly-worklogs/YYYY-MM-jira-hour-log.csv` exists, has the exact year and month in its filename, and includes only the requested author's worklogs. Check the `worklog_date` → `issue_key` grouping and report its path and the total of the `hours` column.

The installed Jira CLI exposes raw issue search (`jira issue list --jql ... --raw`) and raw issue views, but its worklog command only adds logs; it has no worklog-list command. The JQL-first flow therefore avoids fetching unrelated issues, and the exporter paginates issue-search results. It refuses to create a possibly incomplete report if Jira returns a truncated worklog list; use Jira's paginated `GET /rest/api/2/issue/{issueIdOrKey}/worklog` endpoint in that case.

---

## Daily Time Log Output Format (`data/daily-summaries/YYYY-MM-daily-time-log.md`)

The LLM and generator **MUST strictly adhere** to the following format.

### Format Rules

1. **Date Header**: a level-2 Markdown heading, `## Month DD, YYYY` (e.g. `## March 01, 2026`, `## August 14, 2026`), ordered **ascending** (chronological order, earlier day first). When generating reports for partial date ranges, existing date blocks are preserved and new estimations are merged and appended in order.
2. **Item Header**: a level-3 Markdown heading, `### <Ticket id> or <short summary>: <hours>h` (e.g. `### PROJ-1234: 5.5h`, `### PROJ-1020: 2h`, `### Device Simulation for Rain: 0.5h`). This makes both dates and work items available in the IDE document outline.
3. **Hour Quantization**:
   - Hours MUST always be multiples of at least half an hour (`0.5h`, `1h`, `1.5h`, `2h`, `2.5h`, `3h`, etc.). Non-half-hour fractions (like `2.6h`) are strictly forbidden.
   - Formatted as an integer when whole (`2h`, `4h`) or with one decimal when half (`2.5h`, `0.5h`).
   - Total hours per working day MUST equal exactly **8h**.
4. **Bullet Points**:
   - Indented by 2 spaces (`  - `).
   - Write one or two plain-English sentences for the ticket as a whole. Lead with the latest progress or result and name the part of the product it affects. Add the blocker, decision, rework, testing, or release step that helps explain the time spent, where supported by the evidence. Use a short second bullet when it makes a separate outcome easier to read.
   - Combine commits that contributed to the same outcome. Skip routine chores, formatting, and internal cleanup. A short phrase such as “also made minor layout and wording adjustments” is enough when the adjustments matter to the reviewer. Keep a small fix if it affected customers or unblocked delivery.
   - Use verbs that reflect the actual stage: investigated, implemented, verified, submitted for review, or released. Replace implementation names and acronyms with behaviour the product team can recognise. Include a specific blocker and its effect when they are known.
5. **No Markdown Clutter**:
   - Use only the required level-2 date and level-3 item headings—no document title, hourly subtotal tables, or commit count annotations.
   - Blank lines separate ticket items and dates.

### Example

```markdown
## October 16, 2026

### IN-2569: 5h
  - Ran the full mobile test suite and fixed issues it uncovered. Submitted the app to Google Play and Apple’s App Store for review.

### IN-2663: 3h
  - Investigated the rise in map costs, identified likely causes, and outlined changes to reduce unnecessary map loads.
```

---

## Execution Instructions

When running the skill:

1. **Scope and authors**:
   - Scan the requested workspace root so nested repositories and worktrees are included. Do not scan only the current repository unless that is the requested scope.
   - Inspect date-range commit authors before generating the report. If the same person uses multiple Git identities, pass each via a repeated `--author` argument. Prefer a shared author name when it reliably covers the identities.
   - Commits with a `Co-authored-by:` / `Co-Authored-By:` trailer matching any pattern in `TIMELOG_EXCLUDE_CO_AUTHORS` (comma-separated names/emails, set in `.env`) or `--exclude-co-author` are excluded during extraction. Never hardcode identities in the skill.
   - Date boundaries are inclusive and use the author date. Scan all refs, nested repositories, and registered worktrees, including detached heads. Keep each distinct SHA in the scan evidence.
2. **Weekend Check & Prompt**:
   - Detect weekend commits using author dates. If any exist, ask the user whether to shift them to Previous Friday or Following Monday before generating output.
3. **Execute Orchestrator**:
   ```bash
   TIMELOG_TARGETS="$HOME/projects/repo-a:$HOME/projects/repo-b" \
     bash run.sh --since <YYYY-MM-DD> --until '<YYYY-MM-DD 23:59:59>' \
     --author '<name-or-email>' --weekend-target <friday|monday> \
     --jira-env-file /path/to/.env.local
   ```
   Repeat `--author` for each separate identity. Supply `--jira-env-file` when Jira credentials are available so the Jira CLI can look up candidate titles. Local scans also work with Git evidence alone.
4. **Review coverage and ticket matches**:
   - Review the full subjects and bodies in the scan JSON for distinct changes, especially customer-facing fixes, release blockers, investigations, and verification. Use the scan JSON to verify that meaningful work was captured and assigned to the right ticket. Combine related commits when they tell the same story. Keep the full commit evidence in the scan JSON and write the reviewer-facing comment at ticket level.
   - Check explicit keys against Jira titles and the actual change. A parent, a related issue mentioned in the body, or a feature branch that inherited the commit can point to the wrong issue. For ambiguous or untagged commits, use Jira CLI search for the affected flow and inspect plausible issues with `jira issue view KEY --raw` using the same `.env.local` token. Check platform, affected flow, ticket scope, and child issues. Review related commits together when they describe the same change. Save supported corrections in `data/states/ticket-map.json`, a local JSON object mapping each full commit SHA to its reviewed Jira key. Use `--ticket-map <path>` to select another map. The daily draft labels unresolved work “Ticket to confirm” and the summary lists the supporting evidence.
   - Keep each resolved Jira ticket as a separate entry. Use the eight-hour allocation as a rough split. Prioritise coverage and correct tickets when reviewing it.
5. **Verify Generated Files**:
   - Check `data/daily-summaries/YYYY-MM-daily-time-log.md`
   - Check `data/scan-results/YYYY-MM-scan-result.json`
   - Check `data/states/timelog_summary.md`
   - Verify every rendered weekday totals exactly 8h and no weekend date appears as a standalone header.
   - Use the generated bullets as a shortlist. Review them against the full scan evidence and combine them into a short ticket update. Check that a product reviewer can see what moved forward and what explains the time spent.
6. **Display Summary**: State the exact workspace roots scanned, identities used, total hours, and provide links to the generated files in `data/`.
