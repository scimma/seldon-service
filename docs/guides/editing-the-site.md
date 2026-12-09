# Editing the site

The web pages share a header and a footer, and two pages are mostly text:
Home and Team. This guide says where each piece lives and what a change
needs before it reaches a deployment.

| What | Where | Needs a new image |
|---|---|---|
| Header and footer | `app/seldon/web/templates/web/base.html` | yes |
| Home page text | `app/seldon/web/templates/web/home.html` | yes |
| Team roster | `app/seldon/web/team.json` | yes |
| Team portraits | `app/seldon/web/static/web/team/` | yes |
| Styles | `app/seldon/web/static/web/site.css` | yes |
| Preview marker | `SELDON_SITE_PREVIEW` on the web container | no |

Every file above is baked into the `service` image, so a change reaches DEV
through the usual release (see [releasing.md](releasing.md)).

## The Team roster

`team.json` lists affiliations in the order the page shows them, and each
affiliation's members in order:

```json
{
  "affiliations": [
    {
      "name": "Northwestern University",
      "members": [
        {"name": "A. Person", "bio": "One or two sentences.", "portrait": "a-person.jpg"},
        {"name": "B. Person", "bio": "A member without a portrait."}
      ]
    }
  ]
}
```

- `portrait` is optional. It names a file in
  `app/seldon/web/static/web/team/`; without it the page shows a grey
  placeholder. A portrait displays at 3:4 (portrait orientation) and is
  cropped to fit.
- A test checks that every portrait the roster names exists, so a typo fails
  the test suite rather than the page.
- With no affiliations, the page says the team list is being prepared.

Ask each person before listing them or showing their photo.

## The footer

The footer's support link writes to `support@scimma.org`; a deployment can
change the address with `SELDON_SUPPORT_EMAIL`. The funding
acknowledgements are fixed text in `base.html`: the NSF sentence SCiMMA's
services share, then SkAI's NSF and Simons Foundation line. The running
version links to `CHANGELOG.md` at its release tag, or shows as plain text
for a build that is not a release.

## The preview marker

`SELDON_SITE_PREVIEW=true` on the web container shows a "Preview" marker in
the header and a sentence on Home saying that the data and the API may
still change. Unset or `false` shows neither; any other value stops the
service at startup. The variable is optional and is not part of
`deploy-contract.yaml`.

In the gitops repository the chart reads it from `web.sitePreview`, off in
`values.yaml`. DEV turns it on in `values-dev.yaml`, in the same merge
request that moves DEV to a release that reads it. Changing it needs no new
image: Argo CD restarts the web pod with the new value.
