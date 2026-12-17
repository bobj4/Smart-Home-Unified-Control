/**
 * More of the API client (api.js stays under 300 lines): Schedules and
 * Scenes (automation.py; guests allowed to run scenes use the guest
 * routes), and alerts (alerts.py: the home's settings, my choices, this
 * browser's notifications, and the bell's list).
 */

Object.assign(SmartHomeAPI.prototype, {
  getAutomation(homeId) {
    return this.get(`/homes/${enc(homeId)}/automation`);
  },
  saveScene(homeId, id, body) {
    return id ? this.put(`/homes/${enc(homeId)}/automation/scenes/${enc(id)}`, body) : this.post(`/homes/${enc(homeId)}/automation/scenes`, body);
  },
  deleteScene(homeId, id) {
    return this.del(`/homes/${enc(homeId)}/automation/scenes/${enc(id)}`);
  },
  runScene(homeId, id) {
    return this.post(this.guest ? `/homes/${enc(homeId)}/guest/scenes/${enc(id)}/run` : `/homes/${enc(homeId)}/automation/scenes/${enc(id)}/run`);
  },
  getInputs(homeId) {
    return this.get(`/homes/${enc(homeId)}/inputs`);
  },
  setInputSettings(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/inputs/settings`, body);
  },
  addInput(homeId, body) {
    return this.post(`/homes/${enc(homeId)}/inputs`, body);
  },
  changeInput(homeId, id, body) {
    return this.put(`/homes/${enc(homeId)}/inputs/${enc(id)}`, body);
  },
  deleteInput(homeId, id) {
    return this.del(`/homes/${enc(homeId)}/inputs/${enc(id)}`);
  },
  testInput(homeId, id, triggered) {
    return this.post(`/homes/${enc(homeId)}/inputs/${enc(id)}/test`, { triggered });
  },
  newInputUrl(homeId, id) {
    return this.post(`/homes/${enc(homeId)}/inputs/${enc(id)}/new-url`);
  },
  getNest(homeId) {
    return this.get(`/homes/${enc(homeId)}/integrations/google_nest/account`);
  },
  startNest(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/integrations/google_nest/account`, body);
  },
  finishNest(homeId, address) {
    return this.post(`/homes/${enc(homeId)}/integrations/google_nest/finish`, { address });
  },
  syncNest(homeId) {
    return this.post(`/homes/${enc(homeId)}/integrations/google_nest/sync`);
  },
  disconnectNest(homeId) {
    return this.del(`/homes/${enc(homeId)}/integrations/google_nest/account`);
  },
  getDevicePages(homeId) {
    return this.get(`/homes/${enc(homeId)}/device-pages`);
  },
  setDevicePages(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/device-pages`, body);
  },
  resetScene(homeId, id) {
    return this.post(this.guest ? `/homes/${enc(homeId)}/guest/scenes/${enc(id)}/reset` : `/homes/${enc(homeId)}/automation/scenes/${enc(id)}/reset`);
  },
  stopSceneFlashing(homeId, id) {
    return this.post(this.guest ? `/homes/${enc(homeId)}/guest/scenes/${enc(id)}/stop-flashing` : `/homes/${enc(homeId)}/automation/scenes/${enc(id)}/stop-flashing`);
  },
  getHueScenes(homeId) {
    return this.get(`/homes/${enc(homeId)}/integrations/hue/scenes`);
  },
  getGuestScenes(homeId) {
    return this.get(`/homes/${enc(homeId)}/guest/scenes`);
  },
  saveSchedule(homeId, id, body) {
    return id ? this.put(`/homes/${enc(homeId)}/automation/schedules/${enc(id)}`, body) : this.post(`/homes/${enc(homeId)}/automation/schedules`, body);
  },
  deleteSchedule(homeId, id) {
    return this.del(`/homes/${enc(homeId)}/automation/schedules/${enc(id)}`);
  },
  runSchedule(homeId, id) {
    return this.post(`/homes/${enc(homeId)}/automation/schedules/${enc(id)}/run`);
  },
  setAutomationSettings(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/automation/settings`, body);
  },
  getAlerts(homeId) {
    return this.get(`/homes/${enc(homeId)}/alerts`);
  },
  setAlertSettings(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/alerts/settings`, body);
  },
  setMyAlerts(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/alerts/mine`, body);
  },
  testAlert(homeId) {
    return this.post(`/homes/${enc(homeId)}/alerts/test`);
  },
  getPushKey() {
    return this.get('/account/push/key');
  },
  addPushDevice(body) {
    return this.post('/account/push', body);
  },
  removePushDevice(endpoint) {
    return this.post('/account/push/remove', { endpoint });
  },
  getAlertFeed(homeId) {
    return this.get(`/homes/${enc(homeId)}/alerts/feed`);
  },
  markAlertsSeen(homeId) {
    return this.post(`/homes/${enc(homeId)}/alerts/feed/seen`);
  },
  setInputNames(homeId, deviceId, names) {
    return this.put(`/homes/${enc(homeId)}/devices/${enc(deviceId)}/input-names`, { names });
  },
  filterChanged(homeId, deviceId) {
    return this.post(`/homes/${enc(homeId)}/devices/${enc(deviceId)}/filter/changed`);
  },
  saveFilterReminder(homeId, deviceId, body) {
    return this.put(`/homes/${enc(homeId)}/devices/${enc(deviceId)}/filter`, body);
  },
  dismissAllAlerts(homeId) {
    return this.del(`/homes/${enc(homeId)}/alerts/feed`);
  },
  dismissAlert(homeId, itemId) {
    return this.del(`/homes/${enc(homeId)}/alerts/feed/${enc(itemId)}`);
  },
  getDeviceAlerts(homeId) {
    return this.get(`/homes/${enc(homeId)}/alerts/devices`);
  },
  setDeviceAlerts(homeId, deviceId, body) {
    return this.put(`/homes/${enc(homeId)}/alerts/devices/${enc(deviceId)}`, body);
  },
  locateFromAddress(homeId) {
    return this.post(`/homes/${enc(homeId)}/automation/settings/locate`);
  },
  getPresence(homeId) {
    return this.get(`/homes/${enc(homeId)}/presence`);
  },
  setPresenceSettings(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/presence/settings`, body);
  },
  savePerson(homeId, id, body) {
    return id ? this.put(`/homes/${enc(homeId)}/presence/people/${enc(id)}`, body) : this.post(`/homes/${enc(homeId)}/presence/people`, body);
  },
  deletePerson(homeId, id) {
    return this.del(`/homes/${enc(homeId)}/presence/people/${enc(id)}`);
  },
  setPresenceCheckIn(homeId, id, on) {
    return this.put(`/homes/${enc(homeId)}/presence/people/${enc(id)}/check-in`, { on });
  },
  setPresenceMode(homeId, id, mode) {
    return this.put(`/homes/${enc(homeId)}/presence/people/${enc(id)}/mode`, { mode });
  },
  checkIn(homeId, body) {
    return this.post(`/homes/${enc(homeId)}/presence/check-in`, body);
  },
  getZigbee(homeId) {
    return this.get(`/homes/${enc(homeId)}/integrations/zigbee2mqtt`);
  },
  saveZigbee(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/integrations/zigbee2mqtt/broker`, body);
  },
  removeZigbee(homeId) {
    return this.del(`/homes/${enc(homeId)}/integrations/zigbee2mqtt/broker`);
  },
  zigbeePermitJoin(homeId) {
    return this.post(`/homes/${enc(homeId)}/integrations/zigbee2mqtt/permit-join`);
  },
  getLanLights(homeId, brand) {
    return this.get(`/homes/${enc(homeId)}/integrations/${enc(brand)}`);
  },
  discoverLanLights(homeId, brand) {
    return this.post(`/homes/${enc(homeId)}/integrations/${enc(brand)}/discover`);
  },
  addLanLight(homeId, brand, host) {
    return this.post(`/homes/${enc(homeId)}/integrations/${enc(brand)}/devices`, { host });
  },
  getSonos(homeId) {
    return this.get(`/homes/${enc(homeId)}/integrations/sonos`);
  },
  discoverSonos(homeId) {
    return this.post(`/homes/${enc(homeId)}/integrations/sonos/discover`);
  },
  addSonos(homeId, host) {
    return this.post(`/homes/${enc(homeId)}/integrations/sonos/devices`, { host });
  },
  saveSonosSettings(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/integrations/sonos/settings`, body);
  },
  testSonos(homeId, deviceId, text) {
    return this.post(`/homes/${enc(homeId)}/integrations/sonos/test`, { device_id: deviceId, text });
  },
  getUps(homeId) {
    return this.get(`/homes/${enc(homeId)}/integrations/ups/nut`);
  },
  saveUps(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/integrations/ups/nut`, body);
  },
  removeUps(homeId) {
    return this.del(`/homes/${enc(homeId)}/integrations/ups/nut`);
  },
  getWeather(homeId, brand) {
    return this.get(`/homes/${enc(homeId)}/integrations/weather/${enc(brand)}`);
  },
  addWeatherStation(homeId, brand, body) {
    return this.post(`/homes/${enc(homeId)}/integrations/weather/${enc(brand)}/stations`, body);
  },
  setWeatherUnits(homeId, brand, deviceId, units) {
    return this.put(`/homes/${enc(homeId)}/integrations/weather/${enc(brand)}/stations/${enc(deviceId)}`, { units });
  },
  removeWeatherStation(homeId, brand, deviceId) {
    return this.del(`/homes/${enc(homeId)}/integrations/weather/${enc(brand)}/stations/${enc(deviceId)}`);
  },
  getAi(homeId) {
    return this.get(`/homes/${enc(homeId)}/ai`);
  },
  saveAiSettings(homeId, body) {
    return this.put(`/homes/${enc(homeId)}/ai/settings`, body);
  },
  createAiKey(homeId, body) {
    return this.post(`/homes/${enc(homeId)}/ai/keys`, body);
  },
  changeAiKey(homeId, keyId, body) {
    return this.put(`/homes/${enc(homeId)}/ai/keys/${enc(keyId)}`, body);
  },
  deleteAiKey(homeId, keyId) {
    return this.del(`/homes/${enc(homeId)}/ai/keys/${enc(keyId)}`);
  },
  decideAi(homeId, approvalId, approve) {
    return this.post(`/homes/${enc(homeId)}/ai/approvals/${enc(approvalId)}`, { approve });
  },
});
