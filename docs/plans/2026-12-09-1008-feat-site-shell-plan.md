---
title: SELDON Site Shell - Plan
type: feat
date: 2026-12-09
topic: site-shell
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# SELDON Site Shell - Plan

## Goal Capsule

- **Objective:** A time-domain astronomer who follows a shared link to SELDON's web pages can tell what SELDON is, who built it, who funds it, and that the site is a preview, and can reach the team for support, without anyone explaining it to them.
- **Means:** A header, footer, Home page and Team page in the same visual family as Astrodash, built in SELDON's own stylesheet (Key Decisions; KTD1, KTD2).
- **Product authority:** The maintainer. This plan covers the site shell only; usage recording with its privacy notice, and sign-in, are not active scope. The Product Contract wins on behavior; KTDs win on mechanism.
- **Open blockers:** None. The Team roster content and the final link targets are review gates, not build blockers (Open Questions).
- **Execution profile:** One pull request on `scimma/seldon-service` carries U1-U5. U6 is a change in the gitops repository that rides in the DEV release merge request after the next release tag (Implementation Units).
- **Stop conditions:** Stop and report if the shell cannot render without a database query on Home or Team, if an existing page's content or behavior would have to change beyond the shell around it (R17), or if the JSON API would have to change.
- **Who finishes:** An implementing agent builds the pull request and the gitops merge request from the bot forks under the project's machine-account rules. The maintainer reviews, merges, tags the release and merges the gitops MR.

---

## Product Contract

### Summary

Every SELDON web page gets a header (SCiMMA logo lockup, the SELDON name, a preview marker on DEV, and the nav) and a footer (support, bug reports, version, institutions, and NSF and Simons Foundation acknowledgement). A new Home page at the site root explains SELDON, and a new Team page credits the people behind it, grouped by affiliation.

### Problem Frame

SELDON's DEV site at `seldon-dev.scimma.org` was built as team pages for judging the model's forecasts. Members of the SELDON and TEMPI teams, among them Gautham Narayan, the SCiMMA PI, are about to share it with colleagues in time-domain astronomy.

A colleague who follows that link today lands on a bare Objects table. Nothing on the page says what SELDON is, which paper describes it, who built or runs it, which grants fund it, or that the data and API are still changing. The only page chrome is a nav bar. A SCiMMA service shown to the community without credit, funding acknowledgement or a contact is a poor first impression for the teams sharing it and for the funders.

Astrodash, another SCiMMA service, already has the header, footer acknowledgement and Team page that SCiMMA uses, so it is the model to follow.

### Key Decisions

- **Resemble Astrodash using SELDON's own stylesheet.** (session-settled: user-directed - chosen over vendoring Astrodash's Bootstrap 4 stack and over a shell shared by both services: the smallest change, with no new framework to maintain and existing pages untouched; a shared SCiMMA shell can follow once a third service needs one.) Governs R1, R16, R17.
- **This plan covers the shell only.** (session-settled: user-directed - chosen over covering the shell together with usage recording: the shell is what visitors see first; recording, consent and the privacy notice get their own brainstorm.) Governs R7.
- **Home page at the site root.** (session-settled: user-directed - chosen over keeping Objects at the root with or without an intro: colleagues landing at the root need context before data.) Governs R10, R11.
- **Team page grouped by affiliation, as Astrodash.** (session-settled: user-directed - chosen over grouping by role, or by role then affiliation.) Governs R12.
- **Footer institutions are SkAI, Northwestern, UIUC NCSA/CAPS and SCiMMA.** (session-settled: user-directed - chosen over leaving out Northwestern, or crediting only the operators and SCiMMA.) Governs R6.
- **Mark DEV as a preview.** (session-settled: user-directed - chosen over showing no marker, and over holding back sharing until a PROD hostname exists.) Governs R2.
- **Support, bug, version and header defaults follow Astrodash.** (session-settled: user-approved - proposed as one set and accepted: support@scimma.org, scimma/seldon-service issues, version linked to its changelog entry, SCiMMA lockup with the SELDON name and five nav items, the unstable-API note moved from the header to the Home page and footer.) Governs R1, R3, R4, R5, R18.
- **The funding text keeps each source's own wording.** Astrodash's NSF sentence is reused unchanged, and SkAI's line is quoted as SkAI publishes it, so the award number stays without an OAC- or AST- prefix. Governs R8, R9.

### Requirements

**Header**

- R1. Every web page shows a header with the SCiMMA logo lockup, the name "SELDON", and nav links to Home, Objects, Forecast vs later data, Nights and Team, with the current page marked.
- R2. The header shows a visible "preview" marker when the deployment is configured as a preview; DEV is configured as one, and a deployment that is not configured shows no marker.

**Footer**

- R3. Every web page shows a footer with a "Contact support" link that opens an email to support@scimma.org, with a pre-filled body asking for the sender's name, email and affiliation.
- R4. The footer links "Report bugs/issues" to `https://github.com/scimma/seldon-service/issues`.
- R5. The footer shows the running release version, linked to that version's entry in the project changelog.
- R6. The footer links, in this order, to the SkAI Institute, Northwestern, UIUC NCSA's CAPS group (shown as UIUC:NCSA:CAPS, as in Astrodash) and SCiMMA, with the SCiMMA logo beside its link.
- R7. The footer has no Privacy link while the site records no usage.
- R8. The footer carries Astrodash's NSF acknowledgement unchanged: "This project is supported by National Science Foundation grants OAC-1841625, OAC-1934752, OAC-2311355, AST-2432428. Any opinions, findings and conclusions or recommendations expressed in this material are those of the author(s) and do not necessarily reflect the views of the National Science Foundation." Each grant number links to its NSF award page.
- R9. After that sentence, the footer carries SkAI's acknowledgement as SkAI publishes it: "Supported by NSF award 2421845 and Simons Foundation award MPS-AI-00010513", with 2421845 linked to `https://www.nsf.gov/awardsearch/showAward?AWD_ID=2421845&HistoricalAwards=false`.

**Home page**

- R10. The site root shows a Home page that says what SELDON is and does, which paper to cite (Wu et al., "SELDON: Supernova Explosions Learned by Deep ODE Networks", AAAI 2026), what each page shows, and that the data and the API may still change.
- R11. The Objects list moves to its own address and the nav points there; the addresses of object pages, the forecast comparison and the Nights pages do not change.

**Team page**

- R12. A Team page lists people under one heading per affiliation, each with a portrait, name and short bio, in the affiliation order the roster gives.
- R13. A person listed without a portrait is shown with a neutral placeholder instead.
- R14. The roster is kept as content in the repository, so people can be added or changed without changing code.

**Whole site**

- R15. A deployment configured as a preview also says so on the Home page, next to the note that the data and the API may change.
- R16. The pages still load nothing from other hosts: logos and any other new assets are served by the service.
- R17. The existing Objects, object, forecast comparison and Nights pages keep their current content and behavior, and the JSON API is unchanged.
- R18. The header no longer carries today's "Data from the unstable API" note; the Home page and the footer each link to the API's object list at `/api/v0/objects` and say the API is unstable.

### Acceptance Examples

- AE1. **Covers R2, R15.**
  - **Given:** the DEV deployment, configured as a preview.
  - **When:** a visitor opens any page.
  - **Then:** the header shows the preview marker, and the Home page says the site is a preview.
  - **Given instead:** a deployment not configured as a preview.
  - **Then:** neither the marker nor the preview sentence appears.
- AE2. **Covers R10, R11.**
  - **Given:** a colleague holds an old link to `https://seldon-dev.scimma.org/` and another to an object page.
  - **When:** they open both.
  - **Then:** the first shows the Home page, the second shows the same object page as before, and Objects in the nav opens the object list.
- AE3. **Covers R12, R13.**
  - **Given:** a roster in which one Northwestern member has no portrait.
  - **When:** a visitor opens the Team page.
  - **Then:** that member appears under Northwestern with a placeholder image, and members with portraits show them.

### Success Criteria

- A colleague who has never heard of SELDON can answer from the site alone: what it is, which paper describes it, who built it, who funds it, that it is a preview, and where to ask for help.
- The maintainer and Gautham Narayan judge the site ready to share before the link goes out.

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan covers the site shell. What follows is the current understanding of the surrounding work, not a committed roadmap.

- **Usage recording and privacy notice:** events written to SCiMMA's InfluxDB for reporting to funders, a consent banner, a privacy notice and a usage report, following Astrodash.
  - Depends on this plan's footer, which gains a Privacy link only when recording is on (R7).
  - Can proceed independently of sign-in.
  - Still to decide: which SELDON actions count as events.
- **Sign-in with CILogon and Keycloak, then authorization:** as Astrodash plans.
  - Depends on this plan's header, which would gain a Login item.
  - Still to decide: which pages or actions sign-in protects. Astrodash has sign-in wired but protecting no page, so it offers no working pattern yet.
- **A shared SCiMMA site shell:** the header, footer and Team page extracted for use by Astrodash, SELDON and later services.
  - Still to decide: whether a third service makes it worth doing.

### Scope Boundaries

- Usage recording, the consent banner, cookies for tracking, and the privacy notice.
- Sign-in, a Login item, and any authorization.
- Changes to the JSON API, or to the content and behavior of existing pages beyond the shell around them.
- A PROD deployment or hostname.
- A citation or DOI for the service itself; Home points to the paper.
- Logos for SkAI, Northwestern or NCSA; they appear as text links, and only SCiMMA has a logo.

### Dependencies / Assumptions

- The maintainer supplies the Team roster (names, affiliations, short bios, portraits) and handles each person's agreement to be listed.
- The Home page text is drafted during implementation and approved by the maintainer, and by Gautham Narayan, before the link is shared.
- No setting today tells the web container that it runs on DEV: the deploy values' `environment: dev` only selects DEV's sealed secrets. So R2 needs a new per-deployment setting, set for DEV in the gitops repository.
- SCiMMA's logo lockup can be reused from Astrodash. SCiMMA owns it, and both services are SCiMMA's.

### Outstanding Questions

**Review gates (do not block the build)**

- The link targets for SkAI and Northwestern (and which Northwestern unit, if any), and a stable link for the SELDON paper's AAAI proceedings page. The pull request starts from the defaults in KTD9; the maintainer confirms or corrects them in review.
- The Team roster content (names, affiliations, bios, portraits) and the Home page wording; the maintainer supplies or edits them in review, and the page works with an empty roster until then (KTD7).

### Sources / Research

- `STRATEGY.md`, Distribution track: web, REST and MCP interfaces as views of one forecast output.
- `docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md`: R10 and R15 (public pages, every number from the API) and KTD6 (Django templates, vendored Plotly, nothing loaded from other hosts).
- `app/seldon/web/templates/web/base.html`: today's only page chrome, a nav bar.
- `app/seldon/web/urls.py`: the site root serves the Objects list.
- `app/seldon_project/settings.py`: `APP_VERSION` is read from the environment and reported by `/healthz`.
- Astrodash checkout, machine-local at `/mnt/pophome/CAPS/SCiMMA/DASH/astrodash`:
  - `app/astrodash/templates/astrodash/base_site.html`: the header, and the footer with its NSF sentence and institution links.
  - `app/astrodash/templates/astrodash/team_members.html` and `app/astrodash/data/team_members.json`: the Team page and its roster.
  - `app/astrodash/static/images/logo-scimma-lockup-dark.svg`: the logo lockup.
  - `docs/admin/usage-metrics.md` and `app/astrodash/templates/astrodash/privacy.html`: the usage recording and privacy notice for the follow-on brainstorm.

**Product Contract preservation:** changed: R18 - its link target is `/api/v0/objects` rather than `/api/v0/`, which answers only the API's not-found (KTD6); the intent, a link to the API marked unstable, is unchanged. The Outstanding Questions were answered in place: the version-link form and narrow-screen behavior became KTD5 and KTD8, and the remaining link targets became review gates.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **A dark header bar carrying Astrodash's SCiMMA lockup as is.** The lockup's lettering is white, drawn for Astrodash's dark navbar, so a dark bar keeps it legible and matches Astrodash; the current light nav would hide the wordmark. Both SVGs (the lockup and the small SCiMMA mark for the footer) are copied from Astrodash into SELDON's own static files and loaded with `<img>`, never inlined. (session-settled: user-approved - chosen over keeping the light nav with a recolored logo: matches Astrodash and keeps SCiMMA's artwork unchanged.) Governs R1, R6, R16.
- KTD2. **Shell values reach templates through one context processor that reads settings only.** No context processor exists today (`TEMPLATES` options list is empty), and every view passes only `active`. One processor supplies the version, its link, the preview flag and the support address to every page, including the 404 object page. It reads `settings` at request time and makes no database or API call, so the shell adds no cost to pages that already run close to the API time budget (`docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md`). Governs R2, R3, R5, R15.
- KTD3. **The preview flag is an optional environment variable on the web container, off unless set to "true".** It is parsed in `app/seldon_project/settings.py` the way `DJANGO_DEBUG` is, with an invalid value refused at startup. It does not enter `deploy-contract.yaml`, whose gitops check fails only on missing required variables, so a future PROD needs no change. DEV turns it on in the release merge request that moves DEV to the version that reads it. (session-settled: user-approved - chosen over a separate gitops merge request: the release MR is merged anyway, and an unknown variable is harmless in either order.) Governs R2, R15.
- KTD4. **The "loads nothing from other hosts" test checks loaded resources, not links.** `test_pages_name_no_other_host` in `app/seldon/tests/test_web.py` rejects every absolute URL, which the footer's and Home's outbound links would fail. It is narrowed to what a browser loads: `src` and `srcset` attributes, stylesheet `<link href>`, and CSS `url(...)`. Plain `<a href>` links to other sites become allowed. (session-settled: user-approved - chosen over keeping all absolute URLs out of the pages: R4-R10 require outbound links.) Governs R16.
- KTD5. **The footer version links to `CHANGELOG.md` at that release's tag on GitHub.** Changelog anchors include the release date, so the version alone cannot build an anchor. A bare semantic version (`0.2.3`, as the cluster sets `APP_VERSION`) gets a `v` prefix to name the tag; a `v`-prefixed version is used as is; anything else (`local`, `git describe` output) shows as plain text with no link. (session-settled: user-approved - chosen over the changelog on `main` or a releases page: the repository has tags but no GitHub releases.) Governs R5.
- KTD6. **The API link points at `/api/v0/objects`.** `/api/v0/` alone answers the API's JSON not-found, and adding an index would change the API (R17). (session-settled: user-approved - chosen over linking the bare prefix.) Governs R18.
- KTD7. **The Team roster is a JSON file in the web app, read on each Team request; an empty roster shows a short "being prepared" line.** It lists affiliations in display order, each with its members (name, short bio, optional portrait file name). Portraits live under the web app's static files and are served through `{% static %}`, so they get hashed names like every other asset. List order is display order; no order keys. (session-settled: user-approved - chosen over hiding the Team page until the roster exists: the nav stays stable and the page is ready the moment content arrives.) Governs R12, R13, R14.
- KTD8. **The footer sits at the end of the page, not fixed to the viewport.** Astrodash's fixed footer would cover the long Objects and Nights tables. Header and footer wrap with CSS on narrow screens, as the current nav already does with `flex-wrap`; no menu toggle script. (session-settled: user-approved - chosen over Astrodash's fixed footer.) Governs R1, R3.
- KTD9. **Default link targets, confirmed in review:** SkAI `https://skai-institute.org/`, Northwestern `https://www.northwestern.edu/`, UIUC NCSA `https://ncsa.illinois.edu/` and CAPS `https://caps.ncsa.illinois.edu/` as two links in Astrodash's `UIUC:NCSA:CAPS` form, SCiMMA `https://www.scimma.org/`, NSF awards `https://www.nsf.gov/awardsearch/showAward?AWD_ID=<number>` (with `&HistoricalAwards=false` where Astrodash and SkAI use it). Home cites the paper in text and links `https://github.com/skai-institute/seldon` until the maintainer supplies a proceedings link. (session-settled: user-approved - the paper link chosen over guessing a proceedings URL.) Governs R6, R8, R9, R10.
- KTD10. **Objects moves to `/objects`, with no trailing slash, like the other routes.** It does not clash with `objects/<id>`, whose segment cannot be empty. The object page's "Back to the object list" link follows the move. Governs R11.

### Assumptions

- The support mailbox `support@scimma.org` receives mail; Astrodash already uses it. A silently dropped support email would go unnoticed, so the maintainer confirms it once.
- SCiMMA's logo files may be reused in SELDON as they are in Astrodash; both are SCiMMA services.
- The web pages use no session or authentication middleware that queries the database, so Home and Team can render with zero queries. If a middleware does query, the zero-query check compares against a page with no data instead.

### Sequencing

U1 first, because the header, footer and Home read the values it provides. U2 then U3 and U4 in either order. U5 last. U6 follows the release that contains U1-U5.

---

## Implementation Units

### U1. Site settings and the shell context

- **Goal:** Every page template receives the version, its link, the preview flag and the support address from settings.
- **Requirements:** R2, R3, R5, R15; KTD2, KTD3, KTD5.
- **Dependencies:** None.
- **Files:**
  - `app/seldon_project/settings.py` (preview resolver, support address, context processor registration)
  - `app/seldon/web/context_processors.py` (new)
  - `app/seldon/tests/test_web_shell.py` (new; collects static files into a temporary root in `setUpModule` and restores it in `tearDownModule`, as `test_web.py` does, because the manifest storage refuses names it has not collected)
- **Approach:**
  1. Add a settings resolver for the preview variable (KTD3), next to `resolve_app_version()` and `resolve_api_budget()`, with a Google-style docstring; refuse a value other than "true" or "false" with `ImproperlyConfigured`.
  2. Add the support address as a setting with `support@scimma.org` as its default.
  3. Write one context processor that returns the shell values, computing the version link per KTD5, and register it in `TEMPLATES`.
- **Patterns to follow:** `resolve_app_version()` and `resolve_api_budget()` in `app/seldon_project/settings.py`; `override_settings(APP_VERSION=...)` in `app/seldon/tests/test_healthz.py`.
- **Test scenarios:**
  - Version `0.2.3` links to `https://github.com/scimma/seldon-service/blob/v0.2.3/CHANGELOG.md`.
  - Version `v0.2.3` links to the same URL.
  - Version `local`, and a `git describe` value such as `v0.2.3-4-gabc123`, give no link.
  - Preview unset, "false" and "true" give off, off and on.
  - A preview value such as "yes" raises `ImproperlyConfigured` from the resolver.
- **Verification:** The new tests pass, and the context reaches a rendered page under `override_settings`.

### U2. Header and footer

- **Goal:** Every page shows the Astrodash-style header and the footer the requirements specify.
- **Requirements:** R1-R9, R16, R18; KTD1, KTD4, KTD6, KTD8, KTD9.
- **Dependencies:** U1.
- **Files:**
  - `app/seldon/web/templates/web/base.html`
  - `app/seldon/web/static/web/site.css`
  - `app/seldon/web/static/web/img/logo-scimma-lockup-dark.svg` (new, copied from Astrodash)
  - `app/seldon/web/static/web/img/scimma-logo.svg` (new, copied from Astrodash)
  - `app/seldon/tests/test_web.py` (narrow the no-other-host test; nav assertions)
  - `app/seldon/tests/test_web_shell.py`
- **Approach:**
  1. Replace the nav bar in `base.html` with a header: the lockup linking Home, the name "SELDON", the five nav links with `aria-current` on the active one, and the preview marker when the flag is on. Drop the `api-note` span (R18).
  2. Add a footer after `<main>`: the support mailto with subject and pre-filled body (R3), the issues link (R4), the version (R5), the institution line (R6), the API link (R18), then the NSF sentence (R8) and SkAI's line (R9). Use Astrodash's text verbatim where the requirements quote it.
  3. Extend `site.css` with a dark header bar and a light footer, keeping the existing custom properties and one-line rule style; update the stylesheet's header comment, which says it uses no images.
  4. Narrow `test_pages_name_no_other_host` per KTD4.
- **Patterns to follow:** Astrodash `app/astrodash/templates/astrodash/base_site.html` for footer order, separators and mailto body (machine-local checkout `/mnt/pophome/CAPS/SCiMMA/DASH/astrodash`); `aria-current` handling in today's `base.html`.
- **Test scenarios:**
  - Every page in `PAGES` and the unknown-object 404 page shows the header with the five nav links and marks the active one.
  - The footer carries a mailto to `support@scimma.org` with a body naming name, email and affiliation.
  - With no usage recording, the footer contains no link to a privacy page (R7).
  - The footer links `https://github.com/scimma/seldon-service/issues` and, under `APP_VERSION=0.2.3`, the changelog at `v0.2.3`.
  - The footer contains the four NSF award numbers, each linked to its award page, the NSF disclaimer sentence, and SkAI's line with 2421845 linked.
  - The institution links appear in the order SkAI, Northwestern, UIUC:NCSA:CAPS, SCiMMA, with the SCiMMA mark image.
  - Covers AE1. With the preview flag on, the header shows the preview marker; with it off, the marker is absent.
  - The header has no "Data from the unstable API" note, and the footer links `/api/v0/objects`.
  - A page whose HTML contains an outbound `<a href="https://...">` passes the narrowed test, and one with `<script src="https://...">` or `<img src="https://...">` fails it.
  - The lockup and mark are served with hashed static names (extend `StaticFileTests`).
- **Verification:** The web tests pass, and a page opened locally shows the dark header with a legible lockup and the footer at the end of the content.

### U3. Home page at the root, and Objects at `/objects`

- **Goal:** `/` shows the Home page and the Objects list moves to `/objects`.
- **Requirements:** R10, R11, R15, R18; AE2; KTD6, KTD9, KTD10.
- **Dependencies:** U1, U2.
- **Files:**
  - `app/seldon/web/urls.py`
  - `app/seldon/web/views.py`
  - `app/seldon/web/templates/web/home.html` (new)
  - `app/seldon/web/templates/web/no_object.html`
  - `app/seldon/tests/test_web.py` (`PAGES` and nav assertions)
  - `app/seldon/tests/test_web_shell.py`
- **Approach:**
  1. Route `""` to a new `home` view and `objects` to the existing `objects` view; nav "Objects" links `/objects`.
  2. Write `home.html`: what SELDON is and does, the paper citation (Wu et al., "SELDON: Supernova Explosions Learned by Deep ODE Networks", AAAI 2026) with its link per KTD9, one line per page (Objects, Forecast vs later data, Nights, Team), and the note that the data and the API may change with the API link (R18). Add the preview sentence when the flag is on (R15), using the existing `.note` style. Draft the wording for the maintainer to edit in review.
  3. Point `no_object.html`'s "Back to the object list" at `/objects`.
- **Patterns to follow:** One-function views with `{"active": ...}` and Google docstrings in `app/seldon/web/views.py`; the README's description of SELDON and its paper reference.
- **Test scenarios:**
  - Covers AE2. `/` returns 200 with the Home page and the paper citation, under the header with "Home" marked as the current page.
  - Covers AE2. `/objects` returns the object list with its script, and an existing `/objects/<id>` page still renders.
  - Covers AE1. Home shows the preview sentence with the flag on and omits it with the flag off.
  - Home links the API at `/api/v0/objects` and says the API may change.
  - The unknown-object page links back to `/objects`.
  - Home renders with zero database queries.
  - `/healthz` and `/api/v0/objects` still answer after the route change (existing `test_health_and_api_routes_still_answer`).
- **Verification:** The web tests pass with `PAGES` updated so `/objects` carries the Objects script and `/` the Home page.

### U4. Team page and roster

- **Goal:** `/team` lists the roster by affiliation with portraits or placeholders.
- **Requirements:** R12, R13, R14; AE3; KTD7.
- **Dependencies:** U2.
- **Files:**
  - `app/seldon/web/team.json` (new; ships with an empty affiliation list)
  - `app/seldon/web/static/web/team/` (new directory for portraits)
  - `app/seldon/web/views.py`
  - `app/seldon/web/urls.py`
  - `app/seldon/web/templates/web/team.html` (new)
  - `app/seldon/web/static/web/site.css`
  - `app/seldon/tests/test_web_shell.py`
  - `app/seldon/tests/fixtures/team.json` (new test roster)
  - `app/seldon/web/static/web/team/test-portrait.png` (new; a small image the fixture names, which also keeps the directory tracked)
- **Approach:**
  1. Load the roster in the view from a module-level path, so tests can point it at a fixture.
  2. Render one section per affiliation in file order, each with member cards: portrait through `{% static %}` with alt text naming the person, or a grey placeholder marked `aria-hidden`; name; bio.
  3. With no affiliations, show the "being prepared" line (KTD7).
  4. A roster entry naming a portrait file that is not in the static files fails loudly in tests rather than at render on DEV: validate the roster's portrait names against the static directory in a test.
- **Patterns to follow:** Astrodash `team_members.html` (sections with `aria-labelledby`, member `article`, 3:4 photo box) and `_team_affiliations_from_json` in `app/astrodash/ui_views.py` (machine-local checkout).
- **Test scenarios:**
  - Covers AE3. A fixture roster with two affiliations renders them in file order, and a member without a portrait gets the placeholder while one with a portrait gets an image with alt text "Portrait of <name>".
  - An empty roster renders the "being prepared" line, and the page has the header with "Team" marked as the current page and the footer.
  - The Team page renders with zero database queries.
  - Every portrait named in the shipped `team.json` exists under `static/web/team/`.
- **Verification:** `/team` renders from the fixture in tests and from the empty shipped roster locally.

### U5. Changelog and maintainer notes

- **Goal:** The release notes and the maintainer's docs describe the shell, the roster and the preview setting.
- **Requirements:** R14, R2; KTD3, KTD7.
- **Dependencies:** U1-U4.
- **Files:**
  - `CHANGELOG.md` (entries under `[Unreleased]`)
  - `docs/guides/editing-the-site.md` (new: editing the Team roster and portraits, the Home text, and the preview setting)
- **Approach:** An `Added` entry for the header, footer, Home and Team pages and the preview setting, and a `Changed` entry for Objects moving to `/objects`. The guide says where the roster and portraits live, that adding a portrait needs a rebuilt image, and how DEV turns the preview on.
- **Test expectation:** none -- documentation only.
- **Verification:** The changelog entry names the URL change, so links to `/` that expected the object list are explained.

### U6. Turn on the preview marker for DEV (gitops repository)

**Target repo:** `ncsa-caps-rse/seldon-k8s-gitops` (checkout `/mnt/pophome/CAPS/SCiMMA/SELDON/seldon-k8s-gitops`). Paths in this unit are relative to it.

- **Goal:** DEV's web container runs with the preview flag on, and other environments default to off.
- **Requirements:** R2, R15; KTD3.
- **Dependencies:** A seldon-service release tag that contains U1-U5, with its images published.
- **Files:**
  - `apps/seldon-service/templates/deployment-web.yaml` (one `env` entry on the `web` container)
  - `apps/seldon-service/values.yaml` (`web` default off)
  - `apps/seldon-service/values-dev.yaml` (on, in the same merge request that sets `image.tag` to the release)
- **Approach:** Add the variable after `GUNICORN_WORKERS` in the `web` container's `env` (not the `metrics` container), quoting the value from `.Values.web`. Render the chart with both values files and diff it, and run the env-contract check, as for earlier DEV releases.
- **Test expectation:** none -- chart configuration; verified by rendering and on DEV.
- **Verification:** The rendered DEV chart shows the variable on the web container only, the env-contract check passes, and after the Argo CD sync DEV shows the preview marker and Home sentence.

---

## Verification Contract

| Check | Command or method | Applies to |
|---|---|---|
| Service test suite | `run/seldonctl slim_dev test`, or on a workstation where port 8000 is taken, `manage.py test seldon.tests` in a one-off `docker compose ... run --rm --no-deps -T app` container against the running database | U1-U4 |
| Formatting | `black` on changed Python files only | U1-U4 |
| Static assets | `test_web.py` and `test_web_shell.py` each collect static files into a temporary root in `setUpModule`; the image build runs `collectstatic` | U1-U4 |
| Chart render | `helm template` with `values.yaml` and `values-dev.yaml`, diffed against the current render; `ci/check_env_contract.py` | U6 |
| DEV check after deploy | Open `/`, `/objects`, `/team`, an object page and `/nights` on `seldon-dev.scimma.org`; confirm header, footer links, preview marker and version link; confirm `/api/v0/nights` still answers within its time budget | U6 |

The repository's CI builds images on `v*` tags only and runs no tests, so the test suite and `black` are the gates before review.

---

## Definition of Done

- All requirements R1-R18 hold, each covered by a test scenario above or, for R2 and R15 on DEV, by the post-deploy check.
- The service test suite passes, including the narrowed no-other-host test and the zero-query checks for Home and Team.
- `black` reports no changes on the changed Python files.
- The JSON API and the existing pages' content behave as before (R17); the only route change is the Objects list moving to `/objects`.
- `CHANGELOG.md` has the `[Unreleased]` entries and the maintainer guide exists.
- After the release, the DEV merge request carries both the image tag and the preview setting, and DEV shows the preview marker.
- No experimental or abandoned code remains in the diff.
