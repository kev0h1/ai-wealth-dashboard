import { copyFile, cp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';
import { loadLegalPages } from '../src/legal.mjs';
import { directions, screenFile, screens, themes } from '../src/marketing-screens.mjs';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const repo = dirname(root);
const dist = join(root, 'dist');
const facts = JSON.parse(await readFile(join(root, 'src/product-facts.json'), 'utf8'));
const legalPages = await loadLegalPages(repo, facts.company.registeredOffice);
const currency = new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' });
const playUrl = facts.links.google;
const trial = `Eligible new paid subscribers may be offered one ${facts.trialDays}-day free trial. A card is required. Your subscription renews automatically unless you cancel before the trial ends.`;

const navItems = [
  ['how', 'How it works'],
  ['features', 'Features'],
  ['pricing', 'Pricing'],
  ['faq', 'FAQ'],
];

function brand(home, theme) {
  return `<a class="brand" href="${home}" aria-label="Sorted home" translate="no">
    <img src="../assets/sorted-logo-${theme}.svg" width="38" height="38" alt="">
    <span>Sorted</span>
  </a>`;
}

function header(home, theme) {
  const links = navItems.map(([id, label]) => `<a href="${home}#${id}">${label}</a>`).join('');
  return `<header class="site-header">
    <div class="wrap header-inner">
      ${brand(home, theme)}
      <nav class="desktop-nav" aria-label="Main navigation">${links}</nav>
      <details class="mobile-menu">
        <summary><span class="hamburger" aria-hidden="true"></span><span class="sr-only">Menu</span></summary>
        <nav class="menu-items" aria-label="Main navigation">${links}</nav>
      </details>
    </div>
  </header>`;
}

function footer(home, legal) {
  return `<footer class="site-footer">
    <div class="wrap footer-inner">
      <div class="footer-heading">
        <span class="footer-brand" translate="no">Sorted</span>
        <nav aria-label="Footer">
          <a href="${home}#features">Features</a>
          <a href="${home}#pricing">Pricing</a>
          <a href="${legal.terms}">Terms</a>
          <a href="${legal.privacy}">Privacy</a>
        </nav>
      </div>
      <div class="legal-disclosure">
        <p>${facts.tradingNameDisclosure} ${facts.agentDisclosure}</p>
        <p>${facts.company.name}, company number ${facts.company.number}. Registered office at ${facts.company.registeredOffice}.
          <a href="${facts.company.source}">Companies House record</a>.</p>
      </div>
    </div>
  </footer>`;
}

function screenshot(variant, theme, kind) {
  const hero = kind === 'amount';
  return `<figure class="product-shot">
    <div class="product-image">
      <img src="../assets/${screenFile(variant, theme, kind)}" width="1080" height="1920"
        ${hero ? 'fetchpriority="high"' : 'loading="lazy" decoding="async"'} alt="${screens[kind].alt}">
    </div>
    <figcaption${hero ? ' id="estimate"' : ''}>
      <strong>Illustrative app screen.</strong> ${hero ? `${facts.countsLine} ${facts.disclaimer}` : screens[kind].caption}
    </figcaption>
  </figure>`;
}

function hero(variant, theme) {
  return `<section class="hero wrap" aria-labelledby="headline">
    <div class="hero-copy">
      <h1 id="headline">Know what’s left before payday.</h1>
      <p class="lede">See an estimate of what’s left to spend, based on the accounts you connect and the bills Sorted knows about.</p>
      <div class="get-app">
        <a class="store-badge" href="${playUrl}">
          <img src="../assets/google-play-badge.png" width="646" height="250" alt="Get it on Google Play">
        </a>
        <span class="store-status">iPhone coming soon</span>
      </div>
    </div>
    ${screenshot(variant, theme, 'amount')}
  </section>`;
}

const how = `<section id="how" class="section wrap">
  <h2>How Sorted works</h2>
  <ol class="steps">
    <li><h3>Connect your accounts</h3><p>Choose which UK bank accounts to connect through open banking.</p></li>
    <li><h3>See what’s left</h3><p>Check your estimated Left to spend after upcoming bills, set-asides and your buffer.</p></li>
    <li><h3>Make your next move</h3><p>Review upcoming payments and see whether an account may need topping up.</p></li>
  </ol>
</section>`;

function feature(variant, theme, kind, title, copy) {
  return `<article class="feature">
    <div class="feature-copy"><h3>${title}</h3><p>${copy}</p></div>
    ${screenshot(variant, theme, kind)}
  </article>`;
}

function features(variant, theme) {
  return `<section id="features" class="section wrap features">
    <h2>See what’s due before payday</h2>
    <div class="feature-list">
      ${feature(variant, theme, 'upcoming', 'Upcoming payments', 'See the bills and one-off payments Sorted knows about, and which accounts may need attention.')}
      ${feature(variant, theme, 'cover', 'Suggested moves', 'If an account looks short for a payment, Sorted may suggest a transfer. You make any transfer in your bank app.')}
    </div>
    <div class="planning">
      <div><h3>Payday plan and set-asides</h3><p>See what your next pay period needs for bills, goals and one-off payments.</p></div>
      <div><h3>Ask Penny</h3><p>Ask a question about your money and check the figures behind the answer.</p></div>
    </div>
  </section>`;
}

function planRow(key, title, description) {
  const plan = facts.prices[key];
  return `<article class="plan">
    <h3>${title}</h3>
    <p class="plan-price">${plan.monthly ? `<strong>${currency.format(plan.monthly)}</strong> a month` : '<strong>Free</strong>'}</p>
    <p>${description}</p>${plan.annual ? `
    <p class="yearly"><span>${currency.format(plan.annual)}</span> billed yearly</p>` : ''}
  </article>`;
}

function pricing() {
  const { statements, lite, standard, plus } = facts.limits;
  const paidPlan = plan => `${plan.max_accounts === null ? 'Unlimited accounts' : `Up to ${plan.max_accounts} accounts`}. ${plan.penny_messages_per_month} Penny messages a month.`;
  return `<section id="pricing" class="pricing">
    <div class="wrap section">
      <h2>Plans and pricing</h2>
      <p>Start free with Statements. Check the price and billing period shown in the app before you subscribe.</p>
      <div class="price-list">
        ${planRow('statements', 'Statements', `Up to ${statements.statement_uploads_per_month} statement uploads and ${statements.penny_messages_per_month} Penny messages a month. Manual uploads only.`)}
        ${planRow('lite', 'Lite', paidPlan(lite))}
        ${planRow('standard', 'Standard', paidPlan(standard))}
        ${planRow('plus', 'Plus', paidPlan(plus))}
      </div>
      <p class="trial-disclosure">${trial}</p>
    </div>
  </section>`;
}

function privacySection(privacy) {
  return `<section class="section wrap privacy">
    <div>
      <h2>Your data and privacy</h2>
      <p>This website uses no forms, analytics or tracking cookies. Our privacy policy explains how Sorted uses your account and bank data.</p>
      <a class="text-link" href="${privacy}">Read the privacy policy</a>
    </div>
  </section>`;
}

const answers = [
  ['What does Left to spend mean?', `<p>It’s an estimate of what may be left before payday. ${facts.countsLine}</p>`],
  ['Can Sorted get it wrong?', `<p>${facts.disclaimer}</p>`],
  ['Will I be charged after the trial?', `<p>${trial}</p>`],
  ['Where can I get Sorted?', `<p>Download Sorted on <a href="${playUrl}">Google Play</a> for Android. The iPhone app is coming soon.</p>`],
];

function faq() {
  return `<section class="section wrap faq" id="faq">
    <h2>Frequently asked questions</h2>
    <div class="faq-list">
      ${answers.map(([question, answer]) => `<details>
        <summary><span>${question}</span><span class="disclosure-icon" aria-hidden="true"></span></summary>
        <div class="faq-answer">${answer}</div>
      </details>`).join('')}
    </div>
  </section>`;
}

function reviewControls(variant, theme, filename) {
  const other = theme === 'light' ? 'dark' : 'light';
  const switchers = Object.keys(directions).map(key =>
    `<a href="../${key}/${filename(theme)}"${key === variant ? ' aria-current="true"' : ''} aria-label="Direction ${key.toUpperCase()}">${key.toUpperCase()}</a>`,
  ).join('');
  return `<nav class="review-strip" aria-label="Review controls">
    ${switchers}
    <a href="${filename(other)}">${theme === 'light' ? 'Dark theme' : 'Light theme'}</a>
    <a href="../index.html">Review index</a>
  </nav>`;
}

function page({ title, description, body, theme = 'light', variant, filename }) {
  const base = variant ? '../' : '';
  return `<!doctype html>
<html lang="en-GB" data-theme="${theme}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex,nofollow">
  <meta name="theme-color" content="${theme === 'light' ? '#f0f2f7' : '#0f172a'}">
  <meta name="description" content="${description}">
  <link rel="icon" href="${base}assets/sorted-icon.png">
  <link rel="preload" href="${base}assets/figtree.woff2" as="font" type="font/woff2" crossorigin>
  <link rel="stylesheet" href="${base}site.css">
  <title>${title.replaceAll('&', '&amp;')}</title>
</head>
<body${variant ? ` class="variant-${variant}"` : ''}>
  <a class="skip" href="#content">Skip to content</a>${variant ? `
  ${reviewControls(variant, theme, filename)}` : ''}
  ${body}
</body>
</html>
`;
}

await rm(dist, { recursive: true, force: true });
await mkdir(dist, { recursive: true });
await cp(join(root, 'public/assets'), join(dist, 'assets'), { recursive: true });
await copyFile(join(root, 'src/site.css'), join(dist, 'site.css'));

for (const variant of Object.keys(directions)) {
  const directory = join(dist, variant);
  await mkdir(directory, { recursive: true });
  for (const theme of themes) {
    for (const kind of Object.keys(screens)) {
      const source = screenFile(variant, theme, kind, 'png');
      const destination = screenFile(variant, theme, kind);
      await sharp(join(repo, 'frontend/public/design-media/c22/phones', source))
        .webp({ lossless: true, effort: 6 })
        .toFile(join(dist, 'assets', destination));
    }
    const filename = mode => `${mode}.html`;
    const home = filename(theme);
    const legal = { privacy: `privacy-${theme}.html`, terms: `terms-${theme}.html` };
    const head = header(home, theme);
    const foot = footer(home, legal);
    await writeFile(join(directory, home), page({
      title: 'Sorted | Know what’s left before payday',
      description: 'See an estimated Left to spend, check upcoming payments and download Sorted on Google Play.',
      variant, theme, filename,
      body: `${head}<main id="content">${hero(variant, theme)}${how}${features(variant, theme)}${pricing()}${privacySection(legal.privacy)}${faq()}</main>${foot}`,
    }));

    for (const { slug, title, html } of legalPages) {
      await writeFile(join(directory, legal[slug]), page({
        title: slug === 'privacy' ? 'Sorted Privacy Policy' : title,
        description: slug === 'privacy' ? 'How Sorted handles your personal data.' : 'The terms and conditions for using Sorted.',
        variant, theme, filename: mode => `${slug}-${mode}.html`,
        body: `${head}<main id="content" class="legal-page">
          <article class="legal-document"><h1>${title.replaceAll('&', '&amp;')}</h1>${html}</article>
        </main>${foot}`,
      }));
    }
  }
}

await writeFile(join(dist, 'index.html'), page({
  title: 'Sorted website review',
  description: 'Two directions for the public Sorted website.',
  body: `<main id="content" class="direction-index wrap">
    <h1>Sorted website review</h1>
    <div class="direction-list">
      ${Object.entries(directions).map(([key, title]) => `<article>
        <h2>${title}</h2>
        <a class="text-link" href="${key}/light.html">Light theme <span class="sr-only">for ${title}</span></a>
        <a class="text-link" href="${key}/dark.html">Dark theme <span class="sr-only">for ${title}</span></a>
      </article>`).join('')}
    </div>
  </main>`,
}));
