// Icônes au trait (24 × 24), dessinées à la main pour rester légères.
const svg = (body: string) => `<svg viewBox="0 0 24 24" aria-hidden="true">${body}</svg>`;

export const ICON = {
  select: svg(`<path d="M5 3l14 8-6.2 1.8L11 19z"/>`),
  delay: svg(`<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>`),
  gate: svg(`<path d="M4 21V7M20 21V7M4 10h16"/><path d="M7 10l-2 3.5M11 10l-2 3.5M15 10l-2 3.5M19 10l-2 3.5"/>`),
  alert: svg(`<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4.5M12 17.2v.3"/>`),
  wrench: svg(`<path d="M14.7 3.8a4.6 4.6 0 0 0-4 6.3L3.8 17a2.1 2.1 0 0 0 3 3l6.9-6.9a4.6 4.6 0 0 0 6.3-4l-2.9 1.1-2.4-2.4z"/>`),
  check: svg(`<rect x="5.5" y="4" width="13" height="16.5" rx="2"/><path d="M9 4V3h6v1M9 10.5l2 2 4-4M9 16h6"/>`),
  play: svg(`<path d="M7.5 5l11 7-11 7z"/>`),
  plane: svg(`<path d="M21 15.5v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0v5l-8 5v2l8-2.5v5.5l-2 1.5v1.5l3.5-1 3.5 1V20l-2-1.5V13z"/>`),
  truck: svg(`<path d="M2.5 6.5h11v9.5h-11zM13.5 9.5h4l3.5 3.5v3h-7.5"/><circle cx="6.5" cy="17" r="1.7"/><circle cx="17" cy="17" r="1.7"/>`),
  door: svg(`<path d="M4 21h16M6 21V4h12v17"/><path d="M14.5 12.5v.5"/>`),
  eye: svg(`<path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z"/><circle cx="12" cy="12" r="2.8"/>`),
};
