# A201 email branding and sender-avatar plan

Status, 4 December 2026: Kevin approved A, Quiet card, in chat. The approved layout is implemented in `backend/app/templates/email_signin.html` and sent alongside the original plain text by `backend/app/services/email_provider.py`. The sender remains `Sorted <signin@auriqltd.co.uk>` through Resend, with Postmark also retaining both formats. The temporary design preview is retired in this fold-in. DNS, certificate purchases and account settings are separate decisions.

## Keep the two logo jobs separate

The HTML email uses the existing production asset `https://wealth.auriqltd.co.uk/icons/icon-192.png`. That image is part of the message body, is not a tracking pixel, and can be fetched by a mail client or its image proxy. It does not set the inbox sender avatar. An unauthenticated HEAD request returned `200 image/png` again during the fold-in on 4 December 2026. No recipient or sign-in code appears in the asset URL.

The avatar beside the sender in a recipient's inbox is chosen by that recipient's mailbox provider. For a sender-controlled, broadly recognised result, the route is BIMI: authenticated mail, a published BIMI DNS record, a secure public SVG Tiny PS logo and a certificate evidence file. Google requires a VMC or CMC, DMARC with `p=quarantine` or `p=reject` and `pct=100`, a BIMI-capable HTTPS server, and a PEM record for Gmail. [Google's current BIMI setup guide](https://knowledge.workspace.google.com/admin/security/set-up-bimi)

## Recommendation

Use the approved email template and its plain-text alternative. After Resend's authentication is verified, make a separate business decision about BIMI.

For the Gmail result Kevin asked for, obtain a VMC if the Sorted logo is a registered trademark in a supported jurisdiction. A VMC is Google's recommended route, has the broadest support and enables Gmail's authenticated checkmark. [Google's certificate requirements](https://knowledge.workspace.google.com/admin/security/set-up-bimi)

If the logo is not registered, a CMC is eligible for Gmail branding but does not receive Gmail's VMC checkmark. Google explicitly accepts either a VMC or CMC and reserves the checkmark for VMC senders. The current GlobalSign eligibility description requires evidence that a CMC logo has been used for at least 12 months; the issuing CA makes the final decision, so confirm its exact evidence and region requirements before applying. [Google's certificate requirements](https://knowledge.workspace.google.com/admin/security/set-up-bimi) and [GlobalSign's current comparison](https://www.globalsign.com/en/lp/lets-bimi-globalsign)

Indicative annual public list prices checked on 4 December 2026: GlobalSign shows CMCs from US$1,035 and VMCs from US$1,450 per domain for one year. These are starting prices, in US dollars, excluding any UK VAT, trademark registration, legal advice, DNS administration and currency conversion. Obtain a written UK quote before committing. [GlobalSign pricing and comparison](https://www.globalsign.com/en/lp/lets-bimi-globalsign)

## What each inbox can show

| Recipient client | Practical expectation |
| --- | --- |
| Gmail | Do not treat an image in the HTML as an inbox avatar. Gmail requires either a VMC or CMC in a PEM-referenced BIMI record, DMARC enforcement and an eligible HTTPS host. A VMC receives Gmail's authenticated checkmark; a CMC can display the logo without that checkmark. Display remains a mailbox-provider decision and is not guaranteed for every message or recipient. [Google's BIMI guide](https://knowledge.workspace.google.com/admin/security/set-up-bimi) |
| Apple Mail | Apple Mail supports BIMI on macOS Ventura 13, iOS 16 and iPadOS 16 or later. Apple says the recipient's mail provider must itself be on its verified BIMI-provider list, validate the message and evidence document, then add the relevant headers. A compliant sender alone cannot guarantee a logo. [Apple's BIMI guidance](https://developer.apple.com/support/bimi/) |
| Outlook and Exchange Online | Do not promise an inbox avatar. Microsoft states BIMI support is limited and Exchange Online does not yet support BIMI; this feature is unrelated to the HTML email design. [Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/bimi-support) |

A Google account profile photograph is not a reliable alternative. Google documents BIMI as the mechanism for an organisation or domain to add a verified logo to outgoing mail, while the BIMI result is based on the domain and authenticated message, not a sender's personal Google profile. Resend remains the delivery service for `signin@auriqltd.co.uk`, so a Google-account photo neither authenticates the Resend stream nor establishes a recipient-visible brand avatar. Do not create or re-route the sender through a Google mailbox merely for an icon. [Google's BIMI guide](https://knowledge.workspace.google.com/admin/security/set-up-bimi)

## Safe decision path for Kevin

1. Ask Resend to confirm the authenticated `auriqltd.co.uk` sending domain, the exact SPF and DKIM records it requires, and that the DKIM `d=` domain aligns with `From: signin@auriqltd.co.uk`. DMARC passes if either aligned SPF or aligned DKIM passes; configuring and monitoring both with Resend is the recommended resilient setup, not a claim that both must pass for every individual message. [Google's sender authentication guidance](https://support.google.com/mail/answer/81126)
2. Inspect the existing DMARC policy and reports, and add reporting if absent without weakening an enforced policy. Inventory any other services that send as `@auriqltd.co.uk`; moving to quarantine or reject before those senders align can divert their mail.
3. When the report is clean, choose `p=quarantine` or `p=reject` and `pct=100`. Set `sp` to the same enforcement level if subdomains need BIMI coverage. The first two values are mandatory for Gmail BIMI; the subdomain choice is a scope decision. [Google's BIMI requirements](https://knowledge.workspace.google.com/admin/security/set-up-bimi)
4. Produce a dedicated, static SVG Tiny PS mark with no script, external resources or remote fonts. Google also requires at least 96 by 96 absolute pixels. Host the issued PEM chain over public HTTPS on a BIMI-capable server in the sending domain. [Google's SVG and hosting requirements](https://knowledge.workspace.google.com/admin/security/set-up-bimi)
5. Select VMC or CMC only after the trademark position and issuer eligibility are documented. Buy the certificate, then publish the certificate URL in the BIMI TXT record. Illustrative syntax only, not a DNS change to apply unchecked: `default._bimi.auriqltd.co.uk TXT "v=BIMI1;l=;a=https://wealth.auriqltd.co.uk/bimi/sorted.pem"`. Gmail requires the PEM reference; the `l` field is empty because the mark is embedded in that PEM. Keep an expiry and renewal owner, since certificate terms are short-lived. DigiCert states a maximum validity of 397 days. [Google's TXT-record example](https://knowledge.workspace.google.com/admin/security/add-a-bimi-txt-record-to-your-domain-detailed-steps) and [DigiCert validity guidance](https://www.digicert.com/tls-ssl/verified-mark-certificates)
6. Validate DNS, HTTPS assets and delivered authentication headers before relying on appearance. Leave the HTML-logo implementation unchanged while this happens.

## Delivery checks

No real mail-client delivery test has run. Local template and provider-payload checks are separate from Gmail, Apple Mail and Outlook verification. The HTML has inline light styles, automatic dark-mode enhancement and Outlook's fixed-width fallback. A client that removes head styles retains the readable light baseline; clients that automatically invert colours still need checking in the actual app.

Both providers receive the original plain text explicitly alongside HTML, rather than relying on an automatically generated fallback. Resend uses `html` and `text`; Postmark uses `HtmlBody` and `TextBody`. [Resend send API](https://resend.com/docs/api-reference/emails/send-email), [Postmark email API](https://postmarkapp.com/developer/api/email-api).

Postmark tracking remains disabled per message. Resend controls open and click tracking per domain, disabled by default. A read-only API check on 4 December 2026 confirmed `auriqltd.co.uk` is verified in `eu-west-1`, with `open_tracking=false` and `click_tracking=false`. No settings were changed. The authored HTML contains one first-party logo image and no tracking pixel. [Resend domain tracking settings](https://resend.com/blog/introducing-custom-tracking-domain).

Fold-in verification: 48 focused sign-in and email-template tests passed. The actual backend-rendered HTML matches approved A apart from renamed fixture markers and removed B-only styles. Headless Chrome checks at 320px, 390px and 1440px passed in light and dark, including selectable code text, blocked-image readability and the head-styles-removed baseline. Secondary text contrast is at least 7.58:1. Identity clearance is 24/23.5px across its collapsed border; code clearance is 20/20px, meeting the 1px symmetry rule. The independent implementation and rendered-output review passed. These checks do not claim real mail-client compatibility.

- Gmail web and mobile: light and dark inbox and opened-message views; correct From, Reply-To, subject, large six-digit code, icon alternative text, and plain-text part. Record whether any avatar is mailbox-selected or BIMI-selected.
- Apple Mail on current macOS and iOS/iPadOS: light and dark system appearance; opened-message rendering, remote-image privacy behaviour, code readability and plain-text part. Treat a missing avatar as expected until the provider-side BIMI prerequisites are satisfied.
- Outlook web and current desktop/mobile Outlook: light and dark appearance; code readability, no clipped layout, safe link text and plain-text part. Do not make avatar display a pass condition.
- Inspect the received source for aligned SPF, DKIM and DMARC after live sending is authorised. Verify the HTML contains no remote font, tracking pixel, code in image-only form, or third-party asset.

The email body will work independently of BIMI. The BIMI effort should proceed only after Kevin accepts its certificate cost, trademark requirement where applicable, enforced-DMARC impact and the fact that mailbox clients retain final control of avatar display.
