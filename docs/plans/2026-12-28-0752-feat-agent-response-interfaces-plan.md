---
title: Agent-Ready REST and MCP Interfaces - Plan
type: feat
date: 2026-12-28
topic: agent-response-interfaces
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Agent-Ready REST and MCP Interfaces - Plan

## Goal Capsule

- **Objective:** A researcher, a model developer or another SCiMMA service can ask what SELDON has forecast for Rubin objects, from a chat assistant or a program, and get an answer that says which model made it and how far to trust it.
- **Means:** Bring the existing REST API to the SCiMMA Agent Response Contract 1.1, add class search, and serve a public MCP endpoint with four question-shaped tools from the same code.
- **Product authority:**
  - This Product Contract, for behavior.
  - The SCiMMA Agent Response Contract, version 1.1, for the shape of HTTP responses. It is [version 1.0](https://github.com/scimma/agent-response-contract/blob/v1.0/SPEC.md) plus the two additions under Dependencies / Assumptions, and is not yet written.
  - `STRATEGY.md`, for the Distribution track and the service's boundaries.
  - Not active scope: forecasting submitted photometry, Hopskotch publication, sign-in and PROD (see How This Work Fits Together).
- **Execution profile:** Five pull requests across three repositories, in order: the contract, three in this repository, and the DEV deployment. The executor prepares each one; the maintainer reviews, merges, tags and releases.
- **Stop conditions:** Stop and ask if contract 1.1 is changed in review beyond U1, if serving MCP would need a new dependency, or if class search cannot meet its time target on DEV.
- **Open blockers:** None for starting. PR2 cannot merge until contract 1.1 is approved and tagged.

---

## Product Contract

### Summary

SELDON's stored results become available through one agent-ready interface, launched as a preview on DEV.
The REST API follows the Agent Response Contract, has an OpenAPI document and can search objects by class.
A public MCP endpoint answers four kinds of question: forecasts for named objects, top-scoring objects for a class, model performance and nightly activity, and what SELDON covers.

### Problem Frame

SELDON forecasts Rubin objects every night, but its results can be seen only by browsing its pages or by writing code against an API labeled unstable.
Someone who works through a chat assistant cannot reach them at all.

The question the maintainer expects first is "Find me the diaObjectIds and the forecasts for the top 10 SNIIn with the highest probabilities", for any class.
The API cannot answer it: objects can be listed by date or found by `diaObjectId`, but not searched or sorted by class.

An agent that calls the API today can also mislead the person it works for.
Class probabilities are returned with nothing to say that they are uncalibrated.
A mistyped parameter is ignored, so the agent gets an answer to a different question.
Errors do not say whether a retry can help.

Nobody has asked for this yet.
The maintainer is anticipating how researchers will work.

### Actors

- A1. Follow-up advocate: a researcher deciding whether an object is worth telescope time, asking through a chat assistant or a coding agent.
- A2. Model developer: a member of a team whose model SELDON runs, asking how a release performs on live alerts.
- A3. SCiMMA service or agent: a program that combines SELDON with Crossmatch or AstroDash and relies on the shared contract.
- A4. Assistant: the model in a chat application or coding tool that chooses a call and relays the answer to A1 or A2.
- A5. Maintainer: deploys the service, watches its use and decides whether the preview has earned a stable release.

### Key Decisions

- **One plan serves all three readers of stored results; submitted photometry is the next plan, tracked by scimma/seldon-service#79.** Governs R1-R26. (session-settled: user-approved - chosen over building submitted photometry in this plan, as a second stage or in the same release: it needs a path to a model worker, protection for live-alert forecasting and limits on use.)
- **REST is the existing API brought to the contract, and MCP is a second view of the same answers.** Governs R1, R19. (session-settled: user-directed - chosen over pages rendered by the service from an internal read layer: one API avoids a second source of truth. Settled in `docs/plans/2026-12-01-1448-feat-dev-cluster-deployment-plan.md`.)
- **SELDON targets contract 1.1, which adds what 1.0 cannot express.** Governs R1. (session-settled: user-directed - chosen over reporting broker alerts as `public_archive` under 1.0 and over following 1.0 with a documented exception: the first would misstate where the data came from, and the second gives up full conformance.)
- **The release is a preview on DEV.** Governs R5. (session-settled: user-directed - chosen over promising a stable shape on DEV and over waiting for PROD: the API stays free to change until PROD exists.)
- **The API changes in place, with no second version alongside it.** Outside scripts that read it today will break; none is known. Governs R6. (session-settled: user-approved - chosen over keeping the current shape for existing scripts: the API has always been labeled unstable.)
- **Each model gets its own ranked list.** Governs R10. (session-settled: user-approved - chosen over a default model and over making the caller choose: uncalibrated scores from two models cannot be compared, and a default would endorse one of them.)
- **The MCP tools are shaped around questions.** Governs R15-R18. (session-settled: user-approved - chosen over one tool per API operation and over adding each object's forecast track record: one call answers the expected first question with the least to build.)
- **Sorting by a class the caller names is a query, not a recommendation.** This stays within the `STRATEGY.md` boundary that ranking and prioritizing candidates is left to consumers. Governs R9, R13.
- **Class searches leave out sparse objects by default.** Governs R11. (session-settled: user-approved - chosen over listing them with warnings only: on DEV most objects are sparse, and the highest scores rest on 2 to 4 points.)
- **The preview protects capacity, not fairness between conversations.** Governs R22. (session-settled: user-approved - chosen over limits that tell apart users of one chat provider: that needs session tracking and a shared store for a preview with no known users.)
- **Size caps are settings, not constants.** Governs R26. (session-settled: user-directed - chosen over values fixed in code: the maintainer can then tune them without a release.)
- **No sign-in.** The results are already public on DEV. Governs R21.

### Requirements

**Contract conformance**

- R1. Every REST route under the API follows Agent Response Contract 1.1.
- R2. Every class probability in an answer is marked `uncalibrated` until its model has a published calibration measurement for that kind of input. A broker's supernova-likeness score shown in an answer carries the same mark and names its broker.
- R3. Every caveat in an answer carries a message a person can read, along with the code and details the model package gave.
- R4. A request with an unknown parameter, or a page size over the documented maximum, is refused by name.
- R5. The OpenAPI document describes every route, parameter, response member, status, error code, caveat code and limit, says that the API is a preview, and can be fetched without sign-in.
- R6. SELDON's web pages keep working through the change to the API's responses.

**Forecasts for named objects**

- R7. A caller can look up one or several `diaObjectId`s in one request and gets exactly one entry per input, in input order.
- R8. Each entry distinguishes an object with forecasts, an object waiting for a forecast, an object that has not qualified for one, an object whose forecasts were all refused or failed, and an object SELDON has no record of. For an unqualified object the answer says that no forecast is due unless a later detection qualifies. For an object with no record it says that the object either never arrived, or arrived, did not qualify within the 7-day hold and was dropped, and that it may still exist in Rubin data.

**Class search**

- R9. A caller can name a class and get the objects with the highest probability for it, highest first, with each object's `diaObjectId`, that probability, the time of the detection it came from, the number of light-curve points it was computed from and its caveats.
- R10. Without a named model, the answer holds one list per live model, each labeled with the model's name and version, and identifies the objects that appear on more than one list. Scores from different models are never merged into one order.
- R11. An object's score is the one from its latest class product by that model. The search covers objects whose latest such product comes from a detection in the last 14 nights, unless the caller gives another period. Scores that carry the model's sparse-light-curve caveat are left out unless the caller asks for them, and the answer says how many were left out.
- R12. Each listed object also shows the model's most probable class and that class's probability, because an object can score high for the named class and higher for another.
- R13. The answer states the period and that the order is by an uncalibrated model score, not by likelihood or follow-up priority. Each model's list gives the number of objects considered, how many of them have the named class as their most probable one, and the earliest night it covers, and says so when that is later than the start of the period.
- R14. A class that no live model knows is refused with the list of known classes. When only some models know the class, the others are named as not offering it.

**MCP tools**

- R15. A forecasts tool answers R7 and R8 for a chat-sized list of objects. For each model it gives the latest class probabilities, a summary of the latest flux forecast in each band, and any refusal or caveat. The summary gives a predicted peak time and brightness only when the forecast's maximum falls inside its window; otherwise it says that no peak falls inside, and gives the window's dates and the brightness at that edge. It also says whether the object has been observed in the band.
- R16. A class search tool answers R9 to R14 and includes the R15 forecast summary for each listed object, so one call answers "the top 10 SNIIn and their forecasts".
- R17. A performance tool reports, for a period, the stored comparison of flux forecasts with later observations, its head-to-head figures when it covers two models, and nightly intake, forecast, refusal and latency figures. The answer names the models compared and any live flux model left out, and says when the comparison is being rebuilt and has no figures.
- R18. A description tool lists the live models with their versions and classes, the brokers and their cuts, the default period and limits, the preview status and the contract's `does_not_answer` list. The same description is available over REST.
- R19. For the same object, model and moment, an MCP answer and a REST answer give the same facts, and an MCP answer carries the same provenance, calibration marks and caveats.
- R20. When an MCP answer is shortened, it says so, gives the full count, and includes a REST request that returns the rest. Each object in an answer links to its SELDON page and to the REST request for its full flux curve.

**Access and use**

- R21. The MCP endpoint is public and read-only, declares its tools read-only, and can be connected by pasting one URL into an assistant that supports custom connectors.
- R22. Class searches and lookups of several objects, from REST and MCP together, share one cap on how many run at once, set so that the web pages keep loading. MCP is not a cheaper way into the database than REST.
- R23. A caller over a limit gets the contract's `rate_limited` or `busy` answer, over REST and in the MCP equivalent.
- R24. Each MCP tool call is logged with its tool, inputs, result count, outcome and duration, without recording who made it. The records survive restarts and redeployments for at least the month in the Success Criteria.
- R25. The website gives the connector URL and setup steps for Claude and ChatGPT and links to the OpenAPI document. `README.md` and `docs/guides/running-a-forecast.md` no longer say that SELDON has no web interface, REST API or MCP interface.
- R26. Every cap on size, period, page and concurrency is a setting, and the OpenAPI document, the service description and refusal messages give the values in force.

```mermaid
flowchart TB
  A[Researcher or model developer in a chat] --> T[Assistant]
  T -->|tool call| M[MCP endpoint: four tools]
  C[Coding agent or SCiMMA service] -->|HTTP| R[REST API]
  W[SELDON web pages] -->|HTTP| R
  M --> S[Shared answers: forecasts, class search, performance, description]
  R --> S
  S --> D[(Stored results from every live model)]
```

### Key Flows

- F1. Finding candidates of a class
  - **Trigger:** A1 asks for the top 10 SNIIn and their forecasts.
  - **Actors:** A1, A4
  - **Steps:** A4 calls the class search tool; SELDON returns one list per model with forecast summaries; A4 presents both lists, says that the scores are uncalibrated, and points out objects on both.
  - **Outcome:** A1 has `diaObjectId`s, forecasts and links to follow, and knows where the models disagree.
  - **Covered by:** R9-R14, R16, R20
- F2. Making the case for one object
  - **Trigger:** A1 has a `diaObjectId` and asks what SELDON predicts for it.
  - **Actors:** A1, A4
  - **Steps:** A4 calls the forecasts tool; SELDON returns each model's latest result with its caveats; A1 opens the object's page for the full curve.
  - **Outcome:** A1 can cite a forecast with its model, version and caveats, or knows why there is none.
  - **Covered by:** R7, R8, R15, R19, R20
- F3. Checking a release
  - **Trigger:** A2 asks how a release is performing on recent nights.
  - **Actors:** A2, A4
  - **Steps:** A4 calls the performance tool for a period; SELDON returns the figures for the models it compares, names any it leaves out, and gives the nightly activity.
  - **Outcome:** A2 sees how the release performs without needing database access.
  - **Covered by:** R17
- F4. Combining services
  - **Trigger:** A3 holds a list of `diaObjectId`s from Crossmatch and wants their forecasts.
  - **Actors:** A3
  - **Steps:** A3 reads the OpenAPI document, sends the list in one request, and handles each entry by its status and any error by its code.
  - **Outcome:** Every input is accounted for, and one client library can read errors, provenance and caveats from both services.
  - **Covered by:** R1, R5, R7, R8

### Acceptance Examples

- AE1. **Covers R9, R10, R16.** Given two live models that both know SNIIn, when A1 asks for the top 10 SNIIn, then the answer holds two lists of up to 10 objects, each labeled with its model and version, with a forecast summary per object, and names the objects on both lists.
- AE2. **Covers R12.** Given an object a model scores 0.40 for SNIIn and 0.55 for SNIa, when it appears in the SNIIn list, then its entry shows both SNIIn 0.40 and the most probable class SNIa 0.55.
- AE3. **Covers R11.** Given an object whose earlier forecast scored 0.9 for SNIIn and whose latest scores 0.2, when the class is searched, then the object is ordered by 0.2.
- AE4. **Covers R14.** Given that only one live model knows TDE, when A1 asks for the top TDEs, then the answer holds that model's list and names the other model as not offering the class.
- AE5. **Covers R14.** Given a class name no model knows, when it is searched, then the request is refused and the refusal lists the known classes.
- AE6. **Covers R7, R8.** Given a request for five objects, one forecast, one waiting for a forecast, one not qualified, one refused by every model and one with no record, then five entries return in input order with five different statuses.
- AE7. **Covers R4.** Given a request with a misspelled parameter, then it is refused, the refusal names that parameter, and no result is returned.
- AE8. **Covers R2, R19.** Given a class probability shown through MCP, then it carries the same value and the same `uncalibrated` mark as in the REST answer.
- AE9. **Covers R22, R23.** Given one client sending REST class searches as fast as the edge limit allows, when someone opens a SELDON web page, then the page and its own API requests are still answered, and searches over the cap get `busy` with a time to retry.
- AE10. **Covers R11, R13.** Given fewer than 10 objects with a class product in the period, when the top 10 are asked for, then the answer returns those there are and says how many were considered.
- AE11. **Covers R9, R11, R13.** Given a model that gives most considered objects SNIIn as their most probable class, and many scores computed from 2 or 3 points, when SNIIn is searched, then the sparse scores are left out and counted, and the answer says how many of the considered objects have SNIIn as their most probable class.
- AE12. **Covers R15.** Given a flux forecast that only declines in a band, when the object is summarized, then no peak is reported for that band, and the answer gives the window's dates and the brightness at its start.
- AE13. **Covers R13.** Given a model release enabled two nights ago, when a class is searched over 14 nights, then that model's list says that it covers only the last two.
- AE14. **Covers R17.** Given three live models with flux forecasts, when A2 asks how they perform, then the answer gives figures for the two in the stored comparison and names the third as left out.

### Success Criteria

- Before the preview is announced, the F1 question is answered correctly on DEV from both Claude and ChatGPT, and each assistant tells the user that the scores are uncalibrated.
- A coding agent given only the OpenAPI document completes F4 without hand-written instructions.
- Within a month of the announcement, at least one person other than the maintainer gets a real answer through chat, confirmed by asking and visible in the R24 log.

### Scope Boundaries

**Deferred for later**

- Forecasting photometry a caller submits: the next plan, tracked by scimma/seldon-service#79. Until it ships, the `does_not_answer` list says that SELDON does not offer it.
- Looking up objects by TNS name or sky position. Crossmatch already turns both into `diaObjectId`s, and the `does_not_answer` list points there.
- Publishing forecasts to Hopskotch.
- Sign-in, per-user limits and the stable release on PROD.
- Each object's forecast track record beside its forecast.
- Comparing a new release with the one it replaces. It needs releases to overlap for several nights and a way to choose the pair compared; today the comparison covers the two live models registered last, and an old release is normally retired after one clean night.
- Limits that tell apart users of one chat provider, until PROD or until the R24 log shows that people get in each other's way.
- Redshift and other single-value model products, which the API does not return today.
- Listing the connector in Claude's or OpenAI's directories, and an `/llms.txt`.

**Outside this product's identity**

- SELDON's own choice of best targets, or any label that grades how reliable a forecast is.
- Merging or averaging the models' class probabilities.
- Calibrating a model's probabilities; that belongs to the team that owns the model.

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan covers the REST and MCP views of stored results. The rest is the current understanding of the Distribution track, not a committed roadmap.

- Forecasting submitted photometry over REST and MCP (scimma/seldon-service#79)
  - Depends on this plan's error, provenance and calibration shapes.
  - Still to decide: how a request reaches a model worker, how live-alert forecasting keeps priority (the reference forecaster already falls up to an hour behind in broker bursts, scimma/seldon-service#30), what limits apply, whether it needs sign-in, and which model heads it may use.
- Hopskotch broadcast
  - Can proceed independently of this plan.
  - Shares the calibration and caveat wording, so that a broadcast forecast and an API answer say the same thing.
- PROD deployment
  - Enables the stable release of this interface and a permanent address.
  - Still to decide: sign-in for any view.

### Dependencies / Assumptions

- Demand is assumed, not observed.
- The maintainer approves and tags contract 1.1 on `scimma/agent-response-contract`, with two additions: an `input.source` value for data that arrived on an alert stream, with the broker and detection it came from, and a rule that when parts of a response come from different models, each part carries its own `model` and `input`.
- R23 needs a limiter inside the application that acts before the edge limit. The edge limit cannot return the contract's error body and stays as a flood backstop.
- No outside program depends on the API's current shape.
- Claude and ChatGPT both accept a public MCP endpoint without sign-in, as Crossmatch's connector relies on.
- The `uncalibrated` mark assumes that neither model has a published calibration for its class probabilities. None is stated in this repository; the model teams can correct this.
- Claude's custom connectors work on every plan. OpenAI documents ChatGPT's for Business, Enterprise and Edu; the maintainer has an Edu account to test with.
- Changing the deployment needs a merge request on the `ncsa-caps-rse/seldon-k8s-gitops` project, which the maintainer merges.
- A model's class list is known from its products or its package, not from its declaration to the service, which names the head but not the classes.

### Sources / Research

- `docs/grounding/agent-response-contract-interfaces.md`: quotes with file and line pointers for the current API, stored data and model contract.
- `app/seldon/api/guard.py`, `app/seldon/api/views.py`: the current error body, the ignored unknown parameters and the lowered `limit`.
- `app/seldon/read/objects.py`, `app/seldon/read/comparison.py`, `app/seldon/read/nights.py`: the read functions that REST and MCP share. The comparison covers at most two models.
- `app/seldon/web/static/web/common.js`: the pages read the nested error message, so R6 needs a matching change there; `app/seldon/tests/test_api.py` pins the current shape.
- `docs/plans/2026-12-17-1546-fix-object-detail-lean-grids-plan.md`: a flux forecast can hold up to about 2,800 points, which is why R15 summarizes it.
- A sample of 60 objects from DEV on 2026-12-28, out of 12,534 listed for three nights: 57 carried the sparse-light-curve caveat for each current model. The reference model 2.1.0 gave SNIIn as the most probable class for 42, and its ten highest SNIIn scores rested on 2 to 4 points. The forecast maximum fell on an edge of the window for 171 of 360 per-band curves from the modular model 1.1.0 and 55 of 360 from the reference model.
- `app/seldon/intake/engine.py`: unqualified objects are deleted after the 7-day hold, which is why R8 says "no record".
- MCP [2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog) and Claude's [connector guidance](https://claude.com/docs/connectors/building/elicitation): the reason for KTD14.
- `docs/solutions/performance-issues/`: earlier cases of API requests exceeding the time or memory available.
- [Crossmatch MCP chat connector plan](https://github.com/scimma/crossmatch-service/blob/main/docs/plans/2026-10-05-0831-feat-mcp-chat-connector-plan.md): the precedent for question-shaped tools and shortened answers, and for limits by chat provider if they are taken up later.
- [Crossmatch agent-ready API plan](https://github.com/scimma/crossmatch-service/blob/main/docs/plans/2026-09-28-0914-feat-agent-ready-api-core-plan.md): the precedent for one entry per input and an OpenAPI document built from live settings.

---

## Planning Contract

Product Contract preservation: changed. R26 is new (size caps are settings), at the maintainer's direction. The deferred questions are resolved in the KTDs below. Every other requirement is unchanged.

### Key Technical Decisions

**Shared answers and stored scores**

- KTD1. **REST and MCP call the same read functions.** Lookup, class search, performance and description each have one function that returns plain dictionaries, under `app/seldon/read/`, already carrying model, input, calibration and caveats. The API layer adds the envelope and the MCP layer shortens. Neither runs queries of its own, which is how R19 holds. Performance gets no new REST route: its function combines the reads behind the existing comparison and nights routes, and only the MCP tool calls it.
- KTD2. **A stored table holds each object's latest class scores per deployment head, refreshed by the `summarize_nights` job.** Governs R9-R13. The job runs every 5 minutes on DEV, so a search can lag by about that much, and every answer says when the scores were refreshed. (session-settled: user-approved - chosen over reading raw products on each request: request time then grows with products in the period, which failed twice on the Nights page.) See `docs/solutions/performance-issues/request-budget-overrun-can-be-orm-instances-not-sql.md`. Writing the rows from the forecast worker was rejected because it would need a separate backfill step and would let a derived-data fault fail a forecast.
- KTD3. **The refresh advances a product-id watermark, but only past products stored at least 10 minutes before the oldest transaction still open in the database began.** Later products are read again on each run, so one that commits late is not missed however long its transaction took. The job must use the same database role as the workers, as it does today, to see when their transactions began. The upsert replaces a row only when the new product's detection is later in `(observed_mjd, dia_source_id)`, so repeats and out-of-order commits are harmless. The first build uses the same path. Until it has caught up, class search answers `service_unavailable` with a time to retry, because a partial ranking would look complete.
- KTD4. **Forecast summaries are computed at request time.** An answer covers a bounded number of objects, and the object page already reads the newest grid this way. Payloads are read only for the products chosen, never through a join over all outcomes (`docs/solutions/performance-issues/object-page-oom-from-unused-stored-light-curves.md`).
- KTD5. **Lookups cover live models, and fall back to retired releases only when no live model has any outcome for the object.** Governs R7, R8, R15. Fallback entries are marked retired. (session-settled: user-approved - chosen over listing every release: answers would grow with each release.)

**Contract shape**

- KTD6. **Where `model` and `input` go is fixed by the route, not by the data returned.** A route whose parts can come from different models puts them on each part, even when only one model contributed; this is the rule contract 1.1 adds. The single-forecast route always answers from one model and keeps them in `provenance`, as 1.0 requires. `model.version` is the package version. Names inside `input` follow the tagged text of 1.1.
- KTD7. **Existing codes move to shared ones.** `object_not_found` and `forecast_not_found` become `not_found`. `range_too_large` becomes `invalid_parameter` naming `from_night`. `api_status` stays as an extra member with the value `preview`.
- KTD8. **Each route declares its parameters once.** The guard refuses undeclared ones with `unsupported_parameter`, and the OpenAPI document is built from the same declarations, the settings and the code lists, so the two cannot drift apart.
- KTD9. **The service writes caveat messages.** The model contract's caveats have a code and detail but no message. An unknown code is kept as given with a general message.

**Limits and settings**

- KTD10. **Caps are `SELDON_`-prefixed settings, validated when the process starts.** Governs R26. They are listed under Settings below. (session-settled: user-directed - chosen over constants in code: a cap can then be changed on DEV through gitops without a release.)
- KTD11. **The heavy-request cap uses Postgres advisory locks.** Governs R22, R23. A heavy request tries each of N transaction-scoped locks without waiting and answers `busy` when all are held. The locks span worker processes and pods, need no cache, and are released if a process dies. Heavy means a REST class search, a REST lookup of more than one object, or any MCP tool that reads forecast data. (session-settled: user-approved - counting every such tool was chosen over counting only the slow ones: MCP would otherwise be a cheaper route to the same queries.)
- KTD12. **The service sends `busy` but not `rate_limited`.** No per-caller limit exists in this plan. Traefik's per-address limit stays as the flood backstop, and its bare `429` is documented as outside the contract. `/mcp` keeps the site-wide edge limit, because everyone on one chat provider shares a few addresses and a `429` breaks their connection.

**MCP**

- KTD13. **MCP is a hand-written, stateless Django view at `POST /mcp`, with no new dependency.** (session-settled: user-approved - chosen over the MCP SDK: the sibling service runs this shape in the same kind of web pod.) Crossmatch's `crossmatch/chat_mcp/` is the pattern, without its session IDs, caller classes or cache-based limits.
- KTD14. **One address serves protocol 2026-07-28 and the older handshake versions.** Anthropic asks servers to target 2026-07-28 and keep serving older versions, because some Claude connections still open with `initialize`. A request whose `_meta` names a protocol version is handled by the new rules; anything else by the old ones. The older versions are 2025-03-26, 2025-06-18 and 2025-11-25. Batches are refused, which departs from 2025-03-26 only; Crossmatch does the same.
- KTD15. **Tool failures the assistant can act on are tool results with `isError` set, holding the contract's error body.** JSON-RPC errors are kept for protocol faults and unknown tools. Successful results carry the same JSON as text and as `structuredContent`.
- KTD16. **Tool-call records are database rows, deleted after a set number of days.** Governs R24. A row is written after the answer's read-only transaction ends, and a failed write is logged without failing the answer. (session-settled: user-approved - chosen over pod logs, which are lost on every redeploy.)

### Settings

| Setting | Default | Meaning |
|---|---|---|
| `SELDON_API_LOOKUP_MAX_OBJECTS` | 100 | Most objects in one REST lookup |
| `SELDON_MCP_LOOKUP_MAX_OBJECTS` | 20 | Most objects in one chat lookup |
| `SELDON_API_CLASS_SEARCH_DEFAULT` | 10 | REST class search results when no number is given |
| `SELDON_API_CLASS_SEARCH_MAX` | 50 | Most REST class search results per model |
| `SELDON_MCP_CLASS_SEARCH_DEFAULT` | 10 | Chat class search results when no number is given |
| `SELDON_MCP_CLASS_SEARCH_MAX` | 20 | Most chat class search results per model |
| `SELDON_API_MAX_NIGHTS` | 31 | Longest period over REST |
| `SELDON_MCP_MAX_NIGHTS` | 31 | Longest period in chat |
| `SELDON_API_PAGE_MAX` | 200 | Largest list page; at least 100, which the Comparison page asks for |
| `SELDON_HEAVY_REQUEST_LIMIT` | 2 | Heavy requests at once |
| `SELDON_TOOL_CALL_RETENTION_DAYS` | 90 | Days a tool-call record is kept; at least 31 |
| `SELDON_TOOL_CALL_RECORDING` | true | Whether tool calls are recorded; off while the database is being restored |
| `SELDON_DESCRIBED_BROKERS` | none | Names of the brokers in use, for the service description |
| `SELDON_PUBLIC_BASE_URL` | none | Public address used in links; only the web server requires it |

Every number must be a positive integer, and a default must not exceed its maximum.
The consumer, forecasters and scheduled jobs load the same Django settings, so they must start without a public address; the web server refuses to.
Where a route's own default period is longer than the maximum, the maximum applies.

### Object statuses

A lookup entry takes the first status that applies.

| Status | When |
|---|---|
| `invalid` | The input is not a decimal `diaObjectId`; the entry carries an `error` |
| `no_record` | SELDON has no such object |
| `forecast` | A model covered by KTD5 has a product for it |
| `not_qualified` | No detection has qualified the object |
| `awaiting_forecast` | A live model still owes an outcome |
| `no_forecast` | None of the above: outcomes were refusals or failures, or no enabled model covered it; the entry says which |

Entries for `forecast` still list newer refusals and failures by model.

### High-Level Technical Design

How stored results reach an answer:

```mermaid
flowchart TB
  FW[Forecast workers] --> P[(Products)]
  P --> J[summarize_nights job, every 5 minutes]
  J --> CS[(Latest class scores)]
  P --> RL[Shared read functions]
  CS --> RL
  NS[(Night summaries and stored comparison)] --> RL
  G[Guard: read-only, time budget, heavy cap] --> RL
  REST[REST routes] --> G
  MCP[MCP tools] --> G
  MCP --> TC[(Tool-call records)]
  J -->|deletes old rows| TC
```

One class search from a chat:

```mermaid
sequenceDiagram
  participant C as Chat provider
  participant M as MCP view
  participant G as Guard
  participant D as Postgres
  C->>M: tools/call, class SNIIn
  M->>M: Check protocol version and arguments
  M->>G: Run as a heavy request
  G->>D: Read-only transaction, try lock slots
  alt every slot is held
    G-->>M: busy, retry after
  else a slot is free
    G->>D: Rank scores, then read grids of listed objects
    G-->>M: One list per model
  end
  M->>D: Store the tool-call record
  M-->>C: Tool result
```

How `/mcp` picks its rules:

```mermaid
flowchart TB
  A[POST /mcp] --> O{Origin header present and not allowed?}
  O -->|yes| F[403]
  O -->|no| V{_meta names a protocol version?}
  V -->|yes| N{Version and headers valid?}
  N -->|no| E[400 with the MCP error code]
  N -->|yes| S[server/discover, tools/list, tools/call]
  V -->|no| L[initialize, ping, notifications, tools/list, tools/call]
```

### Assumptions

- About 20,000 objects per live model had a class product in the last 14 nights on DEV (2026-12-28), so ranking reads tens of thousands of small rows, not products.
- A deployment's class list is read from its newest stored class scores. A live model with none yet is named as having no scores so far.
- "The earliest night it covers" (R13) is the night the deployment's class head was first enabled, since claims are created only from then on.
- The number of points behind a score (R9) is the number in the packet the model was given. Caveats say when a model used fewer.

---

## Implementation Units

| Unit | Title | Main files | Depends on |
|---|---|---|---|
| U1 | Draft contract 1.1 | `SPEC.md` in the contract repository | - |
| U2 | Settings, envelope and errors | `app/seldon/config/api.py`, `app/seldon/api/guard.py`, `common.js` | - |
| U3 | Model, input, calibration and caveats on existing routes | `app/seldon/read/objects.py`, `object.js` | U2 |
| U4 | Latest class scores | `app/seldon/models.py`, `app/seldon/read/class_store.py` | - |
| U5 | Object forecasts and summaries | `app/seldon/read/forecasts.py` | U3 |
| U6 | Class search | `app/seldon/read/class_search.py` | U4, U5 |
| U7 | Heavy-request cap | `app/seldon/api/guard.py` | U2 |
| U8 | New REST routes and OpenAPI | `app/seldon/api/views.py`, `app/seldon/api/openapi.py` | U5, U6, U7 |
| U9 | MCP endpoint and tools | `app/seldon/mcp/` | U8 |
| U10 | Tool-call records | `app/seldon/models.py`, `app/seldon/mcp/records.py` | U9 |
| U11 | Connect page and documentation | `app/seldon/web/`, `README.md` | U9 |
| U12 | DEV deployment | `apps/seldon-service/` in the gitops repository | U2-U11 released |

### PR1: Contract 1.1 (`scimma/agent-response-contract`)

Waits on: nothing.

### U1. Draft contract 1.1

- **Goal:** The contract can say that data came from an alert stream and that one answer used several models.
- **Requirements:** R1; KTD6.
- **Dependencies:** None.
- **Files** (in `scimma/agent-response-contract`): `SPEC.md`, `CHANGELOG.md`.
- **Approach:**
  1. In section 7, add the `input.source` value `alert_stream`, with optional `brokers` and the alert's detection identifier. Both are optional because an aggregate draws on many alerts.
  2. Add the rule that a route whose parts can come from different models always puts `model` and `input` on each part and omits them from the top-level `provenance`. A route that answers from one model is unchanged. Say that 1.0 did not define answers from several models, which is why this is a minor change.
  3. Give one JSON example for each addition and change the current version to 1.1 in section 2.
  4. Leave section 13 as the dated record it is.
- **Execution note:** That repository is not recorded as set up for the machine account. Prepare a local branch and give the maintainer the push, pull request and tag commands.
- **Test expectation:** none -- the repository holds only text.
- **Verification:** Each change is one that section 2 allows in a minor version, and the maintainer has tagged `v1.1`.

### PR2: The existing API follows the contract (`scimma/seldon-service`)

Waits on: PR1 (merge order only; `v1.1` must be tagged before this merges, because the API reports that version).

Separate because the maintainer reviews every pull request here, and U2-U11 together are too much to review well in one sitting. The same reason separates PR3 and PR4.

### U2. Settings, envelope and errors

- **Goal:** Every existing route answers with the contract's envelope, errors and refusals, and no cap is fixed in code.
- **Requirements:** R1, R4, R6, R26; KTD6, KTD7, KTD8, KTD10; AE7.
- **Dependencies:** None.
- **Files:** `app/seldon/config/api.py` (new), `app/seldon/api/guard.py`, `app/seldon/api/views.py`, `app/seldon_project/settings.py`, `app/seldon/web/static/web/common.js`, `docker/docker-compose.dev.yaml`, `app/seldon/tests/test_api_settings.py` (new), `app/seldon/tests/test_api.py`.
- **Approach:**
  1. Add the settings class, in the style of the other classes under `app/seldon/config/`, and load it when Django starts.
  2. Give `ApiError` its `retryable`, `param` and `params` members, and flatten the error body. `retry_after_seconds` equals the `Retry-After` header.
  3. Let `api_endpoint` take the route's declared parameters and refuse any other before the database is touched.
  4. Refuse a `limit` over the maximum by name instead of lowering it.
  5. Add `provenance` to every success response.
  6. Read the flat `message` in `common.js`.
- **Execution note:** Change the pinned assertions in `test_api.py` first, so they describe the new shape before the code does.
- **Patterns to follow:** `app/seldon/config/intake.py` for settings; `crossmatch/api/errors.py` in `scimma/crossmatch-service` for the error body.
- **Test scenarios:**
  - Covers AE7. `objects?limt=5` gives 400 `unsupported_parameter` with `param` `limt`, and no query runs.
  - `limit` one over the maximum is refused with `invalid_parameter`, `param` `limit` and the maximum in the message.
  - With `SELDON_API_PAGE_MAX` overridden to 120, a limit of 120 is accepted and 121 refused.
  - With `SELDON_API_MAX_NIGHTS` overridden to 10, a comparison request with no range covers 10 nights.
  - Startup fails, naming the setting, for a cap of 0, a non-integer, a default above its maximum, a page maximum of 99 and a retention of 30 days.
  - Django's settings load without `SELDON_PUBLIC_BASE_URL`; the web server does not start without it, or with a value that is not an http(s) URL.
  - An unreachable database gives 503 with equal `Retry-After` and `retry_after_seconds`, and `retryable` true.
  - An unknown path, a POST and an unexpected exception each give the flat body with the shared code, and the exception text is absent.
  - Each existing route's success body has `provenance` with the service version and contract version 1.1.
- **Verification:** The existing API tests pass in the new shape, and each page shows a readable message for a forced error.

### U3. Model, input, calibration and caveats on existing routes

- **Goal:** Every model result and score the existing routes return says where it came from and how far to trust it.
- **Requirements:** R1, R2, R3, R6; KTD6, KTD9.
- **Dependencies:** U2.
- **Files:** `app/seldon/read/caveats.py` (new), `app/seldon/read/labels.py` (new), `app/seldon/read/objects.py`, `app/seldon/read/comparison.py`, `app/seldon/management/commands/alert_report.py`, `app/seldon/web/static/web/object.js`, `app/seldon/tests/test_read_objects.py`, `app/seldon/tests/test_read_caveats.py` (new), `app/seldon/tests/test_alert_report.py`.
- **Approach:**
  1. Make an outcome's `caveats` a list of objects with code, message and detail, and drop `caveat_details`.
  2. Add `model` and `input` to each outcome and compared model, and to `provenance` on the single-forecast route. Keep the existing `package_name`, `package_version` and `head` members, which the forecast route takes as parameters.
  3. Put `calibration` beside each probability map and beside the qualifying event's SN-like score, which already names its broker.
  4. Keep `alert_report` printing codes.
- **Test scenarios:**
  - Each caveat code in the model contract gives a message that uses its detail values.
  - An unknown caveat code is returned unchanged with the general message.
  - A caveat whose detail lacks an expected key still gives a message.
  - An outcome with class probabilities has `calibration` `uncalibrated` beside the map, not inside it.
  - A qualifying event with an SN-like score has the mark and its broker.
  - The single-forecast route has `model` and `input` in `provenance`; the object route has them on each outcome only, also when one model answered.
  - An outcome's `input` has source `alert_stream`, the delivering brokers and its `diaSourceId` as a string.
  - The `alert_report` output is unchanged.
- **Verification:** The object page shows caveats as text for an object with a sparse light curve.

### PR3: Class search, lookup and OpenAPI (`scimma/seldon-service`)

Waits on: PR2 (merge order only).

Separate because one careful review cannot cover U2-U11 at once.

### U4. Latest class scores

- **Goal:** Each object's latest class scores by each deployment head are ready to rank.
- **Requirements:** R9, R11, R13; KTD2, KTD3; AE3.
- **Dependencies:** None.
- **Files:** `app/seldon/models.py`, `app/seldon/migrations/0018_class_scores.py` (new), `app/seldon/read/class_store.py` (new), `app/seldon/management/commands/summarize_nights.py`, `app/seldon/tests/test_class_store.py` (new), `app/seldon/tests/test_summarize_nights.py`.
- **Approach:**
  1. One row per object, deployment and head holds the probabilities, most probable class, detection identifier and observation time, point count, caveats, a sparse flag, and the product it came from. Index deployment, head and observation time.
  2. A state row holds the watermark, whether the first build is complete, and the last refresh time. The time is set only by a run that catches up, so a backlog never looks current.
  3. `summarize_nights` refreshes scores in batches under their own advisory lock before it does the nights, using at most a quarter of its time cap. A failure in either part is logged, does not stop the other, and makes the command exit with an error.
- **Patterns to follow:** `app/seldon/read/night_store.py` for the lock, time cap and state row.
- **Test scenarios:**
  - Covers AE3. Scores of 0.9 then 0.2 for one object leave one row with 0.2.
  - Processing the later detection's product first gives the same row.
  - Running twice changes nothing.
  - A product with a lower id whose transaction stays open for more than 10 minutes, while a higher id is processed, is picked up once it commits. This needs two real connections.
  - Two deployments and an object give two rows.
  - Flux and scalar products are ignored.
  - A run stopped by its time cap leaves the build incomplete and the refresh time unchanged, and the next run finishes it.
  - A failure in the score refresh still lets the nights be summarized, and the command exits with an error.
- **Verification:** On a database with stored products, one or more runs reach a complete state whose rows match a direct query for the latest product per object.

### U5. Object forecasts and summaries

- **Goal:** One function answers for a list of objects, with a status and a short forecast summary for each.
- **Requirements:** R7, R8, R15, R19; KTD1, KTD4, KTD5; AE6, AE12.
- **Dependencies:** U3.
- **Files:** `app/seldon/read/forecasts.py` (new), `app/seldon/tests/test_read_forecasts.py` (new).
- **Approach:**
  1. Resolve all objects, claims and products in a fixed number of queries, then apply the Object statuses table.
  2. For each model, give the latest class probabilities, the latest flux summary, and any later refusal or failure.
  3. For each band, find the maximum of the flux grid. At the first or last grid time it is an edge, not a peak (R15). Give brightness as flux in nJy and AB magnitude, with no magnitude when the flux is not positive.
  4. Take "observed in the band" from the object's stored points.
- **Test scenarios:**
  - Covers AE6. Five objects, one of each kind, give five statuses in input order.
  - Covers AE12. A declining band reports no peak, the window's dates and the brightness at its start.
  - A band peaking inside the window reports that time and brightness; a rising band reports its end.
  - A band with a flat maximum reaching the window's edge is reported as an edge.
  - A band with no stored points is marked not observed.
  - The same identifier given twice gives two entries.
  - An object with only a retired release's product is `forecast`, marked retired. One with a live refusal and a retired product shows only the live model and is `no_forecast`.
  - A newer refusal appears beside an older product.
  - The number of queries is the same for 2 and 20 objects.
- **Verification:** For one object, the summary agrees with the grid the object detail returns.

### U6. Class search

- **Goal:** One function ranks objects for a named class, one list per live model.
- **Requirements:** R9-R14, R19; KTD1, KTD2; AE1, AE2, AE4, AE5, AE10, AE11, AE13.
- **Dependencies:** U4, U5.
- **Files:** `app/seldon/read/class_search.py` (new), `app/seldon/tests/test_read_class_search.py` (new).
- **Approach:**
  1. Match the class name without regard to case, against the classes in each live deployment's newest scores.
  2. Rank by the class's probability, then by later observation, then by `diaObjectId`.
  3. Count objects in the period, those left out as sparse, those considered (the rest), and those of the considered whose most probable class is the named one.
  4. When the period ends before the current night, say that objects with a newer class product are not listed, because only each object's latest scores are ranked (R11). The OpenAPI and tool descriptions say the same.
  5. Attach U5 summaries for the listed objects in one call.
- **Test scenarios:**
  - Covers AE1. Two models give two labeled lists with summaries, and objects on both are named.
  - Covers AE2. An entry shows SNIIn 0.40 and SNIa 0.55.
  - Covers AE4. A class one model knows gives its list and names the other model.
  - Covers AE5. An unknown class is refused with the known classes in an extra member.
  - Covers AE10. Three qualifying objects for a limit of 10 give three entries and the count.
  - Covers AE11. Sparse scores are left out and counted, and appear when the caller includes them.
  - Covers AE13. A head enabled two nights ago says its coverage starts there.
  - An object scored inside a past period and again after it is not listed, and the answer says why.
  - `sniin` finds `SNIIn`.
  - A retired deployment's scores never appear, and a live model without scores is named.
  - An incomplete first build gives `service_unavailable` with a time to retry.
  - Equal probabilities keep a stable order across pages.
- **Verification:** On DEV data, the default search finishes within half the request budget.

### U7. Heavy-request cap

- **Goal:** Heavy requests cannot occupy every web worker.
- **Requirements:** R22, R23; KTD11, KTD12; AE9.
- **Dependencies:** U2.
- **Files:** `app/seldon/api/guard.py`, `app/seldon/tests/test_api_heavy_cap.py` (new).
- **Approach:** Take a lock slot inside the guard's read-only transaction, before any other work. The lock is released when the transaction ends.
- **Test scenarios** (the first four need real connections, so use a transaction test case):
  - Covers AE9. With both slots held by other connections, a heavy request gets 503 `busy` with a time to retry, and an ordinary object request succeeds.
  - When one holder finishes, the next heavy request succeeds.
  - When a holder's connection is closed without committing, its slot is free.
  - With the limit overridden to 1, a second heavy request gets `busy`.
  - A heavy request that raises an error releases its slot.
- **Verification:** The lock keys differ from every other advisory lock key in `app/seldon/`.

### U8. New REST routes and OpenAPI

- **Goal:** A program can look up, search and describe SELDON's results from one published document.
- **Requirements:** R1, R4, R5, R7-R14, R18, R20, R26; KTD8, KTD10; F4.
- **Dependencies:** U5, U6, U7.
- **Files:** `app/seldon/api/urls.py`, `app/seldon/api/views.py`, `app/seldon/api/openapi.py` (new), `app/seldon/read/service.py` (new), `app/seldon/tests/test_api_forecasts.py`, `app/seldon/tests/test_api_class_search.py`, `app/seldon/tests/test_openapi.py`, `app/seldon/tests/test_read_service.py` (all new).
- **Approach:**
  1. Add four GET routes under `/api/v0/`: `forecasts` (comma-separated `dia_object_ids`), `class-search` (`class`, optional `package_name` and `package_version`, `from_night`, `to_night`, `limit`, `offset`, `include_sparse`), `service` and `openapi.json`. GET keeps the read-only guard as it is and lets a chat answer give a plain link.
  2. Mark `class-search`, and `forecasts` with more than one object, as heavy.
  3. The service description covers R18 and says that TNS names and positions are looked up at Crossmatch. It takes the brokers from `SELDON_DESCRIBED_BROKERS` and their cuts from `app/seldon/config/brokers.py`, because the web pod has neither the consumer's broker switches nor its credentials.
  4. Build the OpenAPI document from the route declarations, settings and code lists, with one example per route.
- **Patterns to follow:** Crossmatch's `crossmatch/tests/test_openapi_completeness.py`.
- **Test scenarios:**
  - A lookup of a valid, a malformed and an unknown identifier returns 200 with three entries; the malformed one has `error` with `param` `dia_object_ids[1]`.
  - One object over the lookup maximum is refused as a whole, naming the maximum.
  - `class-search` without `class` is refused with `param` `class`.
  - `class=SNIb%2Fc` works.
  - `offset` returns the next objects of each model's list.
  - Every URL pattern under the API appears in the OpenAPI document, and every declared parameter, status, error code and caveat code appears too.
  - Overriding a cap changes the number in both the OpenAPI document and the service description.
  - With no broker credentials set, the description lists the named brokers with their roles and cuts.
  - An unknown broker name stops the web server at startup.
  - The description lists live models only and includes a `does_not_answer` entry for submitted photometry.
- **Verification:** An OpenAPI validator accepts the document. A coding agent given only the document completes F4 on the development stack's database.

### PR4: MCP (`scimma/seldon-service`)

Waits on: PR3 (merge order only).

Separate because one careful review cannot cover U2-U11 at once.

### U9. MCP endpoint and tools

- **Goal:** Claude and ChatGPT can connect to one URL and ask the four kinds of question.
- **Requirements:** R15-R23; KTD1, KTD11, KTD13, KTD14, KTD15; F1, F2, F3; AE1, AE8, AE14.
- **Dependencies:** U8.
- **Files:** `app/seldon/mcp/__init__.py`, `app/seldon/mcp/protocol.py`, `app/seldon/mcp/views.py`, `app/seldon/mcp/tools.py`, `app/seldon/mcp/projection.py`, `app/seldon/read/performance.py`, `app/seldon/tests/test_mcp_protocol.py`, `app/seldon/tests/test_mcp_tools.py`, `app/seldon/tests/test_read_performance.py` (all new), `app/seldon_project/urls.py`.
- **Approach:**
  1. `protocol.py` holds version choice, envelope checks and error codes for both sets of rules, following the [2026-07-28 transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) and [versioning](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning) pages.
  2. The tools are `get_object_forecasts`, `find_top_objects_for_class`, `summarize_model_performance` and `describe_seldon`. Each has a title, `readOnlyHint` true, `destructiveHint` false and an input schema that allows no extra arguments.
  3. The first three are heavy. Every tool runs under the guard.
  4. Identifiers are accepted as strings. A JSON number is refused with a message asking for a string, because a client may already have rounded it.
  5. `projection.py` shortens an answer, records what it left out, and builds the REST and page links from `SELDON_PUBLIC_BASE_URL`.
  6. `performance.py` joins the stored comparison and night summaries, without residual rows or histogram bins, and names live flux models that were left out.
  7. The descriptions and server instructions tell the assistant to say that scores are uncalibrated and never to merge the models' lists.
- **Test scenarios:**
  - An older client's `initialize`, `notifications/initialized`, `tools/list` and `tools/call` sequence works, and an unsupported version is answered with 2025-11-25.
  - A 2026-07-28 client's `server/discover`, `tools/list` and `tools/call` work without `initialize`, with the result members that version requires.
  - Under the new rules, a missing required `_meta` member, a header that disagrees with the body, an unsupported version and an unknown method each give the status and code the specification sets.
  - GET and DELETE give 405, a batch 400, and a disallowed `Origin` 403. A request with no `Origin` is served.
  - Covers AE1. The class tool returns two lists with summaries in one call.
  - Covers AE8. For one object, probabilities, calibration, provenance and caveats equal the REST answer's.
  - Covers AE14. With three live flux models, the performance tool names the one left out.
  - The performance tool says when the comparison is being rebuilt.
  - A bad argument and a `busy` refusal come back as `isError` results holding the contract's error body.
  - A lookup of 25 objects answers the first 20, gives the full count, and links to a REST request for the rest.
  - Largest answers at the default caps stay under 150,000 characters, Claude's documented limit.
- **Verification:** The MCP Inspector lists and calls all four tools under both sets of rules.

### U10. Tool-call records

- **Goal:** The maintainer can see for at least a month how the tools were used.
- **Requirements:** R24; KTD16.
- **Dependencies:** U9.
- **Files:** `app/seldon/models.py`, `app/seldon/migrations/0019_tool_calls.py` (new), `app/seldon/mcp/records.py` (new), `app/seldon/mcp/views.py`, `app/seldon/management/commands/tool_calls.py` (new), `app/seldon/management/commands/summarize_nights.py`, `app/seldon/tests/test_mcp_records.py` (new).
- **Approach:**
  1. A row holds the time, tool, declared inputs, result count, outcome code and duration. Undeclared arguments are recorded by name only, and stored inputs are cut at a fixed length.
  2. `summarize_nights` deletes rows older than the retention setting.
  3. No row is written when `SELDON_TOOL_CALL_RECORDING` is false.
  4. `manage.py tool_calls` prints recent records and a count per tool and outcome, so that reading them needs no database client.
- **Test scenarios:**
  - A successful call, a bad argument and a `busy` refusal each leave one row with the right outcome.
  - No row holds an address, header, user agent or session value.
  - An undeclared argument's value is not stored.
  - A failed insert still returns the answer and logs the failure.
  - With recording off, a call is answered and leaves no row.
  - A row one day past the retention is deleted; one a day short of it is kept.
- **Verification:** The command shows a call made through the endpoint.

### U11. Connect page and documentation

- **Goal:** A researcher can connect Claude or ChatGPT from the website, and no document says the interfaces are missing.
- **Requirements:** R5, R6, R25.
- **Dependencies:** U9.
- **Files:** `app/seldon/web/templates/web/connect.html` (new), `app/seldon/web/templates/web/base.html`, `app/seldon/web/templates/web/home.html`, `app/seldon/web/urls.py`, `app/seldon/web/views.py`, `app/seldon/tests/test_web.py`, `README.md`, `docs/guides/running-a-forecast.md`, `docs/guides/using-the-api.md` (new), `deploy-contract.yaml`, `CHANGELOG.md`.
- **Approach:**
  1. The page gives the connector URL from `SELDON_PUBLIC_BASE_URL`, numbered steps for each assistant, three example questions, the preview status and what calls are recorded.
  2. It says which plans each vendor documents: every Claude plan, and ChatGPT Business, Enterprise and Edu.
  3. The guide lists every setting and how to read tool-call records. `deploy-contract.yaml` requires the public address for the web component only.
  4. The changelog lists the breaking API changes.
- **Test scenarios:**
  - The page shows the URL built from the setting and links to the OpenAPI document.
  - Home and the footer link to the page and say "preview".
- **Verification:** The steps match what each vendor's connector screen shows when followed on DEV.

### PR5: DEV deployment (`ncsa-caps-rse/seldon-k8s-gitops`)

Waits on: PR4, released. The release must be published before this merges, because the merge deploys that image.

Separate because it is another repository with its own deployment review, and it needs the published release.

### U12. DEV deployment

- **Goal:** DEV runs the release with room for the pages.
- **Requirements:** R21, R22, R26.
- **Dependencies:** U2-U11, released.
- **Files** (in the gitops repository): `apps/seldon-service/values.yaml`, `apps/seldon-service/values-dev.yaml`, `apps/seldon-service/templates/deployment-web.yaml`, `apps/seldon-service/templates/cronjob-nights-summary.yaml`, `apps/seldon-service/templates/ingress.yaml`, `apps/seldon-service/templates/middleware-buffering.yaml` (new), `apps/seldon-service/templates/_helpers.yaml`, `.gitlab-ci.yml`.
- **Approach:**
  1. Set the image tag, four gunicorn workers, and `SELDON_PUBLIC_BASE_URL` from the ingress host.
  2. Expose every setting in the Settings table as a chart value, passing the retention setting to the `nights-summary` job.
  3. Point `CONTRACT_REF` at the release commit.
  4. Set the broker names from the consumer's enabled brokers. A future change to a broker's cut must be set on the web container too.
  5. Turn tool-call recording off while `holdWriters` is true, and correct the two comments that say the web pod only reads. The web pod stays up during a restore, and a row written then can make the restore fail.
  6. Add a Traefik buffering middleware with a 64 KB body limit to the site's ingress. `/mcp` is the first route that reads a request body, and without buffering a few stalled uploads could hold every worker.
  7. Add no ingress: `/mcp` is already under the site's route.
- **Test expectation:** none in the application -- the repository's `env-contract` job checks the variables.
- **Verification:** The web pod's memory stays under its 1 GiB limit during a burst of class searches, and the DEV checks in the Verification Contract pass.

---

## Verification Contract

| Check | Applies to | Passes when |
|---|---|---|
| `run/seldonctl test` | U2-U11 | All tests pass, including those for every AE |
| `run/seldonctl worker-test` for each model package | U3, U4 | The worker images still start and store products on the changed models |
| `black --check` on changed Python files | U2-U11 | No changes needed |
| `manage.py makemigrations --check --dry-run` | U4, U10 | No missing migrations |
| Read the two new migrations | U4, U10 | They only create tables and indexes, so the previous release can run on the migrated database |
| Class search on DEV with default arguments, 20 times | U6, U12 | Every answer within 2.5 s, half the request budget |
| Two of the largest allowed REST lookups and class searches at once on DEV | U8, U12 | Each answers within the request budget and the web pod stays under its memory limit; otherwise lower the caps |
| Ten `POST /mcp` requests with unfinished bodies held open on DEV | U9, U12 | Pages and the health check still load |
| REST class searches at the edge limit while loading each page on DEV | U7, U12 | Pages load and over-cap searches get `busy` |
| F1 question from Claude and from the maintainer's ChatGPT Edu account | U9, U12 | Both lists are right and the assistant says the scores are uncalibrated |
| F4 by a coding agent given only the OpenAPI document | U8, U12 | Completed without other instructions |

The service repository's only workflow builds release images, so pull requests get no test run in CI.
The local test results go in each pull request's description.

---

## Definition of Done

- Contract 1.1 is tagged, and the API reports it.
- Every unit's test scenarios exist and pass, and every check in the Verification Contract has passed.
- No cap in the Settings table is also written as a constant in code, and the published values match the running settings.
- The first build of class scores is complete on DEV.
- Claude and ChatGPT have both answered the F1 question correctly before the preview is announced.
- `CHANGELOG.md` names the breaking API changes.
- The plan, its grounding dossier and the `CONCEPTS.md` entry are committed with PR2.
- Code from abandoned attempts is removed.

---

## Risks and Operations

- **The API changes shape in one release.** Pages and API ship in the same image, so they change together. A browser tab left open across the deployment may show an unclear error until it is reloaded.
- **Class search is unavailable just after the first deployment**, until the scores are built. The job continues from its watermark every 5 minutes, and the refusal says when to retry.
- **The migration runs in the consumer.** Until it finishes, the new web pod answers class search with an error; pages and lookups are unaffected.
- **The Edu workspace may block custom connectors.** An administrator may have to allow them, so check this before PR4 is finished.
- **MCP is still changing.** Neither vendor publishes a full list of supported versions or an end date for older ones. Serving both sets of rules covers either choice.
- **Tool-call records grow with use.** The retention limit bounds their age but not their number in a flood; the database volume alert is the backstop.
