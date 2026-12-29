from pathlib import Path

from .vm_context import run_in_module_context


def test_building_worker_portraits_defer_until_their_roster_tiles_approach():
    entry = Path(__file__).parents[2] / "ceres/static/eos.js"
    run_in_module_context(r"""
      const visibleTile = {getBoundingClientRect: () => ({left: 20, right: 80, width: 60})};
      const hiddenTile = {getBoundingClientRect: () => ({left: 180, right: 240, width: 60})};
      const image = tile => ({dataset: {}, closest: () => tile});
      const visible = image(visibleTile);
      const hidden = image(hiddenTile);
      const roster = {clientWidth: 100, clientLeft: 0, contains: () => true,
        getBoundingClientRect: () => ({left: 0})};
      const frame = {
        querySelector: () => roster,
        querySelectorAll: () => [visible, hidden],
      };
      let observer;
      globalThis.IntersectionObserver = class {
        constructor(callback) { this.callback = callback; this.targets = new Set(); observer = this; }
        observe(tile) { this.targets.add(tile); }
        unobserve(tile) { this.targets.delete(tile); }
        disconnect() { this.targets.clear(); }
      };
      const session = {uid: 'plot', isOpen: true, generation: 1, artRevision: 0, mountedFrame: frame};
      sessions.set(session.uid, session);
      hooks = {generation: () => 1};
      let queued = [];
      prepareWorkers = (_session, portraits) => queued.push(...portraits);
      const initial = visibleWorkerPortraits(session, frame);
      if (initial.length !== 1 || initial[0] !== visible || !observer.targets.has(hiddenTile)) {
        throw Error('A clipped worker portrait was queued during initial reveal');
      }
      observer.callback([{target: hiddenTile, isIntersecting: false}]);
      if (queued.length) throw Error('An off-screen tile triggered a decode');
      observer.callback([{target: hiddenTile, isIntersecting: true}]);
      if (queued.length !== 1 || queued[0] !== hidden || observer.targets.size) {
        throw Error('The portrait did not queue once its tile approached the roster');
      }
    """, entry=entry)
