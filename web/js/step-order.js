/**
 * Putting a scene's or schedule's steps in order: drag a step by its handle
 * (mouse, finger or pen), use the arrow keys on the handle, or press ▲ / ▼.
 * Steps run top to bottom (flashing lights still start last).
 */

/** Move a row one place (by -1 or 1) among its siblings. */
function moveRow(row, by) {
  const list = row.parentElement;
  if (!list) return;
  const rows = [...list.children];
  const to = rows.indexOf(row) + by;
  if (to < 0 || to >= rows.length) return;
  list.insertBefore(row, by < 0 ? rows[to] : rows[to].nextSibling);
}

/** The handle and the ▲ ▼ buttons for one step row. */
function stepMover(row) {
  const handle = el('button', {
    type: 'button', className: 'ghost step-handle', testid: 'step-drag', text: '⠿',
    'aria-label': 'Drag to move this step, or use the up and down arrow keys',
  });
  handle.addEventListener('keydown', (event) => {
    const by = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!by) return;
    event.preventDefault();
    moveRow(row, by);
    handle.focus();
  });
  handle.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    row.classList.add('dragging');
    const follow = (move) => {
      const list = row.parentElement;
      if (!list) return;
      // Before the first row whose middle is below the pointer.
      const next = [...list.children].filter((r) => r !== row).find((r) => {
        const box = r.getBoundingClientRect();
        return move.clientY < box.top + box.height / 2;
      }) || null;
      if (next !== row.nextSibling) list.insertBefore(row, next);
    };
    // On the page, not the handle: moving the row in the page drops a
    // pointer capture, and the pointer leaves the handle anyway.
    const end = () => {
      row.classList.remove('dragging');
      document.removeEventListener('pointermove', follow);
      document.removeEventListener('pointerup', end);
      document.removeEventListener('pointercancel', end);
    };
    document.addEventListener('pointermove', follow);
    document.addEventListener('pointerup', end);
    document.addEventListener('pointercancel', end);
  });
  const arrow = (by, text, testid, label) => el('button', {
    type: 'button', className: 'ghost step-arrow', testid, text, 'aria-label': label, onclick: () => moveRow(row, by),
  });
  return {
    handle,
    arrows: [arrow(-1, '▲', 'step-up', 'Move this step up'), arrow(1, '▼', 'step-down', 'Move this step down')],
  };
}

window.stepMover = stepMover;
