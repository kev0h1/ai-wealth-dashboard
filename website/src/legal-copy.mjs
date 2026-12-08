const connectorReferences = [
  /\b(?:connectors?|Claude|Chat[\s-]*GPT|MCP)\b/i,
  /\b(?:connected|third[- ]party) (?:AI )?assistants?\b/i,
  /\bconnect(?:s|ed|ing)? (?:(?:an?|your|their)(?: own)? )?(?:AI )?assistants?\b/i,
  /\b(?:AI )?assistants? (?:that )?you connect\b/i,
];
const aiAssistants = /\bAI assistants?\b/i;

export function assertPublicLegalCopy(html, document, location) {
  const text = html
    .replace(/<!--.*?-->/gs, '')
    .replace(/<\/?(?:article|div|h[1-6]|li|ol|p|td|th|tr|ul|br)\b[^>]*>/gi, ' ')
    .replace(/<[^>]*>/g, '')
    .replace(/&(?:nbsp|#160|#x0*a0);/gi, ' ')
    .replace(/\s+/g, ' ');

  // Privacy describes Penny as the in-app AI assistant.
  const restricted = connectorReferences.map(pattern => text.match(pattern)).find(Boolean)
    ?? (document === 'terms' ? text.match(aiAssistants) : null);
  if (restricted) {
    throw new Error(`C35 public legal copy in ${location} contains restricted connector wording "${restricted[0]}". Check the shared legal source.`);
  }
}
