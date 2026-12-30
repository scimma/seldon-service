# Concepts

> Shared domain vocabulary for this project — entities, named processes, and status concepts with project-specific meaning. Seeded with core domain vocabulary, then accretes as ce-compound captures and refreshes learnings; direct edits are fine. Glossary only, not a spec or catch-all.

## Alert intake

### Night
The 12:00-to-12:00 UTC period, following Rubin's dayObs, named by the date at its start; intake counts and reports are grouped by night.

### Qualifying broker
A broker whose scores (a reliability score and an SN-like score, each with its own cut) can make an object worth forecasting.

### Full-stream source
A broker read for every detection it publishes, so that detections are on hand before or without a qualifying broker naming them; it carries light curves but its deliveries never qualify an object.

Each delivery records which of the two roles its broker played. A broker plays one role.

### Qualified object
A Rubin object that one qualifying broker's scores on one of its detections passed. The cuts in effect at that moment are kept with the object, so later setting changes do not rewrite why it qualified.

### Detection
One Rubin measurement of an object (a Rubin `diaSource`) that the service has received from at least one broker.

Lifecycle: **pending** (received, its object not yet qualified on a detection observed at or before it), then **owed** (products are due), recorded with the wall-clock time it became owed and a snapshot of the qualification behind it (every broker's cuts and the qualifying event in effect). A pending detection is held for a fixed period from its first delivery. When the hold ends, the detection is **missed** if its object qualified on a later detection, and discarded if its object never qualified. What a model made of an owed detection is not part of this lifecycle: each model deployment's enabled heads record an outcome per detection (a product, a refusal, or a service-side failure), at most one per deployment and head, however many brokers deliver it.

### Forecasting window
The part of an object's life in which the service means to forecast it: from its first few **Detections** until about 100 days after its peak. The service does not observe the peak, so it judges the window's end by a stand-in.

### Delivery
One broker's sending of one detection, with the light curve that alert carried and its publication and receipt times. A forecast is made from the earliest-received delivery's light curve. A broker that redelivers the same detection adds no second delivery. A delivery keeps the light curve it carried only while its **Detection** can still be forecast; once its object leaves the **Forecasting window** the detection's light curve is released, and the packets kept with its products are the record of what it was forecast from. A released detection keeps its state and is never forecast again.

### Intake skip
An alert that intake could not turn into a forecast request, such as one that could not be decoded or held a value the database refused. It is recorded with its broker and reason rather than dropped silently.

### Stream gap
A period when a broker's stream could not be read. It is **confirmed** when the transport shows messages were lost, and **suspected** when consumer downtime may have lost them, or when one broker stayed silent while another kept delivering.

Silence counts toward a suspected gap only while another broker is delivering: when every broker is quiet at once, the observatory is not sending, and that is not a gap. A broker counts as delivering when the consumer has recently stored its alerts, not when it recently published them, so a broker with a large **Intake lag** still counts as delivering while its backlog is stored after the observatory has stopped. A gap is suspected once a broker's counted silence passes the silence period, a configured length of time; the same length also marks a delivery as a replay when it arrives that long after it was published.

### Intake lag
The time from a broker publishing an alert to the consumer committing the stored work for it, kept as counts per broker, night and lag bucket. The counts survive the deletion of the deliveries they describe.

### Product latency
The time from a broker publishing the triggering **Delivery** of a **Detection** to a model deployment storing a product for it; unlike **Intake lag**, it covers the forecast as well as intake. It is computed from stored rows rather than kept as counts: the latency report computes it on demand for any period, and the Nights summary shows each night's figures as a periodic job last computed and stored them, so a night the job has not yet reached has none.

The triggering delivery is the **Qualifying broker**'s delivery when the detection was its object's qualifying event at the moment it became owed, and otherwise the earliest-received delivery. Some products are counted apart rather than measured: replays (the delivery arrived more than the silence period after it was published), deliveries without a publication time, detections with no delivery left, and re-forecasts (the same deployment had already stored an outcome for the detection before this product was owed). A product is assigned to the **Night** in which it was stored.

## Model integration

### Model package
A pinned release of a model, shipped by the team that owns it, that implements the model integration contract. Each package release has an immutable version, and every output and refusal names that version and the contract version it was produced under.

### Data packet
The standardized per-object input the service sends a model package: photometry with each point's survey and band identity, time, flux, flux error and zero point, plus scalar metadata.

The service keeps the packet each product was computed from alongside that product, so a product can be traced to its exact input. Because it holds the whole light curve so far, the stored packets of a long-lived object add up to far more than its products; pages that show products do not read them.

### Decoder head
One product a model package can produce from an object, such as a flux forecast at requested times and bands, class probabilities, or redshift. A package **declares** its heads; a declared head runs on live alerts only once an operator has **enabled** it for that model version.

### Class score
The probability a **Model deployment** gives an object for one named class. It is a model output, not a measured likelihood, unless the model has a published calibration, so scores order objects only within one deployment and are never merged across deployments.

### Caveat
A validity note the model package attaches to a product it returned, such as a forecast outside the release's validated range. The package decides caveats and refusals; the service stores and passes them on unchanged. The service adds one of its own to a stored product, `negative_flux_only`: every flux in the light curve is negative, so the object was always fainter than in Rubin's reference image and the model's answer may mean nothing.

### Validated range
The span of input a **decoder head** was trained and checked on: its minimum and maximum number of points and its longest evaluation span. A package may declare it per head; a product computed from input outside it must carry the matching **caveat** or be refused.

### Survey registry
The contract's closed list of survey names and each survey's band spellings. Packages and the service name a filter only by a registered survey and band; a new entry comes only with a new contract minor version.

### Model deployment
One model package release that the service runs, identified by package name, version, contract version and artifact digest. Several deployments can run at once on the same live alerts; each owes every owed detection at most one outcome per enabled head: a product, a refusal, or a service-side failure.

### Shared set
The later measurements for which the comparison chooses, for each of two compared **Model deployment** flux heads, a forecast made from the same detection. Models are scored against each other only on it, so a difference in their figures reflects the models rather than which detections each covered; "closer" on a shared measurement means the smaller absolute flux error, not the smaller residual.

## Operations

### Hold-writers window
A release step in which every writer of the service's database (the alert consumer and the forecasters) is held stopped and its scheduled jobs are suspended, so that the release's migrations start from a dump taken during the hold and run with nothing else writing.

Releasing the hold starts the writers and resumes the scheduled jobs in the same step, including the nightly dump, and a scheduled run missed during the hold can still start when the hold is released. What has to be timed against the nightly dump is the release of the hold, not the hold itself.
