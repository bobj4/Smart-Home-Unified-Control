/**
 * The Energy window (Devices page, "⚡ … W"): power now and use today from
 * plugs that measure it (Kasa), and water heaters' use today (Rheem). The
 * button shows only while some device reports power.
 */

function energyRows(devices) {
  const measured = devices.filter((d) => d.state && typeof d.state.power_w === 'number');
  // Meters (a Shelly EM, say) may measure the plugs too: listed apart, not added in.
  const plugs = measured.filter((d) => d.type !== 'sensor');
  const meters = measured.filter((d) => d.type === 'sensor');
  const heaters = devices.filter((d) => d.type === 'water_heater' && d.state && typeof d.state.energy_today === 'number');
  return { plugs, meters, heaters, total: plugs.reduce((sum, d) => sum + (d.online === false ? 0 : d.state.power_w), 0) };
}

/** "1234 W · 5.20 kWh today" (a meter's card, and the Energy window). */
function powerText(state) {
  return `${state.power_w.toFixed(1)} W${typeof state.today_kwh === 'number' ? ` · ${state.today_kwh.toFixed(2)} kWh today` : ''}`;
}

function energyButton(view, devices) {
  const { plugs, meters, total: plugTotal } = energyRows(devices);
  if (!plugs.length && !meters.length) return null;
  // With meters only (a whole-home meter, say): theirs.
  const total = plugs.length ? plugTotal : meters.reduce((sum, d) => sum + (d.online === false ? 0 : d.state.power_w), 0);
  return el('button', {
    type: 'button', className: 'secondary', testid: 'energy-open', text: `⚡ ${Math.round(total)} W now`,
    'aria-label': `Energy: ${Math.round(total)} watts now`, onclick: () => openEnergy(view, devices),
  });
}

function openEnergy(view, devices) {
  const { plugs, meters, heaters, total } = energyRows(devices);
  const overlay = el('div', { className: 'overlay', testid: 'energy-overlay' });
  const close = () => overlay.remove();
  overlay.addEventListener('click', (e) => { if (e.target === overlay) close(); });
  const line = (name, value, testid) => el('div', { className: 'info-line', testid }, [el('dt', { text: name }), el('dd', { text: value })]);
  const today = plugs.reduce((sum, d) => sum + (d.state.today_kwh || 0), 0);
  overlay.append(el('div', { className: 'remote info-panel', role: 'dialog', 'aria-label': 'Energy' }, [
    el('div', { className: 'remote-head' }, [
      el('h2', { text: 'Energy' }),
      el('button', { type: 'button', className: 'ghost', testid: 'energy-close', text: '✕', 'aria-label': 'Close', onclick: close }),
    ]),
    el('dl', {}, [
      line('Now (plugs that measure)', `${total.toFixed(1)} W`, 'energy-total'),
      line('Today', `${today.toFixed(2)} kWh`, 'energy-today'),
    ]),
    meters.length ? el('h3', { text: 'Meters' }) : '',
    meters.length ? el('dl', {}, meters.map((d) => line(d.name, d.online === false ? 'offline' : powerText(d.state), 'energy-meter'))) : '',
    plugs.length ? el('h3', { text: 'Plugs' }) : '',
    el('dl', {}, plugs.sort((a, b) => b.state.power_w - a.state.power_w).map((d) => line(
      d.name, d.online === false ? 'offline' : powerText(d.state), 'energy-plug',
    ))),
    heaters.length ? el('h3', { text: 'Water heaters' }) : '',
    heaters.length ? el('dl', {}, heaters.map((d) => line(d.name, `${d.state.energy_today} ${(d.state.energy_unit || 'kWh').toLowerCase().replace('kwh', 'kWh').replace('kbtu', 'kBTU')} today`, 'energy-heater'))) : '',
  ]));
  document.addEventListener('keydown', function escape(e) {
    if (e.key === 'Escape') { close(); document.removeEventListener('keydown', escape); }
  });
  document.body.append(overlay);
}

window.energyButton = energyButton;
