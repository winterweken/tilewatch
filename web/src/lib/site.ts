export const SITE = {
  title: 'Tilewatch',
  description:
    "Real dates for the City of Toronto's 3D Massing context tiles: which file you actually download, and how old it is.",
  author: 'Carter',
  url: 'https://tilewatch.notdedyet.com',
  locale: 'en',
  home: 'https://notdedyet.com',
  post: 'https://notdedyet.com/posts/the-2025-tile-is-from-2021/',
  city: 'https://open.toronto.ca/dataset/3d-massing/',
  licence: 'https://open.toronto.ca/open-data-license/',
  nav: [
    { label: 'Map', href: '/' },
    { label: 'Changes', href: '/changes/' },
    { label: 'Methods', href: '/methods/' },
  ],
} as const;
