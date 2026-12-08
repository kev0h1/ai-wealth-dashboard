// The current C22 Pixel Play exports use a single fictional pay period.
export const directions = { a: 'App first', b: 'Payday story' };
export const themes = ['light', 'dark'];

export const screens = {
  amount: {
    number: '01',
    alt: 'Sorted home screen showing a fictional estimate of £312 left to spend before payday.',
  },
  upcoming: {
    number: '02',
    alt: 'Sorted Upcoming screen showing fictional payments due before payday, including an energy bill with a £120 shortfall.',
    caption: 'Amounts use fictional data. Upcoming payments are based on the payments Sorted knows about.',
  },
  cover: {
    number: '04',
    alt: 'Sorted home screen showing a suggested £120 transfer to cover a fictional shortfall.',
    caption: 'This example shows a suggested transfer for a fictional account.',
  },
};

export function screenFile(variant, theme, kind, extension = 'webp') {
  return `${variant}-android-play-${theme}-${screens[kind].number}-${kind}.${extension}`;
}
