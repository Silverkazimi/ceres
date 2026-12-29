// The worker grid has one scroll maintainer. Measure real rows, since card heights
// and the column count can vary.
const WORKER_LIST = '.inline-picker[data-picker-group="worker"] > .candidate-list';
let gridBinding = null;

export function bindWorkerPickerScroll(scope, loadMore) {
  const list = scope?.matches?.(WORKER_LIST) ? scope : scope?.querySelector(WORKER_LIST);
  if (!list) return;
  if (gridBinding?.list === list) {
    gridBinding.refresh();
    return;
  }
  gridBinding?.close();
  const picker = list.parentElement;
  const plot = picker.closest('.slot-editor, .mobile-plot-sheet');
  const findRoster = () => plot?.querySelector('.slot-group[data-group-id="worker"] > .slot-grid');
  const alignChanges = () => {
    const changes = plot?.querySelector('.editor-picker-change-row');
    const roster = findRoster();
    if (!changes || !roster) return;
    const { left, right } = roster.getBoundingClientRect();
    const first = Array.from(roster.querySelectorAll('.slot-tile-cell > [data-group-id="worker"]'))
      .map(tile => tile.getBoundingClientRect())
      .find(rect => rect.width && rect.left >= left - 1 && rect.right <= right + 1);
    if (!first) return;
    const inset = Math.max(0, first.left - changes.getBoundingClientRect().left);
    changes.style.setProperty('--picker-change-inset', `${inset}px`);
  };
  const viewport = window.visualViewport;
  const events = new AbortController();
  let frame = 0;
  let wheelAt = -Infinity;
  let wheelDirection = 0;
  const padding = () => parseFloat(getComputedStyle(list).paddingTop) || 0;
  const measure = () => {
    const top = list.getBoundingClientRect().top + list.clientTop;
    const rows = [];
    for (const card of list.querySelectorAll(':scope > [data-candidate-index]:not(.is-collapsing)')) {
      const { top: y, bottom } = card.getBoundingClientRect();
      const start = y - top + list.scrollTop;
      const end = bottom - top + list.scrollTop;
      const last = rows.at(-1);
      if (last && Math.abs(start - last.start) < 1) last.end = Math.max(last.end, end);
      else rows.push({ start, end });
    }
    return rows;
  };
  const refresh = () => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (!list.isConnected) { close(); return; }
      const bottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight;
      alignChanges();
      const chrome = picker.offsetHeight - picker.clientHeight;
      const available = Math.max(72, Math.floor(bottom - list.getBoundingClientRect().top - chrome));
      const height = `${available}px`;
      if (list.style.getPropertyValue('--picker-grid-height') !== height) list.style.setProperty('--picker-grid-height', height);
      const rows = measure();
      const edge = list.scrollTop + list.clientHeight;
      const last = rows.at(-1);
      if (list.clientHeight > 0 && (!last || last.end - edge < last.end - last.start)) loadMore(list);
    });
  };
  const observer = new ResizeObserver(refresh);
  const close = () => {
    cancelAnimationFrame(frame);
    observer.disconnect();
    events.abort();
    if (gridBinding?.list === list) gridBinding = null;
  };
  gridBinding = { list, refresh, close };
  const options = { signal: events.signal, passive: true };
  observer.observe(picker);
  const roster = findRoster();
  if (roster) observer.observe(roster);
  viewport?.addEventListener('resize', refresh, options);
  window.addEventListener('resize', refresh, options);
  window.addEventListener('scroll', refresh, { ...options, capture: true });
  list.addEventListener('wheel', event => {
    if (!event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY) || event.ctrlKey) return;
    const rows = measure();
    const inset = padding();
    const first = rows.findIndex(row => row.start >= list.scrollTop + inset - 2);
    if (first < 0 || !rows.length || rows[first].end - rows[first].start + inset > list.clientHeight) return;
    const direction = Math.sign(event.deltaY);
    event.preventDefault();
    const elapsed = event.timeStamp - wheelAt;
    wheelAt = event.timeStamp;
    if (wheelDirection === direction && elapsed < 125) return;
    wheelDirection = direction;
    const pageRows = rows.slice(first).filter(row => row.end <= rows[first].start - inset + list.clientHeight + 1).length;
    // At the last page, use how many rows would fit above so one upward
    // step still reveals a full screen of cards.
    const towardTop = rows.slice(0, first).filter(row => rows[first].start - row.start <= list.clientHeight - inset).length;
    const count = direction > 0 ? Math.max(pageRows, 1) : Math.max(towardTop, 1);
    const target = rows[Math.max(0, Math.min(first + direction * count, rows.length - 1))].start - inset;
    list.scrollTo({ top: target, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  }, { signal: events.signal, passive: false });
  refresh();
}
