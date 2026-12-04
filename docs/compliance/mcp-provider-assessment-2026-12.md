# MCP assistant provider assessment: Anthropic (Claude) and OpenAI (ChatGPT) (F43)

Prepared 2026-12-04 for Kevin's sign-off. All sources below were opened on 2026-12-04 (page read via fetch tool, which summarises the page; Kevin or his adviser should re-read the quoted passages before relying on them). Where a source could not be opened or did not state a fact, the field says "Not verified: Kevin to confirm". Nothing here is stated from memory. This is an assessment of providers' published terms, not legal advice; consumer versus business plan differences are open questions for Kevin and his compliance adviser.

Scope: the Sorted connector (F3, F22 to F37) is read-only, off in production, and only Claude and ChatGPT are on the allowlist (`backend/app/data/mcp_client_allowlist.json`).

## Sources (all read 2026-12-04)

- S1 Anthropic Consumer Terms: https://www.anthropic.com/legal/consumer-terms
- S2 Anthropic Privacy Policy: https://www.anthropic.com/legal/privacy
- S3 Anthropic retention article: https://privacy.claude.com/en/articles/10023548-how-long-do-you-store-my-data
- S4 Anthropic training article: https://privacy.claude.com/en/articles/10023580-is-my-data-used-for-model-training
- S5 Anthropic custom connectors guide: https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp
- S6 OpenAI Terms of Use (Europe page content as served): https://openai.com/policies/terms-of-use/
- S7 OpenAI Privacy Policy (EU version as served): https://openai.com/policies/privacy-policy/
- S8 OpenAI Data Controls FAQ: https://help.openai.com/en/articles/7730893-data-controls-faq
- S9 OpenAI developer mode and MCP connectors: https://help.openai.com/en/articles/12584461-developer-mode-apps-and-full-mcp-connectors-in-chatgpt-beta
- Not opened successfully: https://openai.com/policies/europe-terms-of-use/ (HTTP 404); https://help.openai.com/en/articles/11487775-connectors-in-chatgpt (did not mention MCP connectors).

## Anthropic: Claude Free, Pro, Max

| Field | Finding | Source |
|---|---|---|
| Contracting entity, UK consumers | Not verified: Kevin to confirm. The terms name "Anthropic Ireland, Limited" (27/29 Orwell Road, Rathgar, Dublin 6) for consumers in the EEA or Switzerland. The page did not clearly name an entity for the UK. | S1 |
| Controller for UK/EEA personal data | "Anthropic Ireland, Limited" is controller for European Region residents (privacy policy section 9). The page read describes the controller as covering residents of the EEA, UK and Switzerland, so the UK appears to be covered; the terms contracting entity for the UK remains unconfirmed above. | S2 |
| Governing law | Irish law for EEA/Switzerland consumers (section 14). UK position Not verified: Kevin to confirm. | S1 |
| Processing location | Data may be transferred to "our servers in the US, or to other countries outside the European Economic Area". No UK or EU-only processing option found. | S2 section 5 |
| Retention | Personal data kept "for as long as reasonably necessary" (section 6). Model improvement on: de-identified data up to 5 years in training pipelines. Model improvement off: Not verified: Kevin to confirm (specific period not stated). Safety-flagged: inputs and outputs up to 2 years, classification scores up to 7 years. | S2, S3 |
| Deleted chats | Removed from history immediately and deleted from back-end storage within 30 days. | S2 section 4, S3 |
| Training default and opt-out | Consumer chats may be used for training "unless you opt out through your account settings" (setting called "Model Improvement", in Privacy Settings). Default state: the training article does not state it; the terms wording implies on. Safety-flagged and reported content may be used regardless of opt-out. Incognito chats are not used. | S1 section 4, S2 section 2, S4 |
| Transfer mechanism | "adequacy decisions", "Standard contractual clauses" and derogations. Whether the UK Addendum or the Data Privacy Framework is used: Not verified: Kevin to confirm. | S2 section 5 |
| Connector (MCP) data | Custom remote MCP connectors are available on Free, Pro, Max, Ultra, Team and Enterprise plans. Anthropic says raw content from connectors (for example Google Drive or MCP servers) is excluded from training, while content the user copies into a chat may be included. The privacy policy says Claude "may send your Inputs, Outputs, and instructions to Third-Party Services". Retention specific to connector tool results: Not verified: Kevin to confirm. Anthropic places vetting responsibility on the user: "Only connect Claude to servers built and hosted by organizations and applications you trust." | S4, S2 sections 1 and 3, S5 |
| Consumer versus business | Consumer Terms point API keys and developer offerings to Commercial Terms. Team and Enterprise training and retention terms: Not verified: Kevin to confirm. | S1 |

## OpenAI: ChatGPT Free, Plus, Pro

| Field | Finding | Source |
|---|---|---|
| Contracting entity, UK consumers | The terms say: EEA/Switzerland, "OpenAI Ireland Ltd"; UK, "OpenAI OpCo, LLC, a Delaware company". | S6 "Who we are" |
| Controller for UK/EEA personal data | "OpenAI Ireland Limited" (1st Floor, The Liffey Trust Centre, 117-126 Sheriff Street Upper, Dublin 1) under the EU privacy policy section 12. This differs from the UK contracting entity above, so which entity is the UK controller is an open question: Not verified: Kevin to confirm (the UK privacy policy was not separately opened). | S7 |
| Governing law | "The law of the jurisdiction where you are a resident will govern these Terms" (consumers). | S6 |
| Processing location | Processing on servers "located outside of the EEA, Switzerland and the UK", including the United States. Regional data residency for consumer plans: Not verified: Kevin to confirm. | S7 |
| Retention | Personal data kept "only as long as we need" to provide the services or for other legitimate business purposes (section 4). Deleted content removed "within 30 days unless we need to retain it for longer". | S7 |
| Deleted chats and Temporary Chat | Temporary Chats are deleted within 30 days unless retained for safety or legal reasons; they "are not used to improve OpenAI models". | S7, S8 |
| Training default and opt-out | "On personal workspaces with ChatGPT Free, Plus, or Pro, data sharing is enabled by default." Opt-out: Settings > Data controls > turn off "Improve the model for everyone". | S8, S6 "Content" |
| Transfer mechanism | "Standard Contractual Clauses as approved by the European Commission" and "adequacy decisions". UK Addendum and Data Privacy Framework: Not verified: Kevin to confirm. | S7 section 10 |
| Connector (MCP) data | "Custom MCP server connections and full MCP support are available for ChatGPT Business and Enterprise/Edu customers on ChatGPT web"; "Pro users can connect custom MCP servers with read/fetch permissions." Free and Plus availability: Not verified: Kevin to confirm. Training and retention for connector data: the page gives no statement, so Not verified: Kevin to confirm. The privacy policy lists "data from connected services" among data collected. | S9, S7 section 1 |
| Consumer versus business | Business and Enterprise/Edu have fuller MCP support; their training defaults: Not verified: Kevin to confirm. | S9 |

## Risk summary

1. Data leaves the UK to US-based provider processing under both providers' own terms. The mechanism is SCCs or adequacy for both, with UK-specific detail unconfirmed (open question).
2. Training is on by default for consumer plans at both providers, with an opt-out. Anthropic says raw connector content is excluded from training; OpenAI states nothing on connector data in the pages read. Users who do not opt out may have what they paste or what the assistant writes about their finances used for training.
3. The UK contracting entity is unclear for Anthropic (its privacy policy names Anthropic Ireland as controller for the UK, but the terms name no UK entity) and inconsistent between the terms and privacy policy for OpenAI. Kevin and his adviser should confirm before sign-off.
4. Retention of connector tool results inside chats follows chat retention (30 days after deletion at both, longer for safety-flagged content). Flagged Anthropic content can be kept 2 to 7 years.
5. Sorted cannot recall data once shared (stated in the consent card and policy wording, see `docs/compliance/finexer-mcp-policy-wording-2026-11.md`).

## What Sorted's controls mitigate (code checked 2026-12-04)

- Allowlist (F24): only Claude and ChatGPT, matched on exact redirect URIs, re-verified on each use; removing an entry stops registered clients (`backend/app/core/mcp_client_allowlist.py:75-86`, `backend/app/routers/oauth.py:18-22`).
- Scopes (F22): tools are limited to `accounts:read`, `plans:read`, `insights:read`, each tool mapped to a scope, and a tool missing a scope entry fails at import (`backend/app/routers/mcp.py:124`, `138`, `175`), with scope filtering at tool listing (`407-408`). The user ticks which groups to grant.
- No transaction rows: v1 never returns raw transaction rows under any scope (`mcp.py:120-123`).
- Masking: `mask_output_and_count` (`mcp_mask.py:234`) strips account numbers, sort codes and IBANs and drops transaction-shaped lists before output leaves (`backend/app/services/mcp_mask.py:4-25`, `161`).
- Limits (F31/F37): per-principal burst 60 per minute, daily soft cap 500, per-client burst 600 per minute, cheap methods 240 per minute (`backend/app/core/config.py:357-364`; enforcement `mcp.py:272-313`). These bound volume, not what a provider does with data already shared.
- Not mitigated: provider retention, training, location and transfer rules, which are the provider's own. The mitigation is disclosure (F25/F35 wording) and the user's own choice and opt-out.

## Open questions for Kevin and his compliance adviser

1. Which Anthropic entity contracts with UK consumers (the privacy policy names Anthropic Ireland as controller)?
2. Which OpenAI entity is UK controller, given OpenAI OpCo, LLC in the terms and OpenAI Ireland in the privacy policy?
3. UK Addendum or Data Privacy Framework coverage for each provider.
4. Retention of MCP tool results and training treatment of OpenAI connector data.
5. Whether business plans (Team, Business, Enterprise) should be assessed separately, since their terms differ.

## Sign-off

| Name | Date | Decision (approve / approve with conditions / reject) | Conditions |
|---|---|---|---|
| Kevin Maingi | | | |
