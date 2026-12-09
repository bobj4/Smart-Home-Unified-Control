/**
 * A speaker's card (Sonos, backend/app/speaker.py): what it plays, Play or
 * Pause, the volume, and Announce (a chime, then the words; what was
 * playing comes back after).
 */

function speakerExtras(view, device, state) {
  const off = !device.controllable;
  const playing = Boolean(state.playing);
  const volume = el('input', {
    type: 'range', min: '0', max: '100', step: '1', testid: 'speaker-volume',
    value: String(state.volume ?? 20), 'aria-label': `${device.name} volume`, disabled: off,
  });
  volume.addEventListener('change', () => view.command(device, 'set_volume', { volume: Number.parseInt(volume.value, 10) }));
  const shown = el('span', { className: 'muted', testid: 'speaker-volume-value', text: `${volume.value}%` });
  whileSliding(volume, (value) => { shown.textContent = `${value}%`; }); // follows the slider
  const words = el('input', { type: 'text', testid: 'speaker-words', maxlength: '300', placeholder: 'Say something', 'aria-label': `What ${device.name} says` });
  const form = el('form', { className: 'row speaker-announce' }, [
    words,
    el('button', { type: 'submit', className: 'secondary', testid: 'speaker-announce', text: 'Announce', disabled: off }),
  ]);
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    view.command(device, 'announce', { text: words.value.trim() });
    words.value = '';
  });
  return [
    state.title ? el('p', { className: 'muted', testid: 'speaker-title', text: state.title }) : '',
    el('div', { className: 'row' }, [
      el('button', {
        type: 'button', className: `toggle${playing ? ' on' : ''}`, testid: 'speaker-play',
        'aria-pressed': String(playing), disabled: off, text: playing ? 'Pause' : 'Play',
        onclick: () => view.command(device, playing ? 'pause' : 'play'),
      }),
      volume,
      shown,
    ]),
    form,
  ];
}

window.speakerExtras = speakerExtras;
