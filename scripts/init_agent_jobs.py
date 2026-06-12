#!/usr/bin/env python3
"""
Generate autonomous agent job scripts and launchd plists for a domain repo.

Produces four files in <output-dir>/:
  run-agent.sh                        — 2am implementation job
  review-agent.sh                     — 4am Copilot review job
  com.<label-prefix>.agent.run.plist  — launchd plist for run-agent
  com.<label-prefix>.agent.review.plist — launchd plist for review-agent

Usage:
  python scripts/init_agent_jobs.py \\
    --repo-name   aios-domain-example \\
    --repo-path   /path/to/aios-domain-example \\
    --github-repo owner/aios-domain-example \\
    --label-prefix com.example.myagent \\
    --log-dir-name myagent-logs \\
    --output-dir   /path/to/aios-domain-example/scripts

Optional:
  --run-hour     INT   Hour for implementation job (default: 2)
  --review-hour  INT   Hour for review job (default: 4)
  --user-home    PATH  User home dir (default: current user's home via Path.home())
  --max-turns    INT   Claude --max-turns for implementation (default: 50)
  --watchdog-sec INT   Kill Claude session after N seconds (default: 1800)
"""

import argparse
import textwrap
from pathlib import Path


def run_agent_sh(cfg: dict) -> str:
    return textwrap.dedent(f"""\
        #!/bin/bash
        # {cfg['repo_name']} — autonomous implementation agent.
        # Called by launchd nightly at {cfg['run_hour']}am, or manually at any time.
        # Guards prevent work from piling up while PRs are open for human review.
        #
        # Usage:
        #   bash scripts/run-agent.sh
        #   launchctl start {cfg['label_prefix']}.agent.run

        set -euo pipefail

        REPO_DIR="{cfg['repo_path']}"
        GITHUB_REPO="{cfg['github_repo']}"
        LOG_DIR="{cfg['user_home']}/Library/Logs/{cfg['log_dir_name']}"
        LOG_FILE="$LOG_DIR/session-$(date +%Y%m%d-%H%M%S).log"

        mkdir -p "$LOG_DIR"
        exec > >(tee -a "$LOG_FILE") 2>&1

        log() {{ echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }}

        log "=== {cfg['repo_name']} implementation agent starting ==="

        cd "$REPO_DIR"

        git checkout develop
        git pull origin develop
        git fetch --all

        # Guard 1: open feature PR waiting for human review
        open_feature_prs=$(gh pr list --base integration --state open --json number --jq length 2>/dev/null || echo "0")
        if [ "$open_feature_prs" -gt "0" ]; then
          log "Open feature PR found — waiting for human to review and merge. Skipping session."
          exit 0
        fi

        # Guard 2: open promotion PR (integration→develop)
        open_promotion_prs=$(gh pr list --base develop --head integration --state open --json number --jq length 2>/dev/null || echo "0")
        if [ "$open_promotion_prs" -gt "0" ]; then
          log "Promotion PR (integration→develop) is open — waiting for human to merge. Skipping session."
          exit 0
        fi

        # Action 1: promote if integration is ahead of develop
        commits_to_promote=$(git log origin/develop..origin/integration --oneline 2>/dev/null | wc -l | tr -d ' ')
        if [ "$commits_to_promote" -gt "0" ]; then
          log "Merged feature on integration ($commits_to_promote commits ahead of develop) — opening promotion PR"
          gh pr create \\
            --base develop \\
            --head integration \\
            --title "promote: integration → develop" \\
            --body "Automated promotion PR. All feature PRs on this batch have been merged to integration and reviewed." \\
            || log "Promotion PR creation failed — may already exist"
          log "Promotion PR created. Waiting for human to merge."
          exit 0
        fi

        # Action 2: implement next pending phase
        log "No pending PRs — starting implementation session"

        claude --dangerously-skip-permissions --max-turns {cfg['max_turns']} --print "$(cat <<'PROMPT'
        Read CLAUDE.md and context/project_status.md fully to orient yourself.

        Then follow this logic:

        1. Find the FIRST phase in project_status.md that is NOT marked (COMPLETE) and has
           at least one unchecked AC item [ ]. If all phases are (COMPLETE), print
           "All phases complete — nothing to implement." and stop.

        2. Branch from develop:
           git checkout develop && git pull origin develop
           git checkout -b feature/phase-<N>-<slug>

        3. Implement the phase fully — all AC satisfied, all tests passing (pytest -v).
           Verify no cloud AI imports in src/:
           grep -r "import anthropic|from anthropic" src/ && echo "FAIL" || echo "OK"

        4. Commit all changes, then push the branch:
           git push -u origin <branch-name>

        5. Run /pr --no-tests

        6. Actually RUN the gh pr create command printed by /pr (do not just re-print it).
           Capture the PR number from its output.

        7. Request Copilot review:
           gh api repos/{cfg['github_repo']}/pulls/<PR_NUMBER>/requested_reviewers \\
             --method POST \\
             --field 'reviewers[]=copilot-pull-request-reviewer[bot]'
           If that fails, try: gh pr edit <PR_NUMBER> --add-reviewer "Copilot"

        8. Print closeout summary with PR URL and Copilot status.
        PROMPT
        )" &
        claude_pid=$!
        ( sleep {cfg['watchdog_sec']}; kill "$claude_pid" 2>/dev/null && log "Claude session killed after {cfg['watchdog_sec']}s timeout" ) &
        watchdog_pid=$!
        wait "$claude_pid" 2>/dev/null || log "Claude exited with error — check log for partial output"
        kill "$watchdog_pid" 2>/dev/null || true

        log "=== {cfg['repo_name']} implementation agent complete ==="
    """)


def review_agent_sh(cfg: dict) -> str:
    return textwrap.dedent(f"""\
        #!/bin/bash
        # {cfg['repo_name']} — Copilot review follow-up agent.
        # Runs at {cfg['review_hour']}am to check if Copilot has reviewed any open feature PRs
        # and passes the results to Claude for fixes.
        #
        # Usage:
        #   bash scripts/review-agent.sh
        #   launchctl start {cfg['label_prefix']}.agent.review

        set -euo pipefail

        REPO_DIR="{cfg['repo_path']}"
        LOG_DIR="{cfg['user_home']}/Library/Logs/{cfg['log_dir_name']}"
        LOG_FILE="$LOG_DIR/review-$(date +%Y%m%d-%H%M%S).log"

        mkdir -p "$LOG_DIR"
        exec > >(tee -a "$LOG_FILE") 2>&1

        log() {{ echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }}

        log "=== {cfg['repo_name']} Copilot review agent starting ==="

        cd "$REPO_DIR"

        pr_number=$(gh pr list --base integration --state open --json number --jq '.[0].number' 2>/dev/null || echo "")

        if [ -z "$pr_number" ]; then
          log "No open feature PRs targeting integration — nothing to do."
          exit 0
        fi

        log "Found open PR #$pr_number — checking for Copilot review..."

        review_count=$(gh api repos/{cfg['github_repo']}/pulls/$pr_number/reviews \\
          --jq '[.[] | select(.user.login | test("copilot"; "i"))] | length' 2>/dev/null || echo "0")

        if [ "$review_count" -eq "0" ]; then
          log "No Copilot review on PR #$pr_number yet — will check again next session."
          exit 0
        fi

        log "Copilot review found on PR #$pr_number — fetching review content..."

        review_body=$(gh api repos/{cfg['github_repo']}/pulls/$pr_number/reviews \\
          --jq '.[] | select(.user.login | test("copilot"; "i")) | .body' 2>/dev/null || echo "")

        inline_comments=$(gh api repos/{cfg['github_repo']}/pulls/$pr_number/comments \\
          --jq '.[] | select(.user.login | test("copilot"; "i")) | "File: \\(.path) (line \\(.line))\\n\\(.body)"' \\
          2>/dev/null || echo "")

        if [ -z "$review_body" ] && [ -z "$inline_comments" ]; then
          log "Could not fetch review content — skipping."
          exit 0
        fi

        pr_diff=$(gh pr diff "$pr_number" 2>/dev/null || echo "")

        log "Triggering Claude to act on review..."

        claude --dangerously-skip-permissions --max-turns 30 --print "$(cat <<EOF
        A Copilot review has been posted on PR #$pr_number in {cfg['repo_name']}. Here is everything you need:

        --- PR DIFF ---
        $pr_diff

        --- REVIEW BODY ---
        $review_body

        --- INLINE COMMENTS ---
        $inline_comments
        ---

        Read CLAUDE.md for this repo's invariants before acting.

        For each issue raised by Copilot:
        - Fix it if it is a valid correctness, security, or invariant violation
        - Skip it if it is a style preference, nitpick, or contradicts an explicit project convention

        If any fixes were made:
          git add <changed files>
          git commit -m "fix: address Copilot review on PR #$pr_number"
          git push origin HEAD

        Report:
        - PR URL
        - List of fixes applied (or "none")
        - List of comments skipped and why
        EOF
        )" &
        claude_pid=$!
        ( sleep 300; kill "$claude_pid" 2>/dev/null && log "Claude session killed after 300s timeout" ) &
        watchdog_pid=$!
        wait "$claude_pid" 2>/dev/null || log "Claude exited with error — check log for partial output"
        kill "$watchdog_pid" 2>/dev/null || true

        log "=== {cfg['repo_name']} Copilot review agent complete ==="
    """)


def plist(cfg: dict, job: str, hour: int) -> str:
    label = f"{cfg['label_prefix']}.agent.{job}"
    script = f"{cfg['repo_path']}/scripts/{job}-agent.sh"
    log_base = f"{cfg['user_home']}/Library/Logs/{cfg['log_dir_name']}/{job}-launchd"
    return textwrap.dedent(f"""\
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
            <key>Label</key>
            <string>{label}</string>

            <key>ProgramArguments</key>
            <array>
                <string>/bin/bash</string>
                <string>{script}</string>
            </array>

            <key>StartCalendarInterval</key>
            <dict>
                <key>Hour</key>
                <integer>{hour}</integer>
                <key>Minute</key>
                <integer>0</integer>
            </dict>

            <key>EnvironmentVariables</key>
            <dict>
                <key>PATH</key>
                <string>{cfg['user_home']}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
                <key>HOME</key>
                <string>{cfg['user_home']}</string>
            </dict>

            <key>WorkingDirectory</key>
            <string>{cfg['repo_path']}</string>

            <key>StandardOutPath</key>
            <string>{log_base}-stdout.log</string>

            <key>StandardErrorPath</key>
            <string>{log_base}-stderr.log</string>

            <key>KeepAlive</key>
            <false/>

            <key>RunAtLoad</key>
            <false/>
        </dict>
        </plist>
    """)


def main() -> None:
    default_home = str(Path.home())
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-name",    required=True)
    parser.add_argument("--repo-path",    required=True)
    parser.add_argument("--github-repo",  required=True, help="owner/repo e.g. myorg/aios-domain-example")
    parser.add_argument("--label-prefix", required=True, help="e.g. com.example.myagent")
    parser.add_argument("--log-dir-name", required=True, help="e.g. myagent-logs")
    parser.add_argument("--output-dir",   required=True)
    parser.add_argument("--run-hour",     type=int, default=2)
    parser.add_argument("--review-hour",  type=int, default=4)
    parser.add_argument("--user-home",    default=default_home, help=f"User home dir (default: {default_home})")
    parser.add_argument("--max-turns",    type=int, default=50)
    parser.add_argument("--watchdog-sec", type=int, default=1800)
    args = parser.parse_args()

    cfg = vars(args)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    files = {
        "run-agent.sh":                             (run_agent_sh(cfg), 0o755),
        "review-agent.sh":                          (review_agent_sh(cfg), 0o755),
        f"{args.label_prefix}.agent.run.plist":     (plist(cfg, "run", args.run_hour), 0o644),
        f"{args.label_prefix}.agent.review.plist":  (plist(cfg, "review", args.review_hour), 0o644),
    }

    for name, (content, mode) in files.items():
        path = out / name
        path.write_text(content)
        path.chmod(mode)
        print(f"  wrote {path}")

    print(f"\nGenerated {len(files)} files in {out}/")
    print("\nNext steps:")
    print(f"  cp {out}/*.plist ~/Library/LaunchAgents/")
    print(f"  launchctl load ~/Library/LaunchAgents/{args.label_prefix}.agent.run.plist")
    print(f"  launchctl load ~/Library/LaunchAgents/{args.label_prefix}.agent.review.plist")


if __name__ == "__main__":
    main()
