# MCP assistant provider assessment: Anthropic (Claude) and OpenAI (ChatGPT) (F43, updated F48)

Prepared 2026-12-04, updated 2026-12-08 (F48) for Kevin's sign-off. Every page listed below was re-read on 2026-12-08 through a fetch tool that summarises the page and returns quoted passages; quotes are as returned by that tool. Kevin or his adviser should still re-read the quoted passages on the live pages before relying on them. Where a page did not state a fact, the field says "Not stated on the page read" or "Not verified". Nothing here is stated from memory. This is an assessment of providers' published terms, not legal advice.

Scope: the Sorted connector (F3, F22 to F37) is read-only, off in production, and only Claude and ChatGPT are on the allowlist (`backend/app/data/mcp_client_allowlist.json`).

## Sources (all read 2026-12-08)

- S1 Anthropic Consumer Terms: https://www.anthropic.com/legal/consumer-terms (read 2026-12-08)
- S2 Anthropic Privacy Policy: https://www.anthropic.com/legal/privacy (read 2026-12-08)
- S3 Anthropic retention article: https://privacy.claude.com/en/articles/10023548-how-long-do-you-store-my-data (read 2026-12-08)
- S4 Anthropic consumer training article: https://privacy.claude.com/en/articles/10023580-is-my-data-used-for-model-training (read 2026-12-08)
- S5 Anthropic custom connectors guide: https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp (read 2026-12-08)
- S6 OpenAI EU Terms of Use (UK residents are covered by this page): https://openai.com/policies/eu-terms-of-use (read 2026-12-08)
- S7 OpenAI EU Privacy Policy: https://openai.com/policies/eu-privacy-policy (read 2026-12-08)
- S8 OpenAI Data Controls FAQ: https://help.openai.com/en/articles/7730893-data-controls-faq (read 2026-12-08)
- S9 OpenAI developer mode and MCP connectors: https://help.openai.com/en/articles/12584461-developer-mode-apps-and-full-mcp-connectors-in-chatgpt-beta (read 2026-12-08)
- S10 Anthropic entity and controller article: https://privacy.claude.com/en/articles/9301722 (read 2026-12-08)
- S11 Anthropic commercial DPA article: https://privacy.claude.com/en/articles/7996862-how-do-i-view-and-sign-your-data-processing-addendum-dpa (read 2026-12-08)
- S12 Anthropic commercial training article: https://privacy.claude.com/en/articles/7996868-is-my-data-used-for-model-training (read 2026-12-08)
- S13 Anthropic Data Processing Addendum: https://www.anthropic.com/legal/data-processing-addendum (read 2026-12-08)
- S14 OpenAI Rest of World Privacy Policy: https://openai.com/policies/row-privacy-policy (read 2026-12-08)
- S15 OpenAI data residency for ChatGPT Enterprise and Edu: https://help.openai.com/en/articles/9903489-data-residency-and-compliance-in-chatgpt-enterprise-and-edu (read 2026-12-08)
- S16 Data Privacy Framework list: https://www.dataprivacyframework.gov/list (fetched 2026-12-08, page content not readable; not verified, page could not be read)
- Superseded from the 2026-12-04 draft: the OpenAI Terms and Privacy pages previously cited at /policies/terms-of-use/ and /policies/privacy-policy/; the Europe page is at /policies/eu-terms-of-use (the old "europe-terms-of-use" URL returned 404). help.openai.com article 11487775 (connectors in ChatGPT) was not used.
- Correction note (2026-12-08): the 2026-12-04 draft said consumer training was "implied on" by the terms and that the training article did not state a default. The training article (S4) says the opposite of the terms and privacy policy, see the Anthropic training row below. The draft also said the UK Addendum was not verified for both providers, and that ChatGPT Pro could connect custom MCP servers; both are corrected below.

## Anthropic: Claude Free, Pro, Max

| Field | Finding | Source |
|---|---|---|
| Contracting entity, UK consumers | S10 says: "the agreement is between the user and our Irish subsidiary, Anthropic Ireland, Limited, rather than Anthropic, PBC." The Consumer Terms (S1) name "Anthropic Ireland, Limited" for consumers in the EEA and Switzerland as read; S10 refers to a separate "UK Consumer Terms of Service", which was not opened, so the UK terms are not verified (Kevin to check the live UK terms). | S10, S1 |
| Controller for UK/EEA personal data | S10: "the data controller for our users in the European Economic Area (EEA), UK, and Switzerland is Anthropic Ireland, Limited." S2 names "Anthropic Ireland, Limited" at 6th Floor, South Bank House, Barrow Street, Dublin 4, D04 TR29 (Ireland). | S10, S2 |
| Governing law | S1: "These Terms are governed by Irish law", with disputes "brought in a competent court in Ireland"; EEA and Switzerland consumers may also use local courts. The governing law for UK consumers is not stated on the pages read (S1 as read covers Irish law; the separate UK Consumer Terms of Service referred to in S10 were not opened). Kevin to confirm with his adviser. | S1 |
| Processing location | Data may be transferred to "our servers in the US, or to other countries outside the European Economic Area". No UK or EU-only processing option found. Read on 2026-12-04 and not re-read on 2026-12-08: not re-verified. | S2 section 5 |
| Retention | S3: "Anthropic retains your personal data for as long as reasonably necessary for the purposes and criteria outlined in our Privacy Policy" (model improvement off, no fixed period given beyond deleted-chat removal below). Model improvement on: de-identified data "for up to 5 years in our model training pipelines". Safety-flagged: "inputs and outputs for up to 2 years and trust and safety classification scores for up to 7 years". Feedback: "for 5 years". | S3, S2 |
| Deleted chats | "Removed from your chat history immediately" and "Deleted from our back-end storage systems within 30 days". | S3 |
| Training default and opt-out | The sources conflict, flagged for Kevin. S4 (consumer training article): consumer chat data is not used for training unless the user chooses it, "You choose to allow us to use your chats and coding sessions to improve Claude" (setting "Model Improvement" in Privacy Settings), which reads as opt-in. S2 (privacy policy): "We may use your Inputs and Outputs to train and improve Anthropic AI models, unless you opt out through your account settings." S1 (terms): "...including training our models, unless you opt out of training through your account settings", which reads as opt-out. Safety-flagged or reported content is used for training even if the user opts out (S1, S2). Incognito chats are not used even with Model Improvement on (S4). Whether the default is on or off cannot be settled from these pages: Kevin to confirm in the live Privacy Settings of a new account. | S4, S2, S1 |
| Transfer mechanism | S2: "adequacy decisions" (EU and UK lists) and "Standard contractual clauses"; "These (and their approved equivalent for the UK and Switzerland) are called standard contractual clauses." Data Privacy Framework and UK Extension: Kevin to check dataprivacyframework.gov/list (the list page could not be read, S16). | S2 |
| Connector (MCP) data | S5: "Custom connectors using remote MCP are available on Claude, Cowork, and Claude Desktop for users on Free, Pro, Max, Ultra, Team, and Enterprise plans." S4: training "does not include raw content from connectors (e.g. Google Drive), including remote and local MCP servers", though content manually copied into a conversation may be included. S2 says Claude "may send your Inputs, Outputs, and instructions to Third-Party Services" (as read on 2026-12-04). Retention specific to connector tool results: not stated on the pages read. Responsibility: "Only connect Claude to servers built and hosted by organizations and applications you trust." (S5) | S5, S4, S2 |
| Consumer versus business | S12: "By default, we will not use your inputs or outputs from our commercial products...to train our models" (Team, Enterprise, API). S11: "Anthropic's DPA with Standard Contractual Clauses (SCCs) is automatically incorporated into our Commercial Terms of Service." S13 (the DPA): contains a UK Addendum that "will apply to any processing of Customer Personal Data that is subject to the UK GDPR", citing the "International Data Transfer Addendum to the SCCs, issued by the Information Commissioner". S11 itself does not mention the UK Addendum. | S12, S11, S13 |

## OpenAI: ChatGPT Free, Plus, Pro

| Field | Finding | Source |
|---|---|---|
| Contracting entity, UK consumers | S6 says: UK, "OpenAI OpCo, LLC, a Delaware company with its registered office at 1455 3rd Street, San Francisco, CA 94158, United States"; EEA/Switzerland, "OpenAI Ireland Ltd, a company incorporated in the Republic of Ireland". | S6 |
| Controller for UK/EEA personal data | Two OpenAI policies name different controllers. S7 (EU privacy policy; the 2026-12-04 read placed this in section 12, not re-confirmed on 2026-12-08): "OpenAI Ireland Limited" at 1st Floor, The Liffey Trust Centre, 117-126 Sheriff Street Upper, Dublin 1, D01 YC43, Ireland, for EEA/Switzerland residents. S14 (Rest of World privacy policy): "OpenAI Ireland Limited" for EEA/Switzerland and, for "All Other Regions", "OpenAI OpCo, LLC" at 1455 Third Street, San Francisco, California 94158. The S6 terms put UK residents with OpenAI OpCo, LLC. FLAG FOR KEVIN: which policy applies to UK users is not settled by the pages read, and the entity named differs between them. Kevin to confirm with OpenAI or his adviser. | S7, S14, S6 |
| Governing law | S6: "The law of the jurisdiction where you are a resident will govern these Terms." | S6 |
| Processing location | S14: OpenAI processes personal data "in our facilities and servers in the United States, or in countries or territories where our affiliates and partners or our vendors and service providers are located". Data residency: S15 says it is available for ChatGPT Enterprise and Edu only (regions listed include "Europe (EEA + Switzerland)" and "United Kingdom"); Free, Plus and Pro are not mentioned there, so there is no consumer data residency stated. | S14, S15 |
| Retention | Data kept "for only as long as we need in order to provide our Services" or for legitimate purposes such as security and legal compliance; deleted content removed "within 30 days" (S7) and "within 30 days unless we need to retain it for longer" (S14). | S7, S14 |
| Deleted chats and Temporary Chat | Temporary Chats are deleted within 30 days unless retained for safety or legal reasons; they "are not used to improve OpenAI models". Read on 2026-12-04 and not re-read on 2026-12-08: not re-verified. | S7, S8 |
| Training default and opt-out | S8: "On personal workspaces with ChatGPT Free, Plus, or Pro, data sharing is enabled by default." Opt-out: Settings > Data controls > turn off "Improve the model for everyone". S6: "If you do not want us to use your Content to train our models, you have the option to opt out by updating your account settings." Business, Enterprise, Edu: "By default, OpenAI does not use content from ChatGPT Business, Enterprise, Edu, or ChatGPT for Healthcare workspaces to train its models." (S8) | S8, S6 |
| Transfer mechanism | S7: "Standard Contractual Clauses as approved by the European Commission" and "UK International Data Transfer Addendum", plus EU adequacy decisions and UK Secretary of State regulations. Data Privacy Framework and UK Extension: Kevin to check dataprivacyframework.gov/list (S16 not readable). | S7 |
| Connector (MCP) data | S9: "Custom MCP server connections and full MCP support are available for ChatGPT Business and Enterprise/Edu customers on ChatGPT web." The page does not mention Pro, Plus or Free for custom MCP servers (the 2026-12-04 draft said Pro users could, which this page read does not support). The page gives no statement on retention or training for connector data. | S9 |
| Consumer versus business | S8: Business, Enterprise, Edu and ChatGPT for Healthcare workspaces are not used for training by default; consumer plans are on by default with opt-out. Custom MCP is Business and Enterprise/Edu per S9. | S8, S9 |

## Risk summary

1. Data leaves the UK to US-based provider processing under both providers' own terms. The mechanism is SCCs or adequacy for both, OpenAI states the UK International Data Transfer Addendum and Anthropic states the UK equivalent of SCCs; Data Privacy Framework and UK Extension coverage is for Kevin to check.
2. OpenAI consumer plans are on by default with an opt-out. Anthropic consumer default is unresolved: the training article reads as opt-in while the privacy policy and terms read as opt-out (see the table). Anthropic says raw connector content is excluded from training; OpenAI states nothing on connector data in the pages read. Users who do not opt out may have what they paste or what the assistant writes about their finances used for training.
3. Anthropic: Anthropic Ireland, Limited is stated as contracting entity and controller for UK users (S10), but UK governing law is not stated. OpenAI: the UK entity differs between the terms (OpenAI OpCo, LLC) and the EU privacy policy (OpenAI Ireland Limited); the Rest of World policy names OpenAI OpCo, LLC. Kevin and his adviser should confirm before sign-off.
4. Retention of connector tool results inside chats follows chat retention (deleted content removed within 30 days at both, longer where retention is needed). Flagged Anthropic content can be kept 2 to 7 years.
5. Sorted cannot recall data once shared (stated in the consent card and policy wording, see `docs/compliance/finexer-mcp-policy-wording-2026-11.md`).

## What Sorted's controls mitigate (code checked 2026-12-04)

- Allowlist (F24): only Claude and ChatGPT, matched on exact redirect URIs, re-verified on each use; removing an entry stops registered clients (`backend/app/core/mcp_client_allowlist.py:75-86`, `backend/app/routers/oauth.py:18-22`).
- Scopes (F22): tools are limited to `accounts:read`, `plans:read`, `insights:read`, each tool mapped to a scope, and a tool missing a scope entry fails at import (`backend/app/routers/mcp.py:124`, `138`, `175`), with scope filtering at tool listing (`407-408`). The user ticks which groups to grant.
- No transaction rows: v1 never returns raw transaction rows under any scope (`mcp.py:120-123`).
- Masking: `mask_output_and_count` (`mcp_mask.py:234`) strips account numbers, sort codes and IBANs and drops transaction-shaped lists before output leaves (`backend/app/services/mcp_mask.py:4-25`, `161`).
- Limits (F31/F37): per-principal burst 60 per minute, daily soft cap 500, per-client burst 600 per minute, cheap methods 240 per minute (`backend/app/core/config.py:357-364`; enforcement `mcp.py:272-313`). These bound volume, not what a provider does with data already shared.
- Not mitigated: provider retention, training, location and transfer rules, which are the provider's own. The mitigation is disclosure (F25/F35 wording) and the user's own choice and opt-out.

## Open questions for Kevin and his compliance adviser

1. Anthropic: UK governing law for consumers, and whether consumer training is on or off by default (sources conflict).
2. OpenAI: which privacy policy applies to UK residents (EU policy naming OpenAI Ireland Limited, or Rest of World policy naming OpenAI OpCo, LLC), given the terms name OpenAI OpCo, LLC for the UK.
3. Data Privacy Framework and UK Extension coverage for each provider: Kevin to check dataprivacyframework.gov/list.
4. Retention of MCP tool results at both providers and training treatment of OpenAI connector data (not stated on the pages read).
5. Whether business plans (Team, Business, Enterprise) should be assessed separately, since their terms differ.

## Sign-off

Reviewed and signed off by Kevin Maingi, Director, AURIQ LTD, date: ____

| Name | Date | Decision (approve / approve with conditions / reject) | Conditions |
|---|---|---|---|
| Kevin Maingi | | | |
