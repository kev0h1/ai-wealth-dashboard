export const canonicalOrigin = 'https://sorted.auriqltd.co.uk';

export const publicPaths = Object.freeze({
  home: '/',
  how: '/how-it-works',
  features: '/features',
  pricing: '/pricing',
  security: '/security',
  faq: '/faq',
  about: '/about',
  privacy: '/privacy',
  terms: '/terms',
});

const socialImage = `${canonicalOrigin}/assets/sorted-social.png`;
const socialAlt = 'Sorted with an illustrative Left to spend screen and the headline Know what’s left before payday.';

export function escapeHtml(text) {
  return String(text ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function canonicalUrl(path) {
  const pathname = String(path ?? publicPaths.home);
  return `${canonicalOrigin}${pathname.startsWith('/') ? pathname : `/${pathname}`}`;
}

export function publicMetadata({ path, title, description }) {
  const canonical = canonicalUrl(path);
  const safeTitle = escapeHtml(title);
  const safeDescription = escapeHtml(description);
  const safeCanonical = escapeHtml(canonical);

  return [
    `<link rel="canonical" href="${safeCanonical}">`,
    `<meta property="og:type" content="website">`,
    `<meta property="og:site_name" content="Sorted">`,
    `<meta property="og:locale" content="en_GB">`,
    `<meta property="og:url" content="${safeCanonical}">`,
    `<meta property="og:title" content="${safeTitle}">`,
    `<meta property="og:description" content="${safeDescription}">`,
    `<meta property="og:image" content="${socialImage}">`,
    `<meta property="og:image:width" content="1200">`,
    `<meta property="og:image:height" content="630">`,
    `<meta property="og:image:alt" content="${escapeHtml(socialAlt)}">`,
    `<meta name="twitter:card" content="summary_large_image">`,
    `<meta name="twitter:title" content="${safeTitle}">`,
    `<meta name="twitter:description" content="${safeDescription}">`,
    `<meta name="twitter:image" content="${socialImage}">`,
    `<meta name="twitter:image:alt" content="${escapeHtml(socialAlt)}">`,
  ].join('\n');
}

export function sitemapXml() {
  const urls = Object.values(publicPaths)
    .map((path) => `  <url><loc>${escapeHtml(canonicalUrl(path))}</loc></url>`)
    .join('\n');

  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`;
}

export const robotsPublic = `User-agent: *\nAllow: /\n\nSitemap: ${canonicalOrigin}/sitemap.xml\n`;

export const robotsPreview = 'User-agent: *\nDisallow: /\n';
