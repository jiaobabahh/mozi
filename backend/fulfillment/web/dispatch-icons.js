// Outline symbols shared by the navigation rail and the overview readouts.
const paths = {
  overview:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  coordination:'M3 4h5v5H3z M16 15h5v5h-5z M5.5 9v5q0 3.5 3.5 3.5h4 M11 15l2.5 2.5L11 20 M18.5 15v-5Q18.5 6.5 15 6.5h-4 M13 4l-2.5 2.5L13 9',
  operations:'M3 3v18h18 M7 16l5-6 3 3 6-8 M16 5h5v5',
  tasks:'M9 5H5v16h14V5h-4 M9 3h6v4H9z M9 12h6 M9 16h4',
  resources:'M3 8l9-5 9 5-9 5z M3 12l9 5 9-5 M3 16l9 5 9-5',
  incidents:'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3z M12 9v5 M12 17v.2',
  flight:'M3 10L21 3l-7 18-3-8-8-3z M11 13L21 3',
  drone:'M9 9h6v6H9z M9 9L5 5m14 0-4 4m-6 6-4 4m10-4 4 4 M8 5a3 3 0 1 1-3-3 M16 5a3 3 0 1 1 3 3 M8 19a3 3 0 1 1-3-3 M16 19a3 3 0 1 0 3-3',
  locate:'M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0 M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0 M12 1v3m0 16v3M1 12h3m16 0h3',
  refresh:'M20 10a8 8 0 1 0-1 7 M20 4v6h-6',
  review:'M3 13h5l3-8 4 14 2-6h4'
};

export function symbol(name) {
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg'), path=document.createElementNS(ns,'path');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.setAttribute('aria-hidden','true');
  svg.setAttribute('class','desk-symbol');
  path.setAttribute('d',paths[name]);
  svg.append(path);
  return svg;
}
