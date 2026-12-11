<!-- The sections marked mcp-connector:start/end below are shown in the app only when the MCP connector flag (MCP_CONNECTOR_ENABLED / NEXT_PUBLIC_MCP_CONNECTOR) is on; this file keeps the full text regardless, as the canonical published copy. -->
# Privacy Policy

**Last updated:** 2026-12-11
**Version:** 1.4

This Privacy Policy explains how we collect, use, share and protect your personal data when you use our personal finance app, Sorted. It is written for UK residents aged 18 or over. Please read it alongside any in-app consent screens you are shown when you connect a bank account.

---

## 1. Who we are

Sorted is provided by AURIQ LTD, a company registered in England and Wales under company number 16813875, trading as "Sorted".

- **Registered address:** 124 City Road, London, EC1V 2NX, United Kingdom (company number 16813875)
- **Contact:** info@auriqltd.co.uk
- **ICO registration:** ZC214737

AURIQ LTD is the data controller for the personal data described in this policy: we decide what data is collected and why.

We provide an account information service (AIS): a personal finance dashboard that shows you your own bank data (spending categorisation, budgets, upcoming bills, debt payoff tracking and savings insights) in one place. **We never initiate payments and we never move your money.** We only read data from accounts you choose to connect.

## 2. What data we collect

We collect the following categories of data:

1. **Account details**: your name and email address, obtained when you sign in with Google or with Apple. If you choose Apple's Hide My Email, we receive the private relay address Apple generates for you instead of your real email address, and we use that relay address as your account identity. You can link or unlink your Apple sign-in from Settings; linking lets you sign in with either Google or Apple to the same account.
2. **Open banking data**: account names, account types, balances, and transactions (date, amount, description, merchant) from the bank accounts you choose to connect.
3. **Postcode**: if you provide it during onboarding, so we can show you location-relevant information. This is optional.
4. **Documents you choose to upload**: such as bank or investment statements, and receipt photos.
5. **In-app chat content**: the messages you send to, and receive from, our AI assistant.
6. **Device push notification tokens**: so we can deliver notifications to your phone.
7. **Basic technical and security logs**: for example, records needed to detect and prevent fraud or abuse of the service.

We do not collect special category data (such as health or biometric data) as part of the service.

## 3. How we use your data and our lawful bases

We use your data to provide, secure and improve the service. Under UK GDPR, we rely on the following lawful bases:

- **Explicit consent**: for accessing your open banking data (account and transaction information) via our banking data providers. You give this consent when you connect a bank account, and you can withdraw it at any time (see Section 4 and Section 10).
- **Performance of a contract**: for the core functionality of the app: showing your accounts, categorising spending, building budgets, tracking bills, debt and savings, and providing the AI assistant, once you have connected a bank account or created an account with us.
<!-- mcp-connector:start -->
- **Sharing with an AI assistant you connect**: when you connect an assistant (see Section 6), we share the groups of information you tick with that assistant's provider on the basis of your consent under Article 6(1)(a) of the UK GDPR. The authorisation screen lists each group separately, with every group shown as selected to begin with. You can untick any of them, and you give your consent by choosing "Allow selected data", which shares only the groups still selected. The groups you grant, the time and the assistant are recorded against the connection. You can withdraw your consent at any time by disconnecting the assistant in Settings, which ends its access straight away. Operating the connector (issuing and checking the access tokens that let the assistant read what you allowed) is necessary to perform our contract with you, under Article 6(1)(b). We keep the connector activity log (which tool was used, when, and by which assistant) for 90 days, on the basis of our legitimate interests under Article 6(1)(f) in keeping the connector secure and being able to investigate misuse, and it is then deleted automatically. We do not share this data with an assistant for any other reason.
<!-- F49 ADVISER CONFIRMATION: the connector lawful bases (consent under Article 6(1)(a) for the groups left selected, Article 6(1)(b) for operating the connector, Article 6(1)(f) for the 90-day activity log) are for the compliance adviser to confirm before the connector is enabled in production. The authorisation screen starts with every group selected, which the adviser should consider against the affirmative-act requirement. The ChatGPT transfer rests on Article 49(1)(a) alone (the director found on 2026-12-11 that neither OpenAI nor Anthropic is on the Data Privacy Framework list, assessment R3), so the adviser should confirm the screen copy is enough for Article 49(1)(a) (it does not say the transfer is to the US without an adequacy decision or other safeguard) and that the derogation suits a repeated connector. -->
<!-- mcp-connector:end -->
- **Legitimate interests**: for security, fraud prevention and improving the service (for example, understanding which features are used so we can make the app more reliable and useful). We only rely on this basis where our interests are not overridden by your rights and interests.

We do not use your data for marketing purposes, and we do not use your open banking data for advertising.

## 4. Open banking and your consent

To show you your accounts, balances and transactions, we connect to your bank using regulated open banking infrastructure. This works as follows:

- **Our regulated status.** The regulated account information service is provided by Finexer LTD, which is authorised by the FCA (firm reference number 925695). AURIQ LTD acts as Finexer LTD's registered agent (FCA register reference 1062474) and is not the provider of that regulated service. All bank connections are made through Finexer.
- **Your consent.** When you connect a bank account, you give explicit consent to access your account and transaction data, in line with the second Payment Services Directive (PSD2). We only access data covered by that consent.
- **Consent renewal.** Your consent to share account information is time-limited under UK open banking rules. You authenticate with your bank when you first connect an account; you do not need to log in to your bank again to keep it connected. Instead, you will be asked to reconfirm your consent to Finexer periodically. We show when your current consent ends and prompt you before then. If you do not reconfirm, we stop retrieving new data from that account until you reconnect.
- **Historical data.** On first connection, we retrieve approximately 90 days of transaction history, as permitted by your consent. After that, we retrieve only new transactions incrementally.
- **Withdrawing consent.** You can withdraw consent and disconnect a bank account at any time from within the app. See Section 10 for what happens next.

## 5. AI processing

We use AI to categorise your transactions and generate insights (for example, spend summaries, budget suggestions and answers in the in-app chat assistant). We are specific about what we send and why:

- **What we send.** For categorisation, we send the merchant name, a truncated transaction description, the transaction amount and direction (in/out), and your name. Your name is included only so that transfers between your own accounts are not mistaken for income.
- **What we never send.** We do not send account numbers, sort codes, IBANs or card numbers to any AI provider.
- **No training on your data.** Our AI requests are routed through an AI gateway (OpenRouter) to underlying model providers (which may include Amazon Bedrock, Google, Anthropic or Microsoft Azure). Requests are sent with a data-collection "deny" preference, and neither our gateway nor the underlying providers train their models on your inputs or outputs.
- **Chat.** If you use the in-app AI assistant, the content of your conversation is processed to generate a response. We keep the text of your last 10 conversations, and a note of which transactions each answer showed you, so you can resume them, for 7 days after the last message. You can delete any of them in the app.

<!-- mcp-connector:start -->
## 6. AI assistants you connect

You can also connect your own AI assistant to read your Sorted data through a connector. This is separate from the in-app Penny assistant described in Section 5, and only happens on your instruction.

- **Which assistants can connect.** Only assistants that Sorted has reviewed can connect. At present these are Claude (from Anthropic) and ChatGPT (from OpenAI). Any other assistant is refused, even if you try to connect it. We add an assistant only after reviewing its published privacy and data terms, and we may add or remove assistants over time. Sorted checks which assistants can connect, but does not control how an assistant's provider keeps or uses your data, and Finexer has not assessed any assistant provider.
- **Where the data comes from.** The data is what Sorted already holds from the bank accounts you have connected through Finexer LTD, our regulated account information provider (see Section 7). The assistant never connects to your bank and never receives your bank sign-in details.
- **You choose what it can read.** When you connect an assistant, Sorted shows you its verified name and the web host it will return to, and lists what it asks to read in up to three groups: balances and account names; bills, plans, goals and your tax position figures; and spending verdicts and insights. You can tick only some of them, and the assistant is given only the groups you tick. If you deny the request, nothing is shared.
- **What it cannot read.** It cannot read your individual transactions, account numbers, sort codes, IBANs, card numbers or bank consent identifiers. These are removed before anything leaves Sorted.
- **What it cannot do.** The connector is read-only. It cannot move money, change your settings or make any changes in Sorted.
- **Who receives the data.** Your chosen assistant provider, for example Anthropic or OpenAI, receives it, at your instruction, under your own agreement with them. They are not our sub-processor, and we do not control what they do with it once they have it. Their retention, training and international processing rules may differ from ours, may involve processing outside the UK, and are outside our control. Please check their own privacy terms before you connect.
- **Training and retention at the assistant provider.** Assistant providers may, on some plans, use conversations to improve their models unless you opt out in the assistant's own settings, and may keep conversations for a period set by them, including conversations that contain your Sorted data or what the assistant says about it. This is set by the provider and the plan you hold, not by Sorted, and it can differ between consumer and business plans. Please check the assistant's data and privacy settings, and your opt-outs, before you connect.
- **Data already shared cannot be recalled.** Disconnecting stops any further access, but it cannot remove information the assistant has already received or that its provider has kept.
- **Assistants can make mistakes.** What an assistant tells you, including anything based on your Sorted data, may be wrong, and it is not advice from Sorted (see Section 6 of our Terms).
- **Activity log.** We keep a record of every connector request, including which tool was used, when, and by which assistant, and you can view it from Settings under Connected assistants. We keep this log for 90 days, after which each request record is deleted automatically; it does not affect your monthly usage count, which we keep separately for billing purposes.
- **How to stop.** You can disconnect an assistant at any time in Settings under Connected assistants, which ends its access straight away. We can also revoke a connection if we believe it is being misused, and an assistant's access stops working if we remove it from our reviewed list.

Our lawful basis for sharing data with your assistant is your consent, covering the groups you leave selected, as set out in the connector item in Section 3: you choose to connect an assistant and which groups of information it may read, and you can withdraw that at any time by disconnecting it.
<!-- mcp-connector:end -->

## 7. Who we share data with

We share data with the following sub-processors, who process it on our behalf under contract, only to the extent needed to provide the service:

| Sub-processor | Purpose |
|---|---|
| Finexer LTD | Open banking connectivity (regulated account information services) |
| MongoDB Atlas | Database hosting (EU, Frankfurt) |
| Railway | Application hosting (EU West) |
| Vercel | Web hosting |
| Cloudflare R2 | Storage of encrypted backups |
| GitHub | Runs our automated nightly backup job |
| OpenRouter | AI gateway, routing to Amazon Bedrock, Google, Anthropic or Microsoft Azure, for transaction categorisation and insights |
| Tavily | Web search, used for merchant and product identification |
| Logo.dev | Provides brand logos; receives brand domain names only, never customer data |
| postcodes.io | Converts a postcode to an approximate location |
| Resend, Inc. (USA) | Email delivery for sign-in: receives your email address and the content of the sign-in email (including the one-time code), and is sent nothing else. Emails are processed in the EU (Ireland), but Resend and its sub-processors may transfer data to the United States. These transfers are covered by Standard Contractual Clauses (with the UK Addendum) |
| Google | Sign-in, and push notification delivery on Android |
| Apple | Sign in with Apple, and push notification delivery on iOS |
| Expo | Push notification delivery relay |
| Sentry | Error monitoring (only if enabled) |

<!-- mcp-connector:start -->
If you connect an AI assistant (see Section 6), your chosen assistant provider becomes a recipient of the data you allow it to read, at your own instruction and under your own agreement with them. This is different from the sub-processors listed above: it is not something we control, and that provider is not our sub-processor.
<!-- mcp-connector:end -->

We do not sell your data to anyone, and we do not share your data for advertising or marketing purposes. We do not use advertising or tracking SDKs in our apps.

We may also disclose data where required by law, for example in response to a valid request from a regulator or law enforcement body.

## 8. International transfers

Our database and application hosting are located in the EU, which is covered by the UK's data adequacy regulations, so no additional safeguard is required for those transfers.

Some AI providers we use (see Section 5 and Section 7) may process data outside the UK, including in the United States. Where this happens, the transfer is protected under the UK International Data Transfer Agreement (IDTA) or the EU Standard Contractual Clauses with the UK Addendum, as appropriate.

<!-- mcp-connector:start -->
If you connect an AI assistant (see Section 6), the data you allow it to read is sent to that assistant's provider at your instruction, over a secure connection. The providers are independent and are not our sub-processors. They may process it outside the UK, including in the United States. The position for each assistant is as follows.

- **Claude.** For UK users, Claude is provided by Anthropic Ireland, Limited, which is in the EEA and is covered by the UK's data adequacy regulations. Any onward transfer by Anthropic to the United States is made by Anthropic under its Standard Contractual Clauses.
- **ChatGPT.** For UK users, ChatGPT is provided by OpenAI OpCo, LLC, which is in the United States. There is no UK adequacy decision for it and no appropriate safeguard in place between Sorted and OpenAI, so our disclosure of your data to it is a restricted transfer that we make under Article 49(1)(a) of the UK GDPR, on your explicit consent. You give that consent by choosing "Allow selected data" on the authorisation screen, which tells you that the assistant's own retention, training and international processing rules apply and that data shared with it cannot be recalled. The data goes to the United States under OpenAI's own rules.

You can refuse by denying the request on the authorisation screen, or withdraw by disconnecting, but data already sent cannot be recalled. Please read each provider's own privacy terms before you connect.
<!-- mcp-connector:end -->

Our email provider Resend, Inc. (USA) processes sign-in emails in the EU (Ireland), which is covered by the UK's data adequacy regulations. Resend and its sub-processors may transfer data to the United States. These transfers are covered by Standard Contractual Clauses (with the UK Addendum).

## 9. How long we keep data

We keep data only as long as necessary for the purposes described in this policy:

| Data | Retention period |
|---|---|
| Account and transaction data | Deleted within 30 days of account closure, consent withdrawal, or bank disconnection |
| Dormant accounts (no activity) | Deleted after 12 months of inactivity |
| Consent records | Kept for 12 months after the connection ends, for audit purposes |
| Chat sessions | 7 days |
| Penny conversations (last 10: the text, plus references to the transactions each answer showed you) | 7 days after the last message, or when you delete them or your account |
| Webhook logs | 30 days |
| Insight caches | 30 days |
<!-- mcp-connector:start -->
| Connector audit log (Section 6) | 90 days |
<!-- mcp-connector:end -->
| Encrypted backups | Rolling 30-day window |

## 10. How to delete your data

You're in control of your data at all times, directly in the app:

- **Disconnect a bank account**: deletes the accounts and transactions from that connection, and revokes the underlying consent with the banking data provider.
- **Delete your account**: erases your records across all our systems, subject to the retention periods in Section 9 (for example, backups roll off on a 30-day cycle, and consent records are kept 12 months for audit purposes as required by regulation).

You don't need to contact us to exercise either option, though you're welcome to email us if you'd like help.

## 11. Your rights

Under UK GDPR, you have the right to:

- **Access** the personal data we hold about you.
- **Rectification** of inaccurate or incomplete data.
- **Erasure** of your data ("the right to be forgotten").
- **Restriction** of how we process your data in certain circumstances.
- **Portability**: to receive your data in a structured, commonly used format.
- **Object** to processing based on legitimate interests.
- **Withdraw consent** to open banking data access at any time, without affecting the lawfulness of processing before withdrawal.
- **Complain to the ICO**: see Section 16.

To exercise any of these rights, email us at info@auriqltd.co.uk. We will respond within one month.

## 12. Security

We take the security of your data seriously:

- Bank access tokens are encrypted at rest using AES encryption.
- Data is encrypted in transit using TLS.
- Access to your data is controlled and limited to what is needed to operate the service.
- Backups are encrypted and taken nightly.

## 13. Cookies

We use only essential cookies and local storage, needed to keep you signed in and to operate the app. We do not use advertising or analytics cookies, and we do not track you across other websites or apps.

## 14. Children

Sorted is intended for UK residents aged 18 or over. We do not knowingly collect data from anyone under 18. If you believe a child has provided us with personal data, please contact us and we will delete it.

## 15. Changes to this policy

We may update this policy from time to time, for example to reflect changes in the service or in the law. We will update the "Last updated" date at the top of this page when we do. If we make a material change, we will take reasonable steps to let you know, such as an in-app notice.

## 16. How to contact us and how to complain

If you have any questions about this policy or how we handle your data, or want to exercise any of your rights, contact us at:

**AURIQ LTD (trading as Sorted)**
Email: info@auriqltd.co.uk
Registered address: 124 City Road, London, EC1V 2NX, United Kingdom
ICO registration: ZC214737

If you are unhappy with how we have handled your data, you have the right to complain to the UK's data protection regulator, the Information Commissioner's Office (ICO):

Information Commissioner's Office
Website: ico.org.uk
Telephone: 0303 123 1113

We would appreciate the chance to address your concerns directly before you contact the ICO, but you are free to contact them at any time.
