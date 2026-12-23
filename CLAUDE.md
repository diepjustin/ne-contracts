# ne-contracts: notes for Claude

This repo scrapes the Nebraska State Contracts Database and republishes it as one
static search page for reporters (`index.html`, served by GitHub Pages). Readers
quote what they find here, so a wrong number on the page is worse than a missing one.

Before changing anything that writes data, read **Guard rails** in `README.md`. The
short version: descriptions are the state's words verbatim; never record an absence
you did not observe; never merge vendors automatically (`scripts/vendor_groups.json`
is human-reviewed); a row's primary document must not move. Those rules come from
real failures, recorded in `docs/HISTORY.md`.

## Layout

- `scripts/scrape.py` scrapes the state into `data/*.csv`; `scripts/build_site.py`
  turns the CSVs plus the document logs into `manifest.json` and `d/<buildId>/`.
- `index.html` is the whole site: one inline script, no framework, no third-party
  requests. Its Content-Security-Policy pins the script by hash.
- `scripts/run_ocr_catchup.sh` is the nightly job on Justin's Mac (OCR, descriptions,
  AI summaries). `scripts/generate_ai_summaries.py` uses a local Ollama model.
- `.github/workflows/daily.yml` scrapes each night and publishes a
  `ne-contracts-hub-data-<date>` release; `pages.yml` builds, checks and deploys.
- `docs/DATA.md` describes every field; `docs/HISTORY.md` holds past incidents.

## Checking a change

- `python3 -m pytest tests/ -q` (about a minute, no network, no `data/` needed).
- After any edit to the script in `index.html`: `python3 scripts/page_csp.py --write`,
  or the page refuses to run its own script. Then `npm ci --prefix tools` once and
  `python3 scripts/lint_page.py`.
- In a browser: `NODE_PATH=tools/node_modules node scripts/check_page.cjs <site dir>`.
  It needs a built site. To build one, download a hub-data release's assets
  (`curl -L https://github.com/diepjustin/ne-contracts/releases/download/<tag>/<asset>`),
  unpack the CSVs, `scrape_meta.json`, `documents.jsonl` and `daily_state.tar.gz` into
  `data/`, add `scope.jsonl` (tag `scope-data`) and `ai_summaries.jsonl` (tag
  `ai-summaries-data`), run `python3 scripts/build_site.py` (about two minutes), and copy
  `index.html`, `manifest.json` and `d/` into the site directory.
- `pip install --require-hashes -r requirements.lock` matches CI. `requirements.txt` is
  the source; regenerate the lock with pip-compile on Python 3.12 when it changes.

## Working here

- Merging to `main` deploys the live site, so a merge is Justin's call. Branches and
  pull requests are fine.
- Publishing the Mac's descriptions and AI summaries (`publish_scope.sh`,
  `publish_ai_summaries.sh`) makes data public; Justin runs those himself.
- Numbers in the README and in commit messages come from a run you did, with the
  date of the data. Say when a figure is inferred rather than measured.
- Keep the comment style: comments say why, and name the incident or audit item
  behind a rule, so the next reader does not undo it.
