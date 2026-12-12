export type PreviewPlatform = 'ios' | 'android';
export type PreviewScenario = 'available' | 'next-release' | 'current' | 'locked' | 'required' | 'offline';

export type PreviewState = {
  platform: PreviewPlatform;
  scenario: PreviewScenario;
  visibleVersion: string | null;
  seen: readonly string[];
};

export const STORE_DETAILS: Record<PreviewPlatform, { label: string; url: string }> = {
  ios: {
    label: 'App Store',
    url: 'https://apps.apple.com/gb/app/sorted-your-money-understood/id6809018846',
  },
  android: {
    label: 'Google Play',
    url: 'https://play.google.com/store/apps/details?id=co.uk.auriqltd.sorted',
  },
};

export function createPreviewState(platform: PreviewPlatform, scenario: PreviewScenario): PreviewState {
  return changePreviewState({ platform, scenario, visibleVersion: null, seen: [] }, platform, scenario);
}

export function changePreviewState(
  previous: PreviewState,
  platform: PreviewPlatform,
  scenario: PreviewScenario,
): PreviewState {
  const version = scenario === 'available' ? '1.5.0' : scenario === 'next-release' ? '1.6.0' : null;
  if (!version) return { ...previous, platform, scenario, visibleVersion: null };

  const key = `${platform}:${version}`;
  const alreadyVisible = previous.platform === platform && previous.visibleVersion === version;
  if (alreadyVisible) return { ...previous, platform, scenario };
  if (previous.seen.includes(key)) return { ...previous, platform, scenario, visibleVersion: null };

  return { platform, scenario, visibleVersion: version, seen: [...previous.seen, key] };
}

export function dismissPreviewUpdate(previous: PreviewState): PreviewState {
  return { ...previous, visibleVersion: null };
}
