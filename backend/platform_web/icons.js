// A single family of simple, 24-unit line icons for navigation and actions.
const paths = {
  home:'M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z',
  grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  orders:'M8 5H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-3 M8 3h8v4H8z M8 11h8 M8 15h6',
  route:'M8 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0 M16 18a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0 M8 6h8a3 3 0 1 1 0 6H8a3 3 0 1 0 0 6h8',
  drone:'M3 9a4 4 0 1 1 6-6m6 0a4 4 0 1 1 6 6m0 6a4 4 0 1 1-6 6m-6 0a4 4 0 1 1-6-6M6 6l4 4m4 4 4 4M6 18l4-4m4-4 4-4 M9 12a3 3 0 1 0 6 0 3 3 0 0 0-6 0',
  alert:'M10.2 4.4a2 2 0 0 1 3.6 0l8 13.6a2 2 0 0 1-1.8 3H4a2 2 0 0 1-1.8-3z M12 9v4m0 4v.1',
  chart:'M3 3v17h18M7 15l4-5 4 2 6-7M17 5h4v4',
  globe:'M2 12a10 10 0 1 0 20 0 10 10 0 0 0-20 0M2 12h20M12 2a15 15 0 0 1 0 20 15 15 0 0 1 0-20',
  flight:'M21 3 3 10.5l7.5 3L13.5 21ZM10.5 13.5 21 3',
  radar:'M21 10a9 9 0 1 1-7-7M17 12a5 5 0 1 1-5-5m0 5 8-8M11 12a1 1 0 1 0 2 0 1 1 0 1 0-2 0',
  flask:'M8 3h8M10 3v6l-6 9a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-6-9V3M7 14h10',
  bars:'M3 13h4v8H3zM10 3h4v18h-4zM17 8h4v13h-4z',
  layers:'m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5',
  compass:'M2 12a10 10 0 1 0 20 0 10 10 0 1 0-20 0M7 17l3-7 7-3-3 7Z',
  find:'M3 10a7 7 0 1 0 14 0 7 7 0 0 0-14 0m12 5 6 6',
  panel:'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2M9 4v16',
  expand:'M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5',
  restore:'M4 9h5V4M15 4v5h5M20 15h-5v5M9 20v-5H4',
  close:'M6 6l12 12M6 18 18 6', go:'M5 12h14m-6-6 6 6-6 6',
  swap:'M3 8h17l-4-4m5 12H4l4 4', user:'M8 8a4 4 0 1 0 8 0 4 4 0 1 0-8 0M4 21a8 7 0 0 1 16 0',
  menu:'M3 6h18M3 12h18M3 18h18'
};
export function icon(name) {
  return '<svg aria-hidden="true" viewBox="0 0 24 24" class="mz-icon"><path d="'+paths[name]+'"/></svg>';
}
