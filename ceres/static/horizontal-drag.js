// Mouse drag for horizontal strips. Touch and trackpad keep native scrolling.
function finishHorizontalDrag(row) {
  row.classList.remove('is-dragging');
  if (row.matches(BUILDING_ROSTER)) queueRosterVisibility(row);
}

function clearRosterReleaseFade(row) {
  row.querySelectorAll(':scope > [data-roster-leaving]').forEach(tile => tile.removeAttribute('data-roster-leaving'));
}

function fadeClippedLandingTiles(row, left, delta) {
  const right = left + row.clientWidth;
  let needsFadeBeforeMoving = false;
  for (const tile of row.querySelectorAll(ROSTER_TILES)) {
    const box = tile.getBoundingClientRect();
    const landingLeft = box.left - delta;
    const landingRight = box.right - delta;
    // A tile peeking in from the right stays visible at the landing position.
    const staysVisible = landingLeft >= left - .5 && landingLeft < right
      && (landingRight <= right + .5 || tile.classList.contains('slot-tile-cell'));
    const crossesViewport = Math.max(box.right, landingRight) > left && Math.min(box.left, landingLeft) < right;
    if (staysVisible || !crossesViewport || box.width <= 0) continue;
    const visibleNow = Math.min(box.right, right) - Math.max(box.left, left);
    const visibleAtLanding = Math.min(landingRight, right) - Math.max(landingLeft, left);
    if (visibleNow > 0 && visibleAtLanding <= visibleNow) needsFadeBeforeMoving = true;
    tile.setAttribute('data-roster-leaving', '');
  }
  // Fade a departing tile first when translation would clip it before the opacity transition can finish.
  return needsFadeBeforeMoving ? Number(getComputedStyle(row).getPropertyValue('--roster-release-fade-ms')) || 180 : 0;
}

function settleWorkerStrip(row, settling) {
  const start = row.scrollLeft;
  const max = row.scrollWidth - row.clientWidth;
  const padding = parseFloat(getComputedStyle(row).scrollPaddingInlineStart) || 0;
  const left = row.getBoundingClientRect().left + row.clientLeft;
  const edge = left + padding;
  const points = [0, max];
  for (const tile of row.children) {
    if (getComputedStyle(tile).scrollSnapAlign !== 'none') {
      points.push(Math.min(max, Math.max(0, start + tile.getBoundingClientRect().left - edge)));
    }
  }
  if (points.length <= 2 || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    finishHorizontalDrag(row);
    return;
  }
  const target = points.reduce((nearest, point) => Math.abs(point - start) < Math.abs(nearest - start) ? point : nearest);
  const fadeLead = row.matches(BUILDING_ROSTER) ? fadeClippedLandingTiles(row, left, target - start) : 0;
  if (!fadeLead && Math.abs(target - start) < 1) {
    finishHorizontalDrag(row);
    return;
  }
  let began = null;
  const frame = now => {
    began ??= now + fadeLead;
    if (now < began && row.isConnected) {
      settling.set(row, requestAnimationFrame(frame));
      return;
    }
    const elapsed = Math.min(1, Math.max(0, (now - began) / 240));
    row.scrollLeft = start + (target - start) * (1 - (1 - elapsed) ** 2);
    if (elapsed < 1 && row.isConnected) settling.set(row, requestAnimationFrame(frame));
    else {
      settling.delete(row);
      finishHorizontalDrag(row);
    }
  };
  settling.set(row, requestAnimationFrame(frame));
}

export function bindHorizontalDrag(selector) {
  if (typeof document === 'undefined') return;
  let activeDrag = null;
  const suppressClick = new WeakSet();
  const settling = new WeakMap();
  const dragRow = target => target?.closest?.(selector);
  document.addEventListener('pointerdown', event => {
    const row = dragRow(event.target);
    if (!row || row.scrollWidth <= row.clientWidth || event.pointerType !== 'mouse' || !event.isPrimary || event.button !== 0) return;
    if (row.matches(BUILDING_ROSTER)) clearRosterReleaseFade(row);
    const frame = settling.get(row);
    if (frame !== undefined) {
      cancelAnimationFrame(frame);
      settling.delete(row);
      finishHorizontalDrag(row);
    }
    // Let the browser handle its own scrollbar instead of capturing the thumb drag.
    if (event.target === row && event.clientY >= row.getBoundingClientRect().top + row.clientTop + row.clientHeight) return;
    activeDrag = { row, id: event.pointerId, x: event.clientX, scroll: row.scrollLeft, dragging: false };
  }, true);
  document.addEventListener('pointermove', event => {
    const drag = activeDrag;
    if (!drag || drag.id !== event.pointerId) return;
    const dx = event.clientX - drag.x;
    if (!drag.dragging && Math.abs(dx) > 5) {
      drag.dragging = true;
      drag.row.classList.add('is-dragging');
      drag.row.setPointerCapture?.(event.pointerId);
    }
    if (drag.dragging) {
      drag.row.scrollLeft = drag.scroll - dx;
      event.preventDefault();
    }
  }, true);
  const endDrag = event => {
    if (!activeDrag || activeDrag.id !== event.pointerId) return;
    if (activeDrag.dragging) {
      const row = activeDrag.row;
      if (event.type === 'pointerup' && row.matches('.slot-editor .slot-grid')) settleWorkerStrip(row, settling);
      else finishHorizontalDrag(row);
      suppressClick.add(row);
      setTimeout(() => suppressClick.delete(row), 0);
    }
    activeDrag = null;
  };
  document.addEventListener('pointerup', endDrag, true);
  document.addEventListener('pointercancel', endDrag, true);
  document.addEventListener('click', event => {
    const row = dragRow(event.target);
    if (row && suppressClick.has(row)) {
      suppressClick.delete(row);
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);
  document.addEventListener('dragstart', event => {
    if (dragRow(event.target)) event.preventDefault();
  }, true);
}

const BUILDING_ROSTER = '.slot-editor.uses-building-roster .slot-group[data-group-id="worker"] > .slot-grid';
const ROSTER_TILES = ':scope > :is(.slot-tile-cell, .asset-slot, .eos-permanent-frame[data-reveal-group="power"])';
const pendingRosters = new Set();
const rosterScrollTimers = new WeakMap();
let rosterFrame = null;

function padRosterEnd(grid, slots) {
  const first = slots[0]?.box;
  const last = slots.at(-1)?.box;
  if (!first || !last) return;
  const start = parseFloat(getComputedStyle(grid).scrollPaddingInlineStart) || 0;
  const available = grid.clientWidth - 2 * start;
  const end = slots.find(({ box }) => last.right - box.left <= available + .5)?.box;
  // Keep the final page aligned to a tile boundary even when spare width shows a preview.
  const pad = end && first !== end ? Math.max(start, grid.clientWidth - start - (last.right - end.left)) : start;
  const value = `${pad}px`;
  if (grid.style.getPropertyValue('--roster-end-padding') !== value) grid.style.setProperty('--roster-end-padding', value);
}

function updateRosterVisibility(grid) {
  const left = grid.getBoundingClientRect().left + grid.clientLeft;
  const right = left + grid.clientWidth;
  const fullyVisible = new Set();
  let moreLeft = false;
  let moreRight = false;
  const slots = [...grid.querySelectorAll(ROSTER_TILES)].map(cell => {
    const box = cell.getBoundingClientRect();
    const fits = box.width > 0 && box.left >= left - .5 && box.right <= right + .5;
    moreLeft ||= box.width > 0 && box.left < left - 1;
    moreRight ||= box.width > 0 && box.right > right + 1;
    if (fits) {
      if (cell.dataset.rosterWorker) fullyVisible.add(cell.dataset.rosterWorker);
    }
    const visibleWidth = Math.max(0, Math.min(box.right, right) - Math.max(box.left, left));
    const preview = !fits && cell.classList.contains('slot-tile-cell') && box.left >= left - .5 && box.left < right;
    return { cell, box, fits, preview, coverage: box.width > 0 ? visibleWidth / box.width : 0 };
  });
  const moving = grid.matches('.is-dragging, [data-roster-scrolling]');
  if (!moving) padRosterEnd(grid, slots.filter(({ box }) => box.width > 0));
  const nav = grid.nextElementSibling;
  const tile = nav?.classList.contains('slot-roster-nav')
    ? grid.querySelector(':scope > .slot-tile-cell > .slot-tile')?.getBoundingClientRect() : null;
  if (tile?.height && grid.clientWidth) {
    const group = grid.parentElement.getBoundingClientRect();
    nav.style.left = `${left - group.left}px`;
    nav.style.width = `${grid.clientWidth}px`;
    nav.style.top = `${tile.top + tile.height / 2 - group.top}px`;
    for (const button of nav.children) {
      const shown = button.dataset.rosterScroll === 'left' ? moreLeft : moreRight;
      if (!shown && document.activeElement === button) grid.focus({ preventScroll: true });
      button.hidden = !shown;
    }
  }

  for (const { cell, fits, preview, coverage } of slots) {
    const clipped = !fits;
    if (clipped && coverage > 0) cell.style.setProperty('--roster-slot-opacity', coverage.toFixed(3));
    else cell.style.removeProperty('--roster-slot-opacity');
    cell.toggleAttribute('data-roster-clipped', clipped);
    cell.toggleAttribute('data-roster-preview', preview);
    cell.inert = clipped;
    const chain = cell.querySelector(':scope > .slot-kin-chain');
    chain?.toggleAttribute('data-roster-pair-hidden', !fits || !fullyVisible.has(chain.dataset.kinForeman));
  }
  if (!moving) clearRosterReleaseFade(grid);
}

function queueRosterVisibility(grid) {
  pendingRosters.add(grid);
  if (rosterFrame !== null) return;
  rosterFrame = requestAnimationFrame(() => {
    rosterFrame = null;
    for (const roster of pendingRosters) {
      if (roster.isConnected) updateRosterVisibility(roster);
    }
    pendingRosters.clear();
  });
}

export function refreshBuildingRosters(root) {
  root.querySelectorAll(BUILDING_ROSTER).forEach(queueRosterVisibility);
}

function scheduleRosterScrollEnd(grid) {
  clearTimeout(rosterScrollTimers.get(grid));
  rosterScrollTimers.set(grid, setTimeout(() => finishRosterScroll(grid), 120));
}

function finishRosterScroll(grid) {
  clearTimeout(rosterScrollTimers.get(grid));
  rosterScrollTimers.delete(grid);
  grid.removeAttribute('data-roster-scrolling');
  grid.removeAttribute('data-roster-arrow-scroll');
  queueRosterVisibility(grid);
}

export function bindBuildingRosterVisibility() {
  if (typeof document === 'undefined') return;
  document.addEventListener('scroll', event => {
    const grid = event.target;
    if (!grid.matches?.(BUILDING_ROSTER)) return;
    grid.setAttribute('data-roster-scrolling', '');
    queueRosterVisibility(grid);
    // A held native thumb can pause between scroll events. Only a completed
    // gesture should switch the left edge from its drag fade to settled clipping.
    if ('onscrollend' in grid) clearTimeout(rosterScrollTimers.get(grid));
    else scheduleRosterScrollEnd(grid);
  }, { capture: true, passive: true });
  document.addEventListener('scrollend', event => {
    const grid = event.target;
    if (grid.matches?.(BUILDING_ROSTER)) finishRosterScroll(grid);
  }, { capture: true, passive: true });
  document.addEventListener('click', event => {
    const button = event.target.closest?.('[data-roster-scroll]');
    const grid = button?.parentElement.previousElementSibling;
    if (!grid?.matches(BUILDING_ROSTER) || button.hidden) return;
    clearRosterReleaseFade(grid);
    const [first, second] = grid.querySelectorAll(':scope > .slot-tile-cell');
    if (!first) return;
    const step = second
      ? second.getBoundingClientRect().left - first.getBoundingClientRect().left
      : first.getBoundingClientRect().width;
    const direction = button.dataset.rosterScroll === 'left' ? -1 : 1;
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!reducedMotion) {
      grid.setAttribute('data-roster-arrow-scroll', '');
      scheduleRosterScrollEnd(grid);
    }
    grid.scrollBy({ left: Math.abs(step) * direction, behavior: reducedMotion ? 'instant' : 'smooth' });
  });
  window.addEventListener('resize', () => refreshBuildingRosters(document));
}
