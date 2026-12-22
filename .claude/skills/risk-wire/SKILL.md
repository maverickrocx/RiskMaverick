---
name: risk-wire
description: >
  Build and publish the daily Risk Wire and General Wire briefs for riskmaverick.com.
  Reads the morning newsletters (Economist, Bloomberg, Moneycontrol, Economic Times)
  from Gmail for curation, resolves every tracking link to the publisher's own
  article, writes one markdown file per day into _news/ and _general/, opens a
  pull request, merges it once the sourcing guardrail passes, verifies the live
  deploy, and saves a PDF copy to records/. Use when the user asks to run, build,
  write or publish the Risk Wire, the General Wire, the wires, or the daily brief.
---

# Risk Wire & General Wire

Publishes two daily briefs for riskmaverick.com from the same morning research pass:

- **Risk Wire** (`_news/`, `/news/`) — commodity and cross-asset risk.
- **General Wire** (`_general/`, `/general-wire/`) — everything else worth reading.

**This skill is the authoritative spec for both procedure and output format.**
`docs/risk-wire-runbook.md` holds only the benchmark-marks table and defers here
for everything else.

---

## Step 0 — Check what channels you have

Run `date -u +%Y-%m-%d`. **Never assume the date.** If briefs for today already
exist, update them rather than duplicating.

Then establish whether Gmail is reachable in this session — look for a Gmail
search/read tool in your tool list.

- **Gmail present** → full pass. Both channels. This is the intended run.
- **Gmail absent** → *stop and tell the user* before writing anything. A web-only
  edition loses the newsletter curation that distinguishes these briefs, and it
  would be built entirely from the seven publishers in Step 2 — five of which are
  paywalled. Ask whether they want it published web-only and labelled as such, or
  would rather run from a session that has Gmail. Do not decide this for them, and
  never attribute anything to a newsletter you did not read.

If Gmail is missing and you want to know why, check `cat /tmp/mcp-config-*.json`
for the servers actually provisioned, and the process's `--allowed-tools` flag for
the MCP prefixes permitted. Neither is editable from inside the session.

---

## Step 1 — Gmail: curation

Search each publisher separately over the last 24 hours. Do not use a catch-all.

**Each publisher sends from more than one address — search the sending domains,
not the brand domain, or you will silently miss whole newsletters.**

```
from:e.economist.com newer_than:1d -is:spam
from:news.bloomberg.com OR from:message.bloomberg.com newer_than:1d -is:spam
from:mailer.moneycontrol.com newer_than:1d -is:spam
from:economictimesnews.com newer_than:1d -is:spam
```

**Search each domain in its own query.** Folding them into one long `OR` query
returns a mixed result set capped by page size, and a high-volume sender will
crowd the others out entirely — which is exactly how an editorial source gets
mistaken for a dead one.

| Publisher | Addresses | Newsletters |
|---|---|---|
| Economist | `noreply@e.economist.com`, `newsletters@e.economist.com` | World in Brief, Business in Brief, The Economist Today, This Week, Essential India, Asia Bulletin, The Insider |
| Bloomberg | `noreply@news.bloomberg.com`, `subscriptions@message.bloomberg.com` | Morning/Evening Briefing (Americas + Asia), Energy Daily, Markets Daily, Money Stuff, ETF IQ, John Authers |
| Moneycontrol | `alerts@mailer.moneycontrol.com` | Opening Bell, Closing Bell, PRO Panorama, Editor's Picks, Deals Stack |

| Economic Times | `newsletter@economictimesnews.com` | Morning Newsletter, Daily Brief, ET AI (twice daily), Politics & Nation, ET Markets, ET Wealth, Mutual Funds, Today's Paper |

Moneycontrol's Editor's Picks is also delivered via `newsletters-noreply@linkedin.com`.
It duplicates the `mailer.moneycontrol.com` send — dedupe, do not cite both.

**Economic Times sends from two addresses and only one is editorial.**
`newsletter@economictimesnews.com` carries the real newsletters and is the best
source in the mailbox for India politics, India markets and Indian AI/tech.
`newsletter@notifications-economictimes.com` is ETPrime sale promotions and
brand-partnership pitches only — skip it. Do not judge the editorial address by
the promotional one; they look alike in a subject-line scan, and ET mixes
genuine promos into the editorial address too.

Retrieve each thread and extract the headlines and article links it leads with.
Skip billing notices and account alerts.

The newsletters decide **what is worth covering** — that editorial judgement is the
thing the open web cannot reproduce, and it is why this step comes first.

**Newsletter links are tracking redirects. Never publish one.** They embed the
subscriber's personal token and they expire, so they become dead links on a
public page.

**Resolve redirects with `curl`, not `WebFetch`.** `WebFetch` is egress-blocked
for these domains; `curl -L` follows them fine and reports the destination:

```bash
curl -s -o /dev/null -w "%{http_code} -> %{url_effective}\n" \
  -A "Mozilla/5.0" -L --max-time 25 "<tracking-url>"
```

Strip everything after `?` from the resolved URL before citing it.

| Publisher | Link form in the email | What to publish |
|---|---|---|
| Bloomberg | real `bloomberg.com/news/...` URL with `?cmpid=…&utm_…` | same URL, query string stripped — no curl needed |
| Economist | `click.e.economist.com/?qs=…` | curl-resolved `economist.com` URL, params stripped |
| Moneycontrol | `…sendgrid.net/ls/click?upn=…` | curl-resolved `moneycontrol.com` URL |
| Economic Times | `nltrack.indiatimes.com/tracking/track/cl…` | **not resolvable — use the section-page method below** |

**Economic Times needs its own procedure. Its tracking links are dead ends.**
`nltrack.indiatimes.com` returns `302 → economictimes.indiatimes.com/subscription.cms`
for every link, never an article, and the `param`/`oj` query separators are
corrupted in transit so the URL cannot be repaired by hand. The newsletter HTML
contains no direct article URLs either — only tracker links and image assets.
`WebSearch` and `WebFetch` cannot help: `economictimes.indiatimes.com` is
blocked for Anthropic's fetch user agent.

**`curl` reaches ET normally.** Resolve ET stories by fetching the relevant
section index and matching the newsletter's headline to its real article URL:

```bash
curl -s -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" -L --max-time 30 \
  "https://economictimes.indiatimes.com/tech/artificial-intelligence" \
| grep -o 'href="/[a-z0-9/-]*articleshow/[0-9]*\.cms"[^>]*>[^<]*' \
| sed 's/href="//;s/"[^>]*>/  ::  /'
```

Section indexes worth knowing: `/tech/artificial-intelligence`,
`/news/economy`, `/news/politics-and-nation`, `/markets`, `/industry`. Swap the
path to match the newsletter the story came from. ET article URLs return **200**,
so unlike the paywalled publishers a 403 here means something is wrong.

To quote figures accurately, pull the article body rather than the page text —
ET's markup is mostly inline CSS and the article is in a JSON-LD block:

```bash
curl -s -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" -L --max-time 30 "<article-url>" \
  | grep -o '"articleBody":"[^"]*"' | head -1
```

**A 403 is fine — it means paywalled or bot-blocked, and `url_effective` is
still the real article.** A 404 is not: drop that story. Re-check every URL
before publishing.

Many newsletter items carry **no link at all** — the Economist's "In the news"
block is usually plain text. Only those need a web search to find the source
URL, and if none can be found the item cannot run: no link, no item.

Bloomberg Terminal links (`bbg://…`) are not web URLs. Where a story is
Terminal-only, cite the newsletter's own "Read in browser" URL instead.

---

## Step 2 — Web: gap-fill only

**Gmail is the source of record. Do not re-verify what the newsletters report.**
They are the publishers themselves and the link carries the reader to the full
article. Take their figures as given; resolving the link (Step 1) is the whole
of the web work for a story that came from the mailbox.

The web arm exists for one case only: **a sector the newsletters did not cover.**
Where the morning's run carries nothing on, say, carbon, search these seven
publishers and nowhere else:

| | |
|---|---|
| Bloomberg | Reuters |
| The Economist | Wall Street Journal |
| Financial Times | Harvard Business Review |
| The Economic Times | |

**Nothing outside these seven may be cited on a gap-fill.** No aggregators, no
wire republishers, no primary-body substitutes. If the story is not at one of
the seven, the sector does not run.

**If the gap-fill finds nothing, omit the sector and publish the Gmail version as
it stands.** A shorter wire is the correct outcome. Never pad a sector to fill
the grid, and never widen the source list to make one appear.

Practical notes:
- `WebFetch` is egress-blocked for most publisher domains; `WebSearch` works.
  Try both before concluding a source is unreachable.
- Five of the seven are hard paywalls. **Write only from what you could actually
  read.** A headline plus a resolved URL is not a story — if the body would not
  load, drop the item rather than inferring its contents from the headline.
- Reuters and The Economic Times are the two that reliably return readable text.
  Reach for them first when gap-filling.

---

## Step 3 — Sourcing standard (non-negotiable)

- **Every item carries a real, working link.** No link, no item.
- **Every summary in your own words.** Figures (prices, dates, percentages) are
  fine verbatim; prose is not.
- **Never invent** a number, quote or link. Unsure of a figure → omit it. A
  shorter fully-sourced brief beats a longer shaky one.
- **Never cite** unknown blogs, SEO farms, AI-generated aggregators or forums.

---

## Step 4 — Write one file per day, with a section per sector

**One file per day, never one per sector.** Each brief carries a `sectors:`
list in front matter naming every sector it covers, and one `## <Chip label>`
section per sector in the body. The filter chips match against that list, so a
day tagged `[oil-products, gas-power, lng]` appears under all three.

```yaml
---
title: "Risk Wire — 14 August 2026"
date: 2026-08-14
sectors: [oil-products, gas-power, lng]
standfirst: "One or two sentences on the day's dominant themes across the sectors covered."
---

## Oil / Products {#oil-products}

*Sourced from Bloomberg's Energy Daily.*

**Bold one-line lede.** ...

## Gas & Power {#gas-power}
...
```

**Every section heading carries an explicit ID matching its slug** —
`## Gas & Power {#gas-power}`. The sector chips on the index deep-link to
`<brief-url>#<slug>`, so a missing or auto-generated ID breaks the jump.
Kramdown's auto-slug does not match: it turns "Oil / Products" into
`oil--products`, not `oil-products`. Always write the `{#slug}` yourself.

Order sections `oil-products, gas-power, lng, carbon` for Risk Wire and
`business, economics, finance, politics, tech-ai` for General Wire. Omit a
section entirely when there is no news for it — and leave the slug out of
`sectors:` too, so the chip does not promise something the brief does not
deliver.

**Risk Wire** → `_news/<YYYY-MM-DD>.md`

| Slug for `sectors:` | Chip label / section heading |
|---|---|
| `oil-products` | Oil / Products |
| `gas-power` | Gas & Power |
| `lng` | LNG |
| `carbon` | Carbon |

**General Wire** → `_general/<YYYY-MM-DD>.md`

| Slug for `sectors:` | Chip label / section heading |
|---|---|
| `business` | Business |
| `economics` | Economics |
| `finance` | Finance |
| `politics` | Politics |
| `tech-ai` | Tech / AI |

**Only write a section for a sector with real news**, and only list that sector
in `sectors:`. Two files a day is the norm — one Risk Wire, one General Wire —
each carrying however many sections the day earned. A quiet day in carbon means
no carbon section and no `carbon` in the list, not a padded one. If a whole
wire has nothing, skip that file entirely.

The `sectors:` list is the contract with the filter chips. Every slug in it
must appear in the matching page's chip list — `news.html` for `_news/`,
`general-wire.html` for `_general/`. Grep both and confirm before committing; a
slug outside the list renders but can never be filtered.

---

## Step 5 — Item format

Two or three items per file:

```markdown
**Bold one-line lede, with the actual numbers.** — [Publisher](https://url) · [Publisher](https://url)

*Risk lens:* **Bullish (front-month TTF)** — one sentence on what this does to a
risk book.
```

**One sentence per item, not two or three.** The bold lede carries the whole
fact — including the concrete figure — by itself. Do not add a second,
unbolded sentence of supporting detail; if the lede needs a second sentence to
land, tighten the first one until it doesn't.

**The lens sits below the link and opens with Bullish, Bearish or Neutral.** This
ordering is deliberate — facts and attribution first, then opinion, visibly
separate. Do not reverse it.

**Keep it to a couple of lines. Hard cap: 35 words, two sentences.** Pick the
single dimension that actually matters — basis, volatility, liquidity, hedge
effectiveness or chokepoint exposure — and say only that. Do not walk through
several, do not restate the facts from the item above, and do not explain the
mechanism at length. If the call needs a paragraph to justify, it is not a lens;
cut it to the conclusion or drop it.

- **Risk Wire only.** General Wire items are plain summaries, no lens, no call.
- Name what the call is about when ambiguous: "Bearish (front-month TTF)".
- No genuine risk implication → omit the lens rather than manufacture one.
- Never phrase a call so it reads as something the cited publisher said.

**Do not put a disclaimer in the brief files.** The personal-opinion caveat renders
once at the foot of every Risk Wire page from `_layouts/news.html` (`.nws-caveat`).

---

## Step 5b — Refresh the hub benchmark tiles

Run this every day, on every run, before opening the PR. It is the price half of
the routine: the briefs go stale in a day, and so do the tiles beside them.

**No exceptions for weekends or holidays.** Run it even when markets were shut —
the script handles a stale or missing feed itself (it prints `KEEP` and holds the
previous value), so a closed-market day costs nothing and a skipped day leaves
the hub showing last week's prices with today's date beside the briefs.

```bash
python scripts/refresh_marks.py
```

The script rewrites `_data/marks.yml` from free primary publishers — EIA, US
Treasury, NY Fed, ECB, SMARD, LME, the Fed's own target-range series and the
RGGI auction results — and, if `FMP_API_KEY` is set, also refreshes the
fallback prices behind the tiles that hydrate live in the browser. It needs no
key for the primary marks.

The grains, TTF and EUA are now automated too (Yahoo's public chart feed and
EEX's auction results — see runbook §3).

**Read the last block it prints.** Anything listed under *"Hand-curated tiles
needing attention"* has no free feed — today that is **JKM only**. Either:

- refresh it from a **Bloomberg article or newsletter you read this run, or
  another named public report**, that quotes a JKM level: update `price:` and
  `asof:` together in `markets/commodities/natural-gas-lng.md` and set
  `source:` to the publisher; or
- **leave it exactly as it is.** A stale-but-true mark with a visible date beats
  a guess. Say in the PR body which one you did and why.

Never invent a level, and never move `asof:` without moving `price:`.

**When no newsletter quotes JKM, look for a weekly public figure before leaving
it stale.** Check the tile's `asof:` first; if it is already from this week,
skip this. Otherwise search for, and read, one of these, newest first:

- Reuters' weekly "Asia spot LNG" column (usually Friday), in a copy you can
  actually read — Reuters itself or a named trade publication that republishes
  it with the Reuters byline;
- the Al Attiyah Foundation's Weekly Energy Market Review (published Saturdays),
  which quotes the same Asian spot average and TTF in $/MMBtu.
  Its full text is republished each weekend under the title
  "Al Attiyah Foundation Weekly Energy Market Review | <Saturday's date>"
  (e.g. "… | 19 December 2026"). Search for that exact title with the latest
  Saturday's date; if a standard search finds nothing, search once more in
  extended mode before deciding no newer figure exists.

Use the **average price for the front delivery month into North-East Asia**, the
week it refers to as `asof:`, and the publisher you read as `source:` (set the
tile's `region:` to `"Asia · spot"`, since this is not Platts' own assessment).
Only move the tile if the figure is newer than the one already there. Never use
a price-data reseller or aggregator page (OilPriceAPI, "JKM price today" sites,
AI news mirrors): their numbers cannot be traced to a named report. If neither
source can be read in full, leave the tile as it is.

**Whenever the JKM tile moves, refresh the spread sentence** at the end of
`benchmark_note` in `markets/commodities/natural-gas-lng.md`, using `_data/marks.yml`
from this run:

- TTF in $/MMBtu = `ttf` (€/MWh) × `eurusd` ÷ 3.412
- JKM − TTF and JKM − Henry Hub (`henry_hub`), each to two decimals

Write it as *"On <JKM asof> JKM ($x) sat about $y above TTF (€a ≈ $b/MMBtu at
$c/€) and $z above Henry Hub ($h)."* — "below" if negative — and show the
arithmetic in the PR body. The same note says Henry Hub is "anchored near $N":
keep N equal to the `henry_hub` mark rounded to the nearest $0.50, and change
the wording if it no longer is.

**After an FOMC decision, update the rates hub too.** `refresh_marks.py` moves
the `fed_target` mark by itself, but the Federal Reserve's series reaches FRED a
day or two after the decision. On the first run where the `fed_target` mark
differs from the `fed_target` fallback in `markets/interest-rates.md`:

- set that fallback's `price:` and `asof:` to the mark's values;
- update the Fed bullet in the hub's "2026 so far" section with the decision —
  the new range, the size of the move, the vote and the effective date — read
  from the FOMC statement on federalreserve.gov (primary and readable; cite that
  press-release page), and retitle the section to the current month;
- set `reviewed:` to today.

Write the bullet from the statement only. If the statement cannot be read, move
the fallback value and leave the prose for the owner, saying so in the PR body.

A failed fetch is not a failure of the run — the script keeps the previous value
and prints `KEEP`. Only report it if the same mark has been failing for days.

---

## Step 6 — Open a pull request

Never push to `main`.

```bash
git checkout -b wire-<YYYY-MM-DD>
git add _news/<YYYY-MM-DD>.md _general/<YYYY-MM-DD>.md _data/marks.yml
git commit -m "content(wire): Risk Wire + General Wire for <D Month YYYY>"
git push -u origin wire-<YYYY-MM-DD>
```

Open the PR with `gh pr create`. In remote sessions where the `gh` CLI is
unavailable, fall back to `mcp__github__create_pull_request`. In the body state:

- which sectors were covered;
- **which stories came from Gmail and which from the web sweep**;
- any sector deliberately omitted for want of news;
- if the run was web-only, say so plainly;
- **which benchmark tiles moved, and which hand-curated ones you left stale**,
  with the arithmetic for any spread you rewrote.

Commit only the brief files, `_data/marks.yml`, and what Step 5b changed by
hand: `markets/commodities/natural-gas-lng.md` (JKM tile and spread note) and,
after an FOMC decision, `markets/interest-rates.md`. Nothing else.

---

## Step 7 — Merge the pull request (only if the guardrail passes)

The routine merges its own PR. There is no human review between opening it and it
going live, so the merge is **gated on the sourcing guardrail**. Walk this
checklist explicitly and write the result into the PR body before doing anything:

1. **Gmail was the source of record.** The session had the Gmail tools and you
   actually read the newsletters. A web-only run (Step 0) never auto-merges.
2. **Every item has a real, working publisher link.** No tracking redirects
   (`click.e.economist.com`, `sendgrid.net`, `nltrack.indiatimes.com`), no
   bare headlines. You re-checked every URL in Step 1 / Step 3.
3. **Every source is Gmail or one of the seven gap-fill publishers** (Step 2).
   Nothing from an aggregator, forum, SEO farm or AI-generated site.
4. **No invented figure, quote or link** anywhere in either file.
5. **Slug contract holds** — every slug in each `sectors:` list appears in the
   matching page's chip config (Step 4), confirmed by grep.

**All five true → merge:**

```bash
gh pr merge <n> --squash --delete-branch
```

**Any one in doubt → do not merge.** Leave the PR open, and end the run by
telling the user which check failed and that the PR is waiting for them. A brief
that sits in an open PR for a day is a good outcome; a shaky one on the live site
is not.

Still never push to `main` directly — the merge always goes through the PR.

---

## Step 8 — Verify the live build

After merging, confirm the deploy actually landed. Do not report success until
you have seen the new content on the live domain.

```bash
gh run list --workflow "Build and deploy site" --limit 3
```

Wait for the run triggered by the merge to reach `completed / success`
(`gh run view <run-id>`). It usually takes 1–3 minutes. If it fails, say so,
link the run, and stop — the merge is done but the site is stale.

Then check each published page and its anchors. **Use `curl`, not `WebFetch`** —
WebFetch strips the heading `id`s you need to confirm:

```bash
curl -s "https://riskmaverick.com/news/<YYYY-MM-DD>/"        | grep -oE 'id="(oil-products|gas-power|lng|carbon)"'
curl -s "https://riskmaverick.com/general-wire/<YYYY-MM-DD>/" | grep -oE 'id="(business|economics|finance|politics|tech-ai)"'
curl -s "https://riskmaverick.com/news/"         | grep -c "<YYYY-MM-DD>"
curl -s "https://riskmaverick.com/general-wire/"  | grep -c "<YYYY-MM-DD>"
```

Every slug listed in the brief's `sectors:` must come back as an `id="…"` match,
and both index pages must reference the new date. Anything missing → report it.

---

## Step 9 — Save the PDF copy for records

Once Step 8 is green, archive the day's wires:

```bash
python scripts/wire_pdf.py <YYYY-MM-DD>
```

It fetches each live page, pins it to the site's light theme, and prints it with
headless Chrome to `records/<YYYY-MM-DD>-risk-wire.pdf` and
`records/<YYYY-MM-DD>-general-wire.pdf`, skipping whichever wire was not
published that day. `records/` is git-ignored — the PDFs are a run artifact,
never committed.

If Step 8 did not go green, skip this step: an archive of a broken page is
worse than no archive.

**In a cloud session, skip this step.** The cloud cannot reach the owner's PC,
and the Drive connector only accepts a file as inline base64 (~450 KB of text
per PDF), which cannot be passed through reliably. The owner's PC archives the
wires instead: a Windows scheduled task runs `scripts/archive_wires.bat` each
morning, which pulls `main` and runs `python scripts/wire_pdf.py --missing`
into its own `records/` folder (catching up the last 14 days if the PC was
off). Say "PDFs left for the desktop archive task" in the report. Never upload
a placeholder.

---

## Finishing the run

Report to the user: the PR number and URL, whether it was merged or left open
(and why), the sectors covered, the Gmail-vs-web split, the build-workflow
result, and the `records/` filenames written (in a cloud run, say the PDFs
were left for the desktop archive task).
