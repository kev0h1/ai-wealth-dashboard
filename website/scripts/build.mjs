import { copyFile, cp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';
import { assertPublicLegalCopy } from '../src/legal-copy.mjs';
import { loadLegalPages } from '../src/legal.mjs';
import { directions, screenFile, screens, themes } from '../src/marketing-screens.mjs';
import { additionalPublicPages } from '../src/public-pages.mjs';
import { escapeHtml, publicMetadata, publicPaths, robotsPreview, robotsPublic, sitemapXml } from '../src/public-seo.mjs';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const repo = dirname(root);
const preview = process.argv.includes('--preview');
const dist = join(root, preview ? 'dist-preview' : 'dist');
const assets = preview ? '../assets/' : '/assets/';
const approvedVariant = 'a';
const facts = JSON.parse(await readFile(join(root, 'src/product-facts.json'), 'utf8'));
const legalPages = await loadLegalPages(repo, facts.company.registeredOffice);
const currency = new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' });
const appStoreUrl = facts.links.apple;
const playUrl = facts.links.google;
const homeDescription = 'See an estimated Left to spend, check upcoming payments and download Sorted on the App Store or Google Play.';
const trial = `Eligible new paid subscribers may be offered one ${facts.trialDays}-day free trial. A card is required. Your subscription renews automatically unless you cancel before the trial ends.`;

const navItems = [
  ['how', 'How it works'],
  ['features', 'Features'],
  ['pricing', 'Pricing'],
  ['faq', 'FAQ'],
];

function themedImage(theme, source, attributes) {
  const image = `<img src="${assets}${source(theme === 'system' ? 'light' : theme)}" ${attributes}>`;
  return theme === 'system'
    ? `<picture><source media="(prefers-color-scheme: dark)" srcset="${assets}${source('dark')}">${image}</picture>`
    : image;
}

function brand(home, theme) {
  return `<a class="brand" href="${home}" aria-label="Sorted home" translate="no">
    ${themedImage(theme, mode => `sorted-logo-${mode}.svg`, 'width="38" height="38" alt=""')}
    <span>Sorted</span>
  </a>`;
}

function header(home, theme, currentPage) {
  const links = navItems.map(([id, label]) => {
    const href = preview ? `${home}#${id}` : publicPaths[id];
    return `<a href="${href}"${id === currentPage ? ' aria-current="page"' : ''}>${label}</a>`;
  }).join('');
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

function footer(home, legal, { appleCredit = false } = {}) {
  return `<footer class="site-footer">
    <div class="wrap footer-inner">
      <div class="footer-heading">
        <span class="footer-brand" translate="no">Sorted</span>
        <nav aria-label="Footer">
          <a href="${preview ? `${home}#features` : publicPaths.features}">Features</a>
          <a href="${preview ? `${home}#pricing` : publicPaths.pricing}">Pricing</a>${preview ? '' : `
          <a href="${publicPaths.security}">Security</a>
          <a href="${publicPaths.about}">About</a>`}
          <a href="${legal.terms}">Terms</a>
          <a href="${legal.privacy}">Privacy</a>
        </nav>
      </div>
      <div class="legal-disclosure">
        <p>${facts.tradingNameDisclosure} ${facts.agentDisclosure}</p>
        <p>${facts.company.name}, company number ${facts.company.number}. Registered office at ${facts.company.registeredOffice}.</p>${appleCredit ? `
        <p>Apple, the Apple logo, App Store and iPhone are trademarks of Apple Inc.</p>` : ''}
      </div>
    </div>
  </footer>`;
}

function screenshot(variant, theme, kind) {
  const hero = kind === 'amount';
  return `<figure class="product-shot">
    <div class="product-image">
      ${themedImage(theme, mode => screenFile(variant, mode, kind), `width="1080" height="1920"
        ${hero ? 'fetchpriority="high"' : 'loading="lazy" decoding="async"'} alt="${screens[kind].alt}"`)}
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
        <a class="store-badge" href="${appStoreUrl}" translate="no">
          <img src="${assets}app-store-badge.svg" width="120" height="40" alt="Download on the App Store">
        </a>
        <a class="store-badge store-badge-play" href="${playUrl}" translate="no">
          <img src="${assets}google-play-badge.png" width="646" height="250" alt="Get it on Google Play">
        </a>
      </div>
    </div>
    ${screenshot(variant, theme, 'amount')}
  </section>`;
}

function how(heading = 'h2') {
  const step = heading === 'h1' ? 'h2' : 'h3';
  return `<section id="how" class="section wrap">
  <${heading}>How Sorted works</${heading}>
  <ol class="steps">
    <li><${step}>Connect your accounts</${step}><p>Choose which UK bank accounts to connect through open banking.</p></li>
    <li><${step}>See what’s left</${step}><p>Check your estimated Left to spend after upcoming bills, set-asides and your buffer.</p></li>
    <li><${step}>Make your next move</${step}><p>Review upcoming payments and see whether an account may need topping up.</p></li>
  </ol>
</section>`;
}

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

function planRow(key, title, description, heading) {
  const plan = facts.prices[key];
  return `<article class="plan">
    <${heading}>${title}</${heading}>
    <p class="plan-price">${plan.monthly ? `<strong>${currency.format(plan.monthly)}</strong> a month` : '<strong>Free</strong>'}</p>
    <p>${description}</p>${plan.annual ? `
    <p class="yearly"><span>${currency.format(plan.annual)}</span> billed yearly</p>` : ''}
  </article>`;
}

function pricing(heading = 'h2') {
  const planHeading = heading === 'h1' ? 'h2' : 'h3';
  const { statements, lite, standard, plus } = facts.limits;
  const paidPlan = plan => `${plan.max_accounts === null ? 'Unlimited accounts' : `Up to ${plan.max_accounts} accounts`}. ${plan.penny_messages_per_month} Penny messages a month.`;
  return `<section id="pricing" class="pricing">
    <div class="wrap section">
      <${heading}>Plans and pricing</${heading}>
      <p>Start free with Statements. Check the price and billing period shown in the app before you subscribe.</p>
      <div class="price-list">
        ${planRow('statements', 'Statements', `Up to ${statements.statement_uploads_per_month} statement uploads and ${statements.penny_messages_per_month} Penny messages a month. Manual uploads only.`, planHeading)}
        ${planRow('lite', 'Lite', paidPlan(lite), planHeading)}
        ${planRow('standard', 'Standard', paidPlan(standard), planHeading)}
        ${planRow('plus', 'Plus', paidPlan(plus), planHeading)}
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
  ['Where can I get Sorted?', `<p>Download Sorted on the <a href="${appStoreUrl}" translate="no">App&nbsp;Store</a> for iPhone or <a href="${playUrl}" translate="no">Google&nbsp;Play</a> for Android.</p>`],
];

function faq(heading = 'h2') {
  const questions = heading === 'h1' ? [
    ...answers,
    ['Can I start without connecting a bank?', `<p>Yes. The <a href="${publicPaths.pricing}">free Statements plan</a> lets you upload statements yourself.</p>`],
    ['Can Sorted move my money?', '<p>Sorted can suggest a transfer if an account looks short for a payment. You make any transfer in your bank app.</p>'],
  ] : answers;
  return `<section class="section wrap faq" id="faq">
    <${heading}>Frequently asked questions</${heading}>
    <div class="faq-list">
      ${questions.map(([question, answer]) => `<details>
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

function page({ title, description, body, theme = 'light', variant, filename, path }) {
  const base = preview ? (variant ? '../' : '') : '/';
  const indexing = preview ? '<meta name="robots" content="noindex,nofollow">' : publicMetadata({ path, title, description });
  const themeColour = theme === 'system'
    ? `<meta name="theme-color" content="#f0f2f7" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#0f172a" media="(prefers-color-scheme: dark)">`
    : `<meta name="theme-color" content="${theme === 'light' ? '#f0f2f7' : '#0f172a'}">`;
  return `<!doctype html>
<html lang="en-GB" data-theme="${theme}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  ${indexing}
  ${themeColour}
  <meta name="description" content="${escapeHtml(description)}">
  <link rel="icon" href="${base}assets/sorted-icon.png">
  <link rel="preload" href="${base}assets/figtree.woff2" as="font" type="font/woff2" crossorigin>
  <link rel="stylesheet" href="${base}site.css">
  <title>${escapeHtml(title)}</title>
</head>
<body${variant ? ` class="variant-${variant}"` : ''}>
  <a class="skip" href="#content">Skip to content</a>${preview && variant ? `
  ${reviewControls(variant, theme, filename)}` : ''}
  ${body}
</body>
</html>
`;
}

function legalArticle({ title, html }) {
  return `<article class="legal-document"><h1>${escapeHtml(title)}</h1>${html}</article>`;
}

function homeContent(variant, theme, privacy) {
  return `${hero(variant, theme)}${how()}${features(variant, theme)}${pricing()}${privacySection(privacy)}${faq()}`;
}

async function prepareAssets() {
  await cp(join(root, 'public/assets'), join(dist, 'assets'), { recursive: true });
  for (const variant of preview ? Object.keys(directions) : [approvedVariant]) {
    for (const theme of themes) {
      for (const kind of Object.keys(screens)) {
        const source = screenFile(variant, theme, kind, 'png');
        const destination = screenFile(variant, theme, kind);
        await sharp(join(repo, 'frontend/public/design-media/c22/phones', source))
          .webp({ lossless: true, effort: 6 })
          .toFile(join(dist, 'assets', destination));
      }
    }
  }
  if (preview) {
    await copyFile(join(root, 'src/site.css'), join(dist, 'site.css'));
  } else {
    const shared = await readFile(join(root, 'src/site.css'), 'utf8');
    const publicCss = await readFile(join(root, 'src/public-site.css'), 'utf8');
    await writeFile(join(dist, 'site.css'), `${shared}\n${publicCss}`);
    await copyFile(join(root, 'public/sorted-social.png'), join(dist, 'assets/sorted-social.png'));
  }
}

async function writePublicPage(key, { title, description, body }, legal = false) {
  const path = publicPaths[key];
  const markup = page({
    title, description, path, theme: 'system', variant: approvedVariant,
    body: `${header(publicPaths.home, 'system', key)}<main id="content"${legal ? ' class="legal-page"' : ''}>${body}</main>${footer(publicPaths.home, publicPaths, { appleCredit: key === 'home' })}`,
  });
  if (legal) assertPublicLegalCopy(markup, key, path);
  const filename = path === '/' ? 'index.html' : `${path.slice(1)}.html`;
  await writeFile(join(dist, filename), markup);
}

async function buildPublic() {
  const pages = {
    home: {
      title: 'Sorted | Know what’s left before payday',
      description: homeDescription,
      body: homeContent(approvedVariant, 'system', publicPaths.privacy),
    },
    how: {
      title: 'How it works | Sorted',
      description: 'Connect your accounts, check your estimated Left to spend and see which payments are due before payday.',
      body: `${how('h1')}<section class="section wrap content-page content-follow">
        <h2>Start with statements</h2>
        <p>You can upload statements yourself on the free Statements plan. If you choose to connect a bank account, you’ll approve read-only access with your bank.</p>
        <a class="text-link" href="${publicPaths.security}">How bank access works</a>
      </section>`,
    },
    features: {
      title: 'Features | Sorted',
      description: 'Explore Left to spend, upcoming bills, the Payday plan, set-asides and Penny in Sorted.',
      body: `<section class="section wrap content-page">
        <h1>Features</h1>
        <p class="content-intro">See what may be left before payday and what your accounts need to cover.</p>
        <div class="content-grid">
          <div><h2>Left to spend</h2><p>${facts.countsLine}</p><p>${facts.disclaimer}</p></div>
          <div><h2>What to check next</h2><p>Review Upcoming when a bill is due or an account may need topping up.</p></div>
        </div>
      </section>${features(approvedVariant, 'system')}`,
    },
    pricing: {
      title: 'Plans and pricing | Sorted',
      description: 'Compare the free Statements plan and Sorted’s Lite, Standard and Plus subscriptions.',
      body: pricing('h1'),
    },
    faq: {
      title: 'Frequently asked questions | Sorted',
      description: 'Answers about Sorted’s Left to spend estimate, app availability, subscriptions and bank connections.',
      body: faq('h1'),
    },
    ...additionalPublicPages({ paths: publicPaths, facts }),
  };
  for (const [key, content] of Object.entries(pages)) await writePublicPage(key, content);
  for (const doc of legalPages) {
    await writePublicPage(doc.slug, {
      title: doc.slug === 'privacy' ? 'Sorted Privacy Policy' : doc.title,
      description: doc.slug === 'privacy' ? 'How Sorted handles your personal data.' : 'The terms and conditions for using Sorted.',
      body: legalArticle(doc),
    }, true);
  }
  await writeFile(join(dist, 'sitemap.xml'), sitemapXml());
  await writeFile(join(dist, 'robots-public.txt'), robotsPublic);
  await writeFile(join(dist, 'robots-preview.txt'), robotsPreview);
}

async function buildPreview() {
  for (const variant of Object.keys(directions)) {
    const directory = join(dist, variant);
    await mkdir(directory, { recursive: true });
    for (const theme of themes) {
      const filename = mode => `${mode}.html`;
      const home = filename(theme);
      const legal = { privacy: `privacy-${theme}.html`, terms: `terms-${theme}.html` };
      const head = header(home, theme);
      const foot = footer(home, legal);
      await writeFile(join(directory, home), page({
        title: 'Sorted | Know what’s left before payday',
        description: homeDescription,
        variant, theme, filename,
        body: `${head}<main id="content">${homeContent(variant, theme, legal.privacy)}</main>${footer(home, legal, { appleCredit: true })}`,
      }));

      for (const { slug, title, html } of legalPages) {
        await writeFile(join(directory, legal[slug]), page({
          title: slug === 'privacy' ? 'Sorted Privacy Policy' : title,
          description: slug === 'privacy' ? 'How Sorted handles your personal data.' : 'The terms and conditions for using Sorted.',
          variant, theme, filename: mode => `${slug}-${mode}.html`,
          body: `${head}<main id="content" class="legal-page">
          ${legalArticle({ title, html })}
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
}

await rm(dist, { recursive: true, force: true });
await mkdir(dist, { recursive: true });
await prepareAssets();

if (preview) await buildPreview();
else await buildPublic();
