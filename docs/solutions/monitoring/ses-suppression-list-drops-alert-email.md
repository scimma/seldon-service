---
title: Alert email accepted by SES but never delivered - the list address was on the SES suppression list
date: 2026-12-07
category: monitoring
module: monitoring
problem_type: integration_issue
component: observability
symptoms:
  - "No alert email reaches the alert list, while Alertmanager's email sent count rises and its failed count stays 0"
  - "The list's own logs show no incoming message from the alert sender at all"
  - "Mail sent to the list from a person's own mailbox arrives normally"
  - "A message sent through the same SES relay and From address straight to a Gmail address arrives and passes SPF, DKIM and DMARC"
root_cause: missing_workflow_step
resolution_type: environment_setup
severity: medium
tags: [alertmanager, alert-email, ses, suppression-list, bounce, mailing-list, monitoring]
---

# Alert email accepted by SES but never delivered - the list address was on the SES suppression list

## Problem

On SELDON DEV, Alertmanager emails alerts to `scimma-seldon-monitor@lists.illinois.edu`
through the Amazon SES SMTP relay in us-west-2. No alert email ever reached the list,
although SES accepted every message and Alertmanager recorded no failure. The list
address was on the SES account-level suppression list, so SES dropped every message to
it after accepting it.

## Symptoms

- `alertmanager_notifications_total{integration="email"}` rose with each test alert, and
  `alertmanager_notifications_failed_total{integration="email"}` stayed 0 for every reason.
- The test alerts reached the email receiver (`/api/v2/alerts` listed
  `monitoring/alert-email/ops-email` as the receiver, with no silence or inhibition).
- The list's logs showed no incoming message from `scimma-seldon-service@scimma.org`.
- Mail from a subscriber's own Gmail address to the list was delivered to members.
- A message sent by hand through the same relay, SMTP user and From address directly to
  a Gmail address arrived, with `spf=pass`, `dkim=pass` for `d=scimma.org`, and
  `dmarc=pass`.

## What Didn't Work

Each of these was checked and ruled out before the suppression list was:

- **List membership and moderation.** The recipient had not subscribed at first, and the
  sender was added as an approved sender. Neither change made any message appear in the
  list's logs.
- **Alertmanager's SMTP settings.** The running configuration (read from Alertmanager's
  `/api/v2/status`) matched Crossmatch PROD's, which delivers to its own list through the
  same SES account: the same smarthost, TLS settings, HELO name and SMTP username, and an
  identical SMTP password (compared by hash). Only From, To and the subject prefix differ.
- **The sender identity and DMARC.** The whole `scimma.org` domain is verified in SES
  with DKIM, and `_dmarc.scimma.org` is `p=quarantine`. A DKIM or alignment failure would
  have let Illinois quarantine the mail without notice, but the direct Gmail test passed
  all three checks.
- **The Illinois mail filter.** This stayed plausible until the direct test showed that
  sending was clean, and the list was shown to accept mail from another sender.

SES gave no sign of the cause, because a suppressed recipient does not fail at SMTP time:
SES returns `250` and drops the message afterwards. SES's synchronous rejections (an
unverified From identity, or a sandboxed account sending to an unverified recipient)
would have shown up as failed notifications, so their absence pointed away from the
sender and towards something SES does after accepting a message.

## Solution

Check the SES account-level suppression list in the sending region, and remove the
address if it is there. With the AWS CLI and SES admin credentials:

```bash
aws sesv2 get-suppressed-destination --region us-west-2 \
  --email-address scimma-seldon-monitor@lists.illinois.edu
# Suppressed: JSON with "Reason": "BOUNCE" and a LastUpdateTime.
# Not suppressed: NotFoundException.

aws sesv2 delete-suppressed-destination --region us-west-2 \
  --email-address scimma-seldon-monitor@lists.illinois.edu
# Prints nothing on success.
```

In the console the same list is under Amazon SES, region US West (Oregon), Configuration,
Suppression list. The next test alert after the removal was delivered to the list.
Messages SES dropped while the address was suppressed are not redelivered.

## Why This Works

Alertmanager on DEV had been emailing the list since 2026-12-06 at 17:12 UTC (from the
history of `alertmanager_notifications_total`), most likely before the list existed.
The address was found on the suppression list; the suppression entry's reason and date,
not recorded here, are what confirm the bounce. SES adds a hard-bounced address to the
account-level suppression list and, from then on, accepts mail to it and discards it
without attempting delivery. Neither Alertmanager nor the person waiting for mail sees a
bounce: SES forwards bounce notifications by email to the sending address,
`scimma-seldon-service@scimma.org`, and mail for `scimma.org` is received by SES inbound
(its MX record), where no one reads that address.

The suppression list belongs to the SES account, not to one sender. Every service that
sends through this SES account (SELDON and Crossmatch both do) can lose mail to an
address this way.

## Prevention

- **Create the alert list before turning alert email on.** In the GitOps repository,
  `alertEmail.enabled` and `alertEmail.to` (with `from` and `authUsername`) in
  `apps/monitoring/values-<env>.yaml` start the mail flow as soon as Argo CD syncs. Create the list and subscribe at least one
  person first, or enable email only after the list exists.
- **Send a test alert right after enabling it, and confirm it arrives.** A rise in
  Alertmanager's sent count proves only that SES accepted the message. For example, from
  the Alertmanager pod:

  ```bash
  amtool --alertmanager.url=http://localhost:9093 alert add SeldonEmailTest \
    notify=email severity=warning namespace=monitoring \
    --start="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    --end="$(date -u -d '+10 minutes' +%Y-%m-%dT%H:%M:%SZ)"
  ```

  Pass `--start` explicitly: without it, amtool in this Alertmanager set the alert's
  start time equal to `--end`.
- **When mail is accepted but never arrives, check the suppression list first.** It is
  one console page or one CLI call, and it rules out the cause that no Alertmanager
  metric, log or SMTP response will show.
- **Isolate the receiving side with one direct message.** A message sent through the
  same relay, SMTP user and From address to a mailbox you can read shows the SPF, DKIM
  and DMARC results in its headers and separates sending problems from receiving ones.
- A bounce or complaint notification from SES (SNS topic or forwarding to a read
  mailbox) would make this visible when it happens. That is SES account configuration
  outside this repository and the GitOps repository, and is not set up as of this
  writing.
