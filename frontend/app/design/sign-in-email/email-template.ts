// A201 exploration only. The production email provider does not import this.
// Every interpolation below is a closed enum, a fixed colour or a fixture.
export type Variant = "a" | "b";
export type Theme = "light" | "dark";
export type View = "email" | "images-off" | "plain";

export const SAMPLE_CODE = "418207";
export const SUBJECT = "Your Sorted sign-in code";
export const ICON_PATH = "/icons/icon-192.png";
export const ICON_URL = `https://wealth.auriqltd.co.uk${ICON_PATH}`;

// Exact A197 fallback, including punctuation, paragraph breaks and final LF.
export const PLAIN_TEXT =
  `Your Sorted sign-in code is ${SAMPLE_CODE}.\n\n` +
  "It works once and expires in 10 minutes. Type it into the app to sign in.\n\n" +
  "If you did not ask for this, you can ignore this email. Nobody can sign in without the code.\n\n" +
  "Sorted, by Auriq\n";

export const OPTIONS = {
  a: {
    name: "Quiet card",
    description: "A compact branded card, with the code on a quiet inset surface.",
  },
  b: {
    name: "Plain letter",
    description: "A simple letter, with a ruled code block and fewer surfaces.",
  },
} as const;

const PALETTES = {
  light: { canvas: "#f0f2f7", surface: "#ffffff", ink: "#0f172a", secondary: "#475569", line: "#e2e8f0" },
  dark: { canvas: "#0f172a", surface: "#1e293b", ink: "#f1f5f9", secondary: "#cbd5e1", line: "#334155" },
} as const;
const FONT = "Arial, Helvetica, sans-serif";

export function emailFragment(variant: Variant, theme: Theme, images = true, localIcon = false) {
  const c = PALETTES[theme];
  const card = variant === "a";
  const paper = card ? c.surface : c.canvas;
  const inset = card ? "24px" : "0";
  const rule = `1px solid ${c.line}`;
  const logo = images
    ? `<img src="${localIcon ? ICON_PATH : ICON_URL}" width="40" height="40" alt="" style="display:block;border:0;border-radius:8px;" />`
    : `<span style="display:block;width:40px;height:40px;line-height:40px;text-align:center;font-size:20px;font-weight:700;color:${c.ink};" aria-hidden="true">S</span>`;

  return `<div class="email-canvas" style="background-color:${c.canvas};color:${c.ink};font-family:${FONT};padding:24px 16px;">
<!--[if mso]><table role="presentation" align="center" width="528" cellpadding="0" cellspacing="0"><tr><td><![endif]-->
<table role="presentation" align="center" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:528px;margin:0 auto;border-collapse:separate;border-spacing:0;">
<tr><td class="email-paper" bgcolor="${paper}" style="background-color:${paper};${card ? `border:1px solid ${c.line};border-radius:16px;` : ""}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;border-collapse:collapse;">
<tr><td data-a201-band="identity" class="email-rule" style="padding:24px ${inset};border-bottom:${rule};${card ? "" : `border-top:${rule};`}">
<table data-a201-content role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;"><tr>
<td width="40" valign="middle">${logo}</td>
<td valign="middle" style="padding-left:12px;"><p class="email-ink" translate="no" style="margin:0;color:${c.ink};font-family:${FONT};font-size:20px;line-height:28px;font-weight:700;">Sorted</p></td>
</tr></table>
</td></tr>
<tr><td style="padding:28px ${inset} 0;">
<p class="email-ink" style="margin:0 0 16px;color:${c.ink};font-family:${FONT};font-size:16px;line-height:24px;">Your Sorted sign-in code is</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;border-collapse:separate;border-spacing:0;">
<tr><td data-a201-band="code" class="${card ? "email-code-surface" : "email-rule"}" align="${card ? "center" : "left"}" ${card ? `bgcolor="${c.canvas}"` : ""} style="padding:20px ${card ? "8px" : "0"};${card ? `background-color:${c.canvas};border:1px solid ${c.line};border-radius:12px;` : `border-top:${rule};border-bottom:${rule};`}">
<p data-a201-content class="email-ink" style="margin:0;color:${c.ink};font-family:${FONT};font-size:36px;font-weight:700;line-height:48px;letter-spacing:6px;white-space:nowrap;" dir="ltr" translate="no"><span data-a201-code>${SAMPLE_CODE}</span><span style="font-size:0;letter-spacing:0;">.</span></p>
</td></tr></table>
<p class="email-ink" style="margin:20px 0 0;color:${c.ink};font-family:${FONT};font-size:16px;line-height:24px;">It works once and expires in 10 minutes. Type it into the app to sign in.</p>
<p class="email-secondary" style="margin:20px 0 0;color:${c.secondary};font-family:${FONT};font-size:14px;line-height:22px;">If you did not ask for this, you can ignore this email. Nobody can sign in without the code.</p>
</td></tr>
<tr><td style="padding:24px ${inset} 28px;"><p class="email-secondary" style="margin:0;color:${c.secondary};font-family:${FONT};font-size:14px;line-height:22px;" translate="no">Sorted, by Auriq</p></td></tr>
</table>
</td></tr></table>
<!--[if mso]></td></tr></table><![endif]-->
</div>`;
}

// Inline styles are the usable light baseline in clients which strip <style>.
// Native dark support is progressive enhancement, not a compatibility claim.
const DARK_CSS = `
@media (prefers-color-scheme:dark) {
  body,.email-canvas,.email-code-surface {background-color:#0f172a !important;}
  .email-paper {background-color:#1e293b !important;}
  .email-letter .email-paper {background-color:#0f172a !important;}
  .email-ink {color:#f1f5f9 !important;}
  .email-secondary {color:#cbd5e1 !important;}
  .email-paper,.email-rule,.email-code-surface {border-color:#334155 !important;}
}
[data-ogsc] .email-canvas,[data-ogsc] .email-code-surface {background-color:#0f172a !important;}
[data-ogsc] .email-paper {background-color:#1e293b !important;}
[data-ogsc] .email-letter .email-paper {background-color:#0f172a !important;}
[data-ogsc] .email-ink {color:#f1f5f9 !important;}
[data-ogsc] .email-secondary {color:#cbd5e1 !important;}
[data-ogsc] .email-paper,[data-ogsc] .email-rule,[data-ogsc] .email-code-surface {border-color:#334155 !important;}
`;

export function emailDocument(variant: Variant) {
  return `<!doctype html>
<html lang="en-GB"><head><meta charset="utf-8" /><meta name="viewport" content="width=device-width,initial-scale=1" />
<meta name="color-scheme" content="light dark" /><meta name="supported-color-schemes" content="light dark" />
<meta name="format-detection" content="telephone=no,date=no,address=no,email=no" />
<title>${SUBJECT}</title>
<style>:root{color-scheme:light dark;supported-color-schemes:light dark;}body{margin:0;padding:0;}table,td{mso-table-lspace:0pt;mso-table-rspace:0pt;}img{-ms-interpolation-mode:bicubic;}${DARK_CSS}</style>
</head><body class="${variant === "b" ? "email-letter" : "email-card"}" style="margin:0;padding:0;background-color:#f0f2f7;">
${emailFragment(variant, "light")}
</body></html>`;
}
