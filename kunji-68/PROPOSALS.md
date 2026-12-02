# kunji #68 proposals (drafts, nothing posted)

Source: upstream/main (b215256), built with `python3 scripts/build_site.py`, in a detached worktree at /projects/sandbox/kunji-ui-wt. Mockups are CSS/DOM tweaks injected at capture time, nothing committed.
Image naming: `<n>-<section>-<current|mockup>-<desktop|mobile>-<light|dark>.png` (desktop 1280px, mobile 390px). Full-page current shots are in `scratch/full-*.png`.

Issue #68 had 0 comments when checked, so no sections are claimed yet.

## 1. Hero: install command box (`index.en.html`, `.install`, `.hero`)
Now: the command wraps to three lines on desktop and "sh" drops onto its own line, so the one-line command looks broken. On mobile the terminal's tab row is cut off at "Compare" with no hint that it scrolls.
Proposal: widen the text column (`.hero` grid 1.22fr / 1fr) and set the command to 13px with `white-space: nowrap` from 700px up, so it sits on one line. Fade the right edge of `.tabs` so the clipped tabs read as scrollable (not shown in the mockup). The mockup also shows the terminal table still fits.
Caveat: mobile keeps the current wrapping, which is fine there.

## 2. Product demo video placeholder (`index.en.html`, `#demo-video`)
Now: inline-styled hard-coded dark box (#1e1e1e) in both themes, an emoji that renders as a missing-glyph box in my Chromium, and the text "(Video will be embedded here)" is visible to visitors. It also looks unfinished next to the rest of the page.
Proposal: replace the inline styles with a theme-aware 16:9 card (uses `--surface`, `--ink`), a play icon and "Demo video coming soon". Or hide the section until a video exists (maintainer's call).

## 3. Providers (`index.en.html`, `#providers`)
Now: 15 names run together as a large monospace paragraph. Hard to scan, and wraps awkwardly mid-name on mobile ("Together / AI").
Proposal: pill chips, one per provider, with Ollama and "any OpenAI-compatible server" in a dashed green style to mark local/self-hosted. Same text, same links, no new assets.
Note: the heading says "Fifteen" while #68's checklist says "Ten"; the checklist looks stale.

## 4. Start in a minute (`index.en.html`, `#install`, `.steps`)
Now: the step 1 code block scrolls sideways and clips the command (`curl ... /insta`), so users can't read the whole command. The long Windows `irm` command wraps mid-URL.
Proposal: wrap code blocks (`white-space: pre-wrap`), put each step in a bordered card and turn the step number into a filled circle. Mobile stack is easier to scan.

## Draft comments for #68 (attach the current and mockup images for each)

**Hero: install command**
> Section: Hero (install command and terminal tabs).
> Now: the install command wraps onto three lines on desktop with a lone `sh`, and on mobile the terminal tabs are cut off with no scroll hint. [current screenshots]
> Proposal: widen the text column a bit so the command fits on one line, and fade the right edge of the tabs so it reads as scrollable. No new assets or JS. [mockup screenshots]
> Happy to take this one if you agree.

**Product demo video placeholder**
> Section: Interactive terminal demo (the placeholder under the hero).
> Now: a hard-coded dark box with "(Video will be embedded here)", the same in light and dark, and the emoji may not render. [current screenshots]
> Proposal: a theme-aware 16:9 card with a play icon and "Demo video coming soon", or hide it until the video exists. Which do you prefer? [mockup screenshots]

**Providers**
> Section: "Fifteen providers, plus any compatible server".
> Now: the providers are one long monospace paragraph, hard to scan, with names breaking across lines on mobile. [current screenshots]
> Proposal: pill chips with local/self-hosted options styled differently. Same content, CSS only. [mockup screenshots]
> Also, the checklist here says "Ten providers" but the page says Fifteen.

**Start in a minute**
> Section: "Start in a minute".
> Now: the step 1 command block scrolls sideways and cuts the command off, on desktop and mobile. [current screenshots]
> Proposal: wrap the commands, put each step in a card with a numbered badge. CSS only. [mockup screenshots]

## Notes
- Beehtrix site-related history on upstream: provider additions (Perplexity, Cerebras, Fireworks, Hugging Face), png-icons and favicons work (#159). The providers list and its count come from that work, so check the count before the maintainer replies.
- Hindi page and light/dark were not mocked beyond the English home page. Each PR must check `index.hi.html` too (#68 ground rules).
- Tooling: Python playwright failed (node needs libatomic.so.1, no root package install). npm `playwright` with system node worked at /projects/sandbox/pwnode (`props.js`).
