// A stand-in for the production server inside the vm sandbox (vm_context.py): the player is logged in, changes are kept in memory, and one page holds the right to sign.
// `__atlas.down = true` makes it unreachable; `__atlas.put(id, data)` is another device; `__atlas.real = true` switches the stand-in off.
if (typeof atlasRequest === 'function' && !globalThis.__realAtlas) {
  const atlas = globalThis.__atlas = {
    down: false, account: '', gone: new Set(), changes: new Map(), rights: new Map(), seq: 0, revision: 0, calls: [],
    view() {
      return { changes: [...this.changes.values()], signing: [...this.rights.values()].map(right => ({ items: right.items, page: right.page, state: right.state, since: 0, tx_id: right.tx || null, lost: false })) };
    },
    put(id, data) {
      this.revision += 1;
      if (data === null) this.changes.delete(id);
      else { const known = this.changes.get(id); this.changes.set(id, { id, version: ++this.seq, created_at: known?.created_at ?? this.seq, updated_at: this.seq, data }); }
      adoptChanges(JSON.parse(JSON.stringify(this.view())), `"t:${this.revision}:${this.revision}"`, changesStore.account);
      announceChanges();
    },
    handle(path, body) {
      if (path === '/api/me/changes' && body) {
        for (const op of body.ops) {
          const known = this.changes.get(op.id);
          if (known && known.version !== op.version || !known && op.type === 'set' && (op.version || this.gone.has(op.id) && /^[cogp]:/.test(op.id))) return [409, { code: 'stale', change_id: op.id, current: this.view() }];
        }
        for (const op of body.ops) {
          const known = this.changes.get(op.id);
          if (op.type === 'remove') { this.changes.delete(op.id); this.gone.add(op.id); }
          else if (op.type === 'set') this.changes.set(op.id, { id: op.id, version: ++this.seq, created_at: known?.created_at ?? this.seq, updated_at: this.seq, data: op.data });
        }
      } else if (path === '/api/me/signing') {
        const right = this.rights.get(body.right);
        if (body.action === 'ask') {
          const taken = body.items.find(item => [...this.rights.values()].some(other => other.items.some(held => held.id === item.id)));
          if (taken) return [409, { code: 'signing', change_id: taken.id, current: this.view() }];
          const gone = body.items.find(item => this.changes.get(item.id)?.version !== item.version);
          if (gone) return [409, { code: 'removed', change_id: gone.id, current: this.view() }];
          this.rights.set(body.right, { items: body.items, page: body.page, final: body.final !== false, state: 'open' });
        } else if (body.action === 'send') { if (!right) return [409, { code: 'taken_back' }]; Object.assign(right, { state: 'sending', tx: body.tx_id }); }
        else if (body.action === 'finish' && right) {
          if (body.outcome === 'placed' && right.final) for (const item of right.items) if (!item.stays && this.changes.get(item.id)?.version === item.version) { this.changes.delete(item.id); this.gone.add(item.id); }
          this.rights.delete(body.right);
        }
      }
      return [200, this.view()];
    },
  };
  atlasRequest = async (_account, path, method, body) => {
    atlas.calls.push([path, body]);
    if (atlas.down) throw new Error('Atlas is away');
    if (body) atlas.revision += 1;
    const [status, view] = atlas.handle(path, body && JSON.parse(JSON.stringify(body)));
    return { status, tag: `"t:${atlas.revision}:${atlas.revision}"`, body: JSON.parse(JSON.stringify(view)) };
  };
  const loggedIn = String(changesStore.account || (typeof loginAccount === 'function' && loginAccount()) || 'alice').toLowerCase();
  Object.defineProperty(changesStore, 'account', { get: () => atlas.account || (typeof CURRENT_PLAYER === 'string' && CURRENT_PLAYER.toLowerCase()) || loggedIn, set() {} });
  Object.assign(changesStore, { loaded: true, generation: 't', at: [0, 0] });
  openChangesAccount = () => {};
  changesReady = () => true;
  stagingBlocked = account => (atlas.down || changesStore.away ? 'away' : '');
}
// Waits until everything this page staged has reached the stand-in.
globalThis.__saved = async () => { for (let turn = 0; turn < 50 && (typeof changesStore === 'undefined' || turn < 3 || changesStore.queue.size || changesStore.flight); turn += 1) await new Promise(resolve => queueMicrotask(resolve)); };
