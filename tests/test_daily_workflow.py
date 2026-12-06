"""daily.yml's schedule, gate and scrape steps keep the shape the Oct 2026 audit gave them.

Read as text, because PyYAML is not in requirements.txt. Each test names the finding it
pins: sc-03/ci-07 (the DST gate that would have lost 14 Mar 2027), scraper-09 (buffered
logs, unbounded steps).
"""

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, ".github", "workflows", "daily.yml"), encoding="utf-8") as f:
    DAILY = f.read()


def code(text):
    return "\n".join(line for line in text.splitlines()
                     if line.strip() and not line.lstrip().startswith("#"))


def job(job_id):
    """One job's lines, from its id line to the next job."""
    lines = DAILY.split("\njobs:\n", 1)[1].splitlines()
    start = lines.index("  %s:" % job_id)
    block = []
    for line in lines[start + 1:]:
        if re.match(r"^  \S", line):
            break
        block.append(line)
    return "\n".join(block)


def steps(job_id):
    blocks = []
    for line in job(job_id).splitlines():
        if re.match(r"^      - ", line):
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
    return ["\n".join(block) for block in blocks]


def step(name, job_id="daily"):
    (found,) = [s for s in steps(job_id) if name in s.splitlines()[0]]
    return found


def index(name, job_id="daily"):
    (found,) = [i for i, s in enumerate(steps(job_id)) if name in s.splitlines()[0]]
    return found


CRONS = re.findall(r"- cron: '([^']+)'", DAILY)


def test_two_cron_entries_both_off_the_hour():
    assert len(CRONS) == 2
    for cron in CRONS:
        minute = cron.split()[0]
        assert minute.isdigit() and minute not in ("0", "00"), "%r fires on the hour" % cron


def test_the_gate_never_looks_at_which_entry_fired():
    gate = code(step("Decide whether tonight still needs a scrape"))
    assert "github.event.schedule" not in gate and "SCHEDULE" not in gate
    assert "TZ=America/Chicago date +%z" not in gate


def test_the_gate_skips_only_a_scheduled_run_whose_night_is_complete():
    gate = code(step("Decide whether tonight still needs a scrape"))
    assert "proceed=true\n" in gate, "the default must be to run"
    # A manual dispatch always runs, unless it asks to be gated like the schedule:
    # the Mac's evening trigger (scripts/trigger_nightly.sh) does.
    assert "if [ \"$EVENT\" = 'schedule' ] || [ \"$GATED\" = 'true' ]; then" in gate
    assert "GATED: ${{ github.event.inputs.gated }}" in step("Decide whether tonight still needs a scrape")
    assert 'if python3 scripts/nightly_gate.py --meta "$gate/scrape_meta.json"; then' in gate
    assert gate.count("proceed=false") == 1
    assert "ne-contracts-hub-data-" in gate and "scrape_meta.json.gz" in gate


def test_the_gate_reaches_github_only_through_env():
    gate = step("Decide whether tonight still needs a scrape")
    run = gate.split("run: |", 1)[1]
    assert "${{" not in run, "an expression inside run: is command injection"
    assert "GH_TOKEN: ${{ github.token }}" in gate


def test_the_gate_runs_before_setup_python_so_its_helpers_stay_stdlib_only():
    assert index("Decide whether tonight still needs a scrape") < index("actions/setup-python")
    for script in ("nightly_gate.py", "check_scrape_stamps.py"):
        with open(os.path.join(ROOT, "scripts", script), encoding="utf-8") as f:
            imports = re.findall(r"^\s*(?:import|from)\s+(\w+)", f.read(), re.M)
        assert set(imports) <= {"argparse", "datetime", "json", "os", "sys", "zoneinfo",
                                "check_scrape_stamps"}, (script, imports)


def test_logs_are_unbuffered():
    assert re.search(r"^    env:\n(?:      .*\n)*?      PYTHONUNBUFFERED: '1'", job("daily"), re.M)


def test_every_scrape_step_has_a_time_budget_that_fits_the_job():
    timeout = int(re.search(r"timeout-minutes: (\d+)", job("daily")).group(1))
    budgets = []
    for dataset in ("contract", "purchase-order", "state"):
        run = re.search(r"python3 scripts/scrape.py %s --daily(.*)" % re.escape(dataset),
                        step("Daily scrape -- " + dataset)).group(1)
        m = re.search(r"--hours ([\d.]+)", run)
        assert m, "%s has no --hours budget" % dataset
        budgets.append(float(m.group(1)) * 60)
    sweep = re.search(r"--sweep-expired .*--hours ([\d.]+)", step("Sweep newly Expired purchase"))
    assert sweep, "the Expired sweep has no --hours budget"
    budgets.append(float(sweep.group(1)) * 60)
    state = step("Sweep newly Expired state")
    assert '--sweep-expired ${SINCE:+"$SINCE"} --hours "$hours"' in state
    nightly = re.search(r"^ +hours=([\d.]+)$", state, re.M)
    assert nightly, "the state sweep has no nightly --hours budget"
    budgets.append(float(nightly.group(1)) * 60)
    second = re.search(r'scrape.py "\$dataset" --daily --hours ([\d.]+)', step("Second pass"))
    assert second, "the second pass has no --hours budget"
    budgets.append(float(second.group(1)) * 60 * 3)
    assert sum(budgets) <= timeout - 30, "the scrape budgets leave no room for the publish leg"


@pytest.mark.parametrize("dataset", ["contract", "purchase-order", "state"])
def test_a_scrape_step_skips_a_dataset_already_finished_tonight(dataset):
    """A backup let through for one unfinished dataset used to re-read the other two."""
    s = step("Daily scrape -- " + dataset)
    run = s.split("run: |", 1)[1]
    gate = ('if python3 scripts/nightly_gate.py --meta data/scrape_meta.json --dataset %s '
            '--now "$RUN_STARTED"; then' % dataset)
    assert gate in run
    assert run.index(gate) < run.index("else") < run.index("python3 scripts/scrape.py %s --daily" % dataset)
    assert "RUN_STARTED: ${{ steps.gate.outputs.started }}" in s
    assert "${{" not in run, "an expression inside run: is command injection"


def test_the_second_pass_rereads_only_unfinished_datasets_before_the_guard_rail():
    """7 Nov 2026: one empty answer for Chadron State College left contract unfinished
    and turned the run red, though the state answered normally minutes later."""
    s = step("Second pass for any dataset not finished tonight")
    run = s.split("run: |", 1)[1]
    assert "if: steps.gate.outputs.proceed == 'true'" in s
    assert "RUN_STARTED: ${{ steps.gate.outputs.started }}" in s
    assert "for dataset in contract purchase-order state; do" in run
    gate = ('if python3 scripts/nightly_gate.py --meta data/scrape_meta.json --dataset "$dataset" '
            '--now "$RUN_STARTED"; then')
    assert gate in run
    assert run.index(gate) < run.index("continue") < run.index('python3 scripts/scrape.py "$dataset" --daily')
    assert "${{" not in run
    assert index("Sweep newly Expired purchase orders") < index("Second pass") < index("Guard rail on tonight's diff")
    assert index("Second pass") < index("Check that every dataset finished tonight")


# --- the Expired purchase-order sweep (n13) ----------------------------------------------

def test_the_sweep_runs_after_the_scrapes_and_before_anything_is_saved_or_published():
    sweep = index("Sweep newly Expired purchase orders")
    assert index("Daily scrape -- state") < sweep
    for later in ("Guard rail on tonight's diff", "Save data/ cache", "Deploy the rebuilt site",
                  "Publish a data release for ne-connect"):
        assert sweep < index(later), "what the sweep appends has to reach %r" % later


def test_a_failed_sweep_cannot_hold_back_the_publish_but_still_turns_the_run_red():
    sweep = step("Sweep newly Expired purchase orders")
    assert "id: sweep" in sweep and "continue-on-error: true" in sweep
    assert "if: steps.gate.outputs.proceed == 'true'" in sweep
    report = step("Report a failed Expired sweep")
    assert "if: always() && steps.sweep.outcome == 'failure'" in report
    assert "exit 1" in report
    assert index("Publish a data release for ne-connect") < index("Report a failed Expired sweep") \
        < index("Check that every dataset finished tonight")
    assert "Check that every dataset finished tonight" in steps("daily")[-1].splitlines()[0]


def test_the_catch_up_date_arrives_through_env():
    sweep = step("Sweep newly Expired purchase orders")
    assert "SINCE: ${{ github.event.inputs.sweep_since }}" in sweep
    run = sweep.split("run:", 1)[1]
    assert "python3 scripts/scrape.py purchase-order --sweep-expired ${SINCE:+\"$SINCE\"}" in run
    assert "      sweep_since:" in DAILY.split("\npermissions:", 1)[0]


# --- the deploy dispatch (fresh-09) and the check that it reached the site (sc-01) ---------

def test_the_deploy_is_dispatched_only_after_the_cache_save_and_before_anything_that_can_fail():
    dispatch = index("Deploy the rebuilt site")
    assert index("Save data/ cache") < dispatch, "pages.yml restores the cache this run saves"
    assert index("Guard rail on tonight's diff") < dispatch
    for later in ("Delete old data/ cache entries", "Publish a data release for ne-connect",
                  "Delete old hub-data releases"):
        assert dispatch < index(later), "%r failing must not be able to skip the deploy" % later


def test_the_dispatch_needs_the_guard_rail_and_the_cache_save_to_have_succeeded():
    condition = " ".join(code(step("Deploy the rebuilt site")).split("if: >-", 1)[1]
                         .split("env:", 1)[0].split())
    for part in ("always()", "steps.gate.outputs.deploy == 'true'",
                 "steps.guard.outcome == 'success'", "steps.cachesave.outcome == 'success'"):
        assert part in condition, part
    assert "id: guard" in step("Guard rail on tonight's diff")
    assert "id: cachesave" in step("Save data/ cache")


def test_the_dispatch_time_leaves_the_job_as_an_output():
    assert "dispatched_at: ${{ steps.dispatch.outputs.dispatched_at }}" in job("daily")
    run = step("Deploy the rebuilt site")
    assert "dispatched=$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" in run
    assert run.index("dispatched=$(date") < run.index("gh workflow run pages.yml")
    assert 'echo "dispatched_at=$dispatched" >> "$GITHUB_OUTPUT"' in run


def test_verify_deploy_waits_on_the_dispatched_run_and_reads_the_live_site():
    verify = job("verify-deploy")
    assert "    needs: daily" in verify
    assert "    if: always() && needs.daily.outputs.dispatched_at != ''" in verify
    found = step("Find the Pages run this night dispatched", "verify-deploy")
    assert "--workflow pages.yml --event workflow_dispatch" in found
    watch = step("Wait for it to build and deploy", "verify-deploy")
    assert "gh run watch" in watch and "--exit-status" in watch
    live = steps("verify-deploy")[-1]
    assert "Check the live site is tonight's build" in live.splitlines()[0]
    assert "if: always()" in live
    assert 'run: python3 scripts/check_live_site.py --since "$DISPATCHED_AT"' in live
    assert "PYTHONUNBUFFERED: '1'" in live, "9 Nov 2026: all ten attempts logged at one timestamp"


def test_verify_deploy_can_only_read():
    verify = job("verify-deploy")
    perms = verify.split("    permissions:\n", 1)[1].split("\n    steps:", 1)[0]
    assert not [line for line in perms.splitlines() if "write" in line.split("#")[0]]
    assert "actions: read" in perms


def test_no_expression_is_interpolated_into_a_run_line():
    for job_id in ("daily", "verify-deploy"):
        for s in steps(job_id):
            if "run:" in s:
                assert "${{" not in s.split("run:", 1)[1], s.splitlines()[0]


# --- the hub-data release (pr1-04, and the same-day re-run) --------------------------------

def test_the_release_adds_the_document_log_only_when_there_is_one():
    release = code(step("Publish a data release for ne-connect"))
    assert "if [ -f data/documents.jsonl ]; then\ngzip -c data/documents.jsonl > release/documents.jsonl.gz" \
        in "\n".join(line.strip() for line in release.splitlines())
    for name in ("nu_contracts.csv", "nu_purchase_orders.csv", "state_agencies.csv", "scrape_meta.json"):
        assert "data/%s" % name in release


def test_the_release_carries_the_daily_state_only_the_cache_held():
    """The amendment log cannot be regenerated, and without the ledgers a reseeded cache
    reads every owed flip-back as a stray. seed-cache.yml's from_release restores these."""
    release = code(step("Publish a data release for ne-connect"))
    for f in ("data/changes.jsonl", "data/*_daily_flips.json", "data/*_daily_leaks.json"):
        assert f in release, f
    assert 'tar -czf release/daily_state.tar.gz -C data "${state[@]}"' in release
    assert release.index("daily_state.tar.gz") < release.index("gh release upload")


def test_a_same_day_rerun_replaces_assets_in_place_rather_than_deleting_the_release():
    release = code(step("Publish a data release for ne-connect"))
    assert 'gh release upload "$tag" release/*.gz --repo "$repo" --clobber' in release
    assert 'gh release delete "$tag"' not in release, "delete-then-create leaves a window with no release"
    assert "gh release delete-asset" in release, "an asset this run did not make must not linger"
    assert 'gh release create "$tag" release/*.gz' in release


def test_the_release_is_checked_after_it_is_published():
    release = code(step("Publish a data release for ne-connect"))
    assert release.rindex("gh release view") > release.index("gh release create")
    assert 'if [ "$have" = "$want" ]; then' in release


def test_the_release_prune_takes_the_tag_with_it_and_keeps_three():
    prune = code(step("Delete old hub-data releases"))
    assert "--cleanup-tag" in prune
    assert "sort_by(.tagName) | reverse | .[3:]" in prune
    assert "createdAt" not in prune, "createdAt ties across nights; sort by tag name"


def test_orphaned_tags_are_pruned_safely_after_the_release_prune():
    orphan = code(step("Delete orphaned hub-data tags"))
    assert index("Delete old hub-data releases") < index("Delete orphaned hub-data tags") \
        < index("Check that every dataset finished tonight")
    assert "keep=$(tail -n 3 <<< \"$tags\")" in orphan, "keep the same three dates the prune keeps"
    assert 'grep -qxF "$tag" <<< "$releases"' in orphan, "never delete a tag that has a release"
    assert "^ne-contracts-hub-data-[0-9]{4}-[0-9]{2}-[0-9]{2}$" in orphan
    assert 'gh api -X DELETE "repos/$repo/git/refs/tags/$tag" </dev/null' in orphan
    assert "printf" not in orphan or "| grep -q" not in orphan, "printf | grep -q can SIGPIPE under pipefail"


def test_the_repository_is_never_hard_coded():
    assert "--repo diepjustin/ne-contracts" not in code(job("daily"))


def test_accept_strays_runs_in_the_job_that_holds_the_data():
    """The leak-streak ::error says to run --accept-strays, but the CSVs and ledger it
    rewrites live in this job's cache, so a dispatch input has to be able to reach it."""
    names = [s.split("\n", 1)[0] for s in steps("daily")]
    accept = next(s for s in steps("daily") if "Accept strays" in s.split("\n", 1)[0])
    assert names.index(accept.split("\n", 1)[0]) < next(
        i for i, n in enumerate(names) if "Daily scrape -- contract" in n)
    assert "--daily --entity \"$ENTITY\" --accept-strays" in accept
    # Inputs arrive through env, never interpolated into the shell line.
    assert "${{" not in accept.split("run:", 1)[1]
    assert "github.event_name == 'workflow_dispatch'" in accept
    for name in ("accept_strays_dataset", "accept_strays_entity"):
        assert "      %s:" % name in DAILY.split("\npermissions:", 1)[0]


def test_a_whole_missed_night_is_reported_at_the_end_of_the_run():
    gate = code(step("Decide whether tonight still needs a scrape"))
    assert 'nightly_gate.py --missed --meta "$gate/scrape_meta.json" --now "$started") || true' in gate
    assert 'echo "missed=$missed" >> "$GITHUB_OUTPUT"' in gate
    last = step("Check that every dataset finished tonight")
    assert "MISSED: ${{ steps.gate.outputs.missed }}" in last
    assert "A night was never scraped" in last


def test_only_main_publishes_unless_it_is_a_dry_run():
    gate = code(step("Decide whether tonight still needs a scrape"))
    assert "if [ \"$GITHUB_REF\" != 'refs/heads/main' ] && [ \"$DRY_RUN\" != 'true' ]; then" in gate


def test_a_dry_run_publishes_no_release_and_prunes_nothing():
    for name in ("Publish a data release for ne-connect", "Delete old hub-data releases (keep newest 3)",
                 "Delete orphaned hub-data tags (keep newest 3)"):
        assert "github.event.inputs.dry_run != 'true'" in step(name), name


def test_the_release_is_named_for_the_night_and_an_incomplete_one_fails():
    release = step("Publish a data release for ne-connect")
    assert "NIGHT: ${{ steps.gate.outputs.night }}" in release
    assert 'day="${NIGHT:0:10}"' in release
    assert "::error title=Hub-data release incomplete::" in release
    assert "::warning::$tag carries" not in release


def test_a_guard_rail_rejection_lasts_until_cleared():
    guard = step("Guard rail on tonight's diff")
    assert "> data/.guard_rejected" in guard
    assert "if [ -f data/.guard_rejected ]; then" in guard
    assert "CLEAR: ${{ github.event.inputs.clear_guard_rejection }}" in guard


def test_the_state_sweep_cannot_turn_the_run_red_yet():
    """New in Dec 2026 and unproven against the live state grid: its failure is a warning."""
    s = step("Sweep newly Expired state")
    assert "continue-on-error: true" in s and "id: sweep_state" in s
    report = step("Report a failed state Expired sweep")
    assert "steps.sweep_state.outcome == 'failure'" in report
    assert "::warning" in report and "exit 1" not in report
    assert index("Sweep newly Expired purchase") < index("Sweep newly Expired state") < index("Second pass")
