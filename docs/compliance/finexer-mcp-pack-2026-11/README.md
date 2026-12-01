# MCP connector evidence pack for Finexer (F27, Finexer Q5)

Prepared 2026-11-26. Frames 1 and 2 recaptured 2026-12-01 (F34), see below. This pack shows the journey a Sorted customer follows to connect an AI assistant, in order, and says which frames are captured here and which still need Kevin's phone captures. Companion documents:

- Proposed Privacy Policy and Terms wording (F25): [finexer-mcp-policy-wording-2026-11.md](../finexer-mcp-policy-wording-2026-11.md)
- Security retest report (F26): [report-for-finexer.md](../../security/pentest-runs/F26-2026-11-26/report-for-finexer.md)

## Important: what these frames are

- The connector is not live in production. Production hides the connector sections while the flag is off.
- Frames 1 to 4 are the real production components (`OAuthConsentCard`, `ConnectedAssistantsCard`, `McpActivityPage`) rendered from a throwaway fixture page with fictional data (assistants Claude and ChatGPT, fictional dates and tool calls). No user was signed in, no token was minted, no real API was called, and no real data is shown. Real screens will list the real tool names and dates.
- Frames 5 and 6 are the real Privacy and Terms pages rendered from this branch's build with the connector flag on. They are builds of the branch, not production renders.
- All frames: 390 px wide phone viewport, 2x pixel density, headless Chrome. The fixture page and capture script are kept in `capture/` as `.txt` files so the method can be repeated (the fixture was deleted from the code base after capture).

## Recapture 2026-12-01 (F34)

Frames 1 and 2 were first captured 2026-11-26, before F30 and F32 merged. They were re-rendered on 2026-12-01 from the current production components (`OAuthConsentCard`, `ConnectedAssistantsCard`) with fictional data, using the same method (390 px, 2x, headless Chrome, throwaway fixture page deleted afterwards). What changed:

- Frame 1 (consent card) now shows F32's line above the buttons: "Only continue if you started this connection from your assistant."
- Frame 2 (Settings, Connected assistants) now shows F30's named list from the allowlist: "Claude and ChatGPT can connect to Sorted. Other assistants cannot connect."
- Frames 3 to 6 are unchanged from 2026-11-26. `frames/real/` is Kevin's and was not touched.

## Recapture 2026-12-01 (F35)

Frames 1, 5 and 6 were re-rendered the same day (390 px, 2x, headless Chrome, fictional data, fixture deleted afterwards) after the provider warning was reworded: Sorted checks which assistants can connect, but does not control how the assistant's provider keeps or uses your data; its retention, training and international processing rules are its own, and Finexer has not assessed it; data shared cannot be recalled. Frame 1 names the verified assistant (Claude); Privacy and Terms use the same statement. Frames 2 to 4 are unchanged.

## The journey, in order

| # | Step | Frame | Status |
|---|------|-------|--------|
| A | Customer adds Sorted as a connector in Claude or ChatGPT (pastes the Sorted connector address) | [frames/real/A-add-in-claude.png](frames/real/A-add-in-claude.png) (Claude, captured 2026-12-01, email cropped out) | Claude captured; ChatGPT still to come |
| B | The assistant opens Sorted's consent screen. Sorted shows the verified redirect host and assistant name, a per-scope list the customer can untick, the provider warning, and Allow selected data / Deny | [frames/01-consent-card.png](frames/01-consent-card.png) (fixture render); real Claude capture: [frames/real/B-consent-real.png](frames/real/B-consent-real.png) (captured 2026-12-01, as captured) | Captured as fixture; real Claude capture added; ChatGPT still to come |
| C | The assistant is connected and answers a question using Sorted data | [frames/real/C-connected-answering-claude-1.png](frames/real/C-connected-answering-claude-1.png), [-2](frames/real/C-connected-answering-claude-2.png) (Claude, captured 2026-12-01, money figures covered) | Claude captured; ChatGPT still to come |
| D | Settings, Connected assistants: each assistant listed with what it can read, last used, connected date, and Disconnect | [frames/02-settings-connected-assistants.png](frames/02-settings-connected-assistants.png) (fixture render) | Captured as fixture; real capture also needed |
| E | Disconnect confirmation: "It will lose access straight away" | [frames/03-settings-disconnect-confirm.png](frames/03-settings-disconnect-confirm.png) (fixture render) | Captured as fixture |
| F | Activity log (View full log): every request, which assistant, when, read-only; kept 90 days | [frames/04-activity-log.png](frames/04-activity-log.png) (fixture render) | Captured as fixture; real capture also needed |
| G | Privacy Policy, section 6 "AI assistants you connect" | [frames/05-privacy-ai-assistants.png](frames/05-privacy-ai-assistants.png) | Captured (branch build, flag on) |
| H | Terms, "Connecting an AI assistant" | [frames/06-terms-connecting-an-ai-assistant.png](frames/06-terms-connecting-an-ai-assistant.png) | Captured (branch build, flag on) |

What the frames show: frame 1 lists the three scope groups (account information and balances; upcoming bills, plans and tax figures; spending analysis by category and merchant), all ticked by default, each with a plain disclosure that raw transaction rows are not included. Frames 5 and 6 match the wording in the F25 file above.

## Frames Kevin must capture on his phone (real sessions)

Use a real device, a test account Kevin is happy to show, with the connector flag on (UAT). Crop out anything personal (email, real balances) or capture on a test user. Name files as below and drop them in `frames/real/`.

1. `A-add-in-claude.png` and `A-add-in-chatgpt.png`: the assistant's "add custom connector" screen with the Sorted connector address entered, before connecting. One for each of Claude and ChatGPT.
2. `B-consent-real.png`: the real consent screen reached from the assistant, authenticated, showing the real per-scope list, the redirect host (`claude.ai` or `chatgpt.com`) and the assistant name taken from Sorted's allowlist. Scroll if needed so the full list, the "Before you share" paragraph and both buttons are shown (two screenshots if it does not fit). If possible, one more with one box unticked.
3. `C-connected-answering-claude.png` and `C-connected-answering-chatgpt.png`: each assistant, after connecting, answering a simple question that uses Sorted data (for example "what is my left to spend"), with the connector name visible. Redact figures if wished.
4. `D-settings-connected-assistants.png`: Settings, Connected assistants, with at least one connected assistant, its read summary, last used and connected dates, and the Disconnect button visible.
5. `E-disconnect-confirm.png` and `E-disconnected.png`: the Disconnect confirmation, then the list after disconnecting showing the "disconnected" line (it appears for only about 5 seconds, so capture it straight away).
6. `F-activity-log.png`: the Activity log opened from "View full log" with real rows from step 3, showing assistant name, tool, date and time, and the 90 day note.
7. Optional: `G-denied-or-unlisted.png`: an assistant that is not on the allowlist being refused, if Kevin wants to evidence that unknown assistants cannot connect.

## Copy and design notes

Copy follows the project rules (British English, no em dashes). The consent card is the approved F23 variant A as built in F28.
