import {icon} from './icons.js';

const expandedMap = 'body.wide .viewer, #delivery-map.wide, .mz-expanded:not([hidden])';
const focusable = 'button, a[href], input, select, textarea, summary, [tabindex]';

// Cesium keeps a hidden credits dialog mounted even when the map is interactive.
export function hasVisibleModal() {
  return [...document.querySelectorAll('dialog[open],[role="dialog"][aria-modal=true]:not(#mz-side)')]
    .some(node=>node.getClientRects().length && getComputedStyle(node).visibility==='visible');
}

function decorate(toggle) {
  toggle.classList.add('mz-map-expand');
  toggle.setAttribute('aria-label','展开地图');
  toggle.title='展开地图';
  toggle.innerHTML=icon('expand')+icon('restore');
}

export function installMapControls(area) {
  if (area==='hub') decorate(document.querySelector('#expand'));
  if (area==='dispatch') {
    // Keep the desk's own toggle and view state when changing map layers.
    const modes=document.querySelector('#map-mode');
    const control=document.querySelector('#air-wide');
    const heading=document.querySelector('#network-title');
    modes.querySelector('[data-map=geo]').textContent='地理地图';
    modes.setAttribute('role','group');
    modes.after(control);
    decorate(control);
    document.querySelector('#wide-map').hidden=true;
    heading.insertAdjacentHTML('beforebegin',icon('layers'));
  }
  document.addEventListener('keydown',event=>{
    if (event.defaultPrevented || event.isComposing ||
        !['Tab','Escape'].includes(event.key)) return;
    const map=document.querySelector(expandedMap);
    if (!map || hasVisibleModal()) return;
    const toggle=map.querySelector('.mz-map-expand');
    if (event.key==='Escape') {
      event.preventDefault();
      toggle.click();
      toggle.focus({preventScroll:true});
      return;
    }
    const items=[...map.querySelectorAll(focusable)].filter(item =>
      item.tabIndex>=0 && !item.matches(':disabled') && item.getClientRects().length && getComputedStyle(item).visibility==='visible');
    const start=items[0], end=items.at(-1);
    if (!map.contains(document.activeElement) || document.activeElement===(event.shiftKey?start:end)) {
      event.preventDefault();
      (event.shiftKey?end:start)?.focus({preventScroll:true});
    }
  });
}
