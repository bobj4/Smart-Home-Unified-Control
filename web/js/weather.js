/**
 * Settings > Integrations > Ecowitt, Ambient Weather, WeatherFlow Tempest
 * (backend/app/weather_home.py), admins: how to point the station at this
 * server, the stations heard on the home network (Add: a name and units),
 * and those added (units, Remove). Each shows as sensor cards: the station
 * and each of its other sensors (indoor, channels, soil, leak, air).
 */

const WEATHER_BRANDS = {
  ecowitt: {
    name: 'Ecowitt',
    setup: (where, port, path) => `In the Ecowitt or WS View Plus app (or the gateway's own web page): Weather Services › Customized: Enable, Protocol type Ecowitt, Server IP ${where}, Path ${path}, Port ${port}, Upload interval 16–60 seconds. Save.`,
  },
  ambient_weather: {
    name: 'Ambient Weather',
    setup: (where, port, path) => `In the awnet app: your station › Customized: Enable, Protocol type Ambient Weather, Server IP ${where}, Path ${path}?, Port ${port}, Upload interval 16–60 seconds. Save.`,
  },
  tempest: {
    name: 'WeatherFlow Tempest',
    setup: (where, port) => `Nothing to set in the Tempest app: its hub broadcasts on your network (UDP port ${port}), and this server listens while this integration is on. The hub and this server must be on the same network.`,
  },
};

class WeatherPanel {
  constructor(app, brand) {
    this.app = app;
    this.brand = brand;
  }

  async render(container) {
    this.box = el('div', { className: 'subpanel', testid: `weather-${this.brand}` });
    container.append(this.box);
    await this.load();
  }

  async load() {
    let info = null;
    try {
      info = await this.app.api.getWeather(this.app.home.id, this.brand);
    } catch (error) {
      // At another site with its server not connected.
    }
    this.draw(info);
  }

  unitsChoice(testid, value) {
    return el('select', { testid, 'aria-label': 'Units' }, [
      el('option', { value: 'imperial', text: '°F, mph, in', selected: value !== 'metric' }),
      el('option', { value: 'metric', text: '°C, km/h, mm', selected: value === 'metric' }),
    ]);
  }

  /** Shows the new list (each call returns it). */
  act(call, message) {
    this.app.run(async () => {
      const info = await call();
      this.app.status.success(message);
      this.draw(info);
    });
  }

  station(info, station) {
    const units = this.unitsChoice('weather-station-units', station.units);
    units.addEventListener('change', () => this.act(
      () => this.app.api.setWeatherUnits(this.app.home.id, this.brand, station.id, units.value),
      `${station.name}: units changed (at its next report).`,
    ));
    const when = station.last_updated ? new Date(station.last_updated).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : null;
    return el('li', { className: 'row', testid: 'weather-station' }, [
      el('strong', { text: station.name }),
      el('span', { className: station.online ? 'muted' : 'warning', text: [station.model, station.online ? (when ? `heard ${when}` : 'waiting for its first report') : 'not heard for 10 minutes'].filter(Boolean).join(' · ') }),
      units,
      el('button', {
        type: 'button', className: 'ghost', testid: 'weather-station-remove', text: 'Remove',
        onclick: () => this.act(() => this.app.api.removeWeatherStation(this.app.home.id, this.brand, station.id), `${station.name} removed, with its sensors' cards.`),
      }),
    ]);
  }

  heard(found) {
    const name = el('input', { type: 'text', testid: 'weather-heard-name', maxlength: '60', value: 'Weather station', 'aria-label': 'Name' });
    const units = this.unitsChoice('weather-heard-units', 'imperial');
    return el('li', { className: 'row', testid: 'weather-heard' }, [
      el('span', { text: `${found.model || 'Station'} at ${found.address} (…${found.key.slice(-6)})` }),
      el('span', { className: 'muted', text: found.sensors.join(', ') }),
      name, units,
      el('button', {
        type: 'button', testid: 'weather-heard-add', text: 'Add',
        onclick: () => this.act(
          () => this.app.api.addWeatherStation(this.app.home.id, this.brand, { key: found.key, name: name.value.trim() || 'Weather station', units: units.value }),
          `${name.value.trim() || 'Weather station'} added: its cards show at its next report.`,
        ),
      }),
    ]);
  }

  draw(info) {
    const brand = WEATHER_BRANDS[this.brand];
    if (!info) {
      this.box.replaceChildren(el('h3', { text: brand.name }), el('p', { className: 'muted', text: 'Not available here.' }));
      return;
    }
    const where = info.address || 'this server\'s address on your network';
    const listening = info.listening || {};
    this.box.replaceChildren(
      el('h3', { text: brand.name }),
      el('p', { className: 'muted', testid: 'weather-setup', text: brand.setup(where, info.port, info.path) }),
      listening.problem ? el('p', { className: 'warning', testid: 'weather-problem', text: `This server ${listening.problem}. See docs/WEATHER.md.` }) : '',
      info.stations.length ? el('ul', { className: 'plain-list', testid: 'weather-stations' }, info.stations.map((s) => this.station(info, s))) : '',
      el('h4', { text: 'Heard on your network' }),
      info.heard.length
        ? el('ul', { className: 'plain-list', testid: 'weather-heard-list' }, info.heard.map((h) => this.heard(h)))
        : el('p', { className: 'muted', testid: 'weather-none-heard', text: 'No new station heard in the last 10 minutes. Once it is set up as above, it shows here within a minute or two: press Look again.' }),
      el('button', { type: 'button', className: 'secondary', testid: 'weather-look-again', text: 'Look again', onclick: () => this.app.run(() => this.load()) }),
    );
  }
}

window.WeatherPanel = WeatherPanel;
