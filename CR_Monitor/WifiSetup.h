// Phone setup page - change Wi-Fi, server PC address and room without reflashing.
//
// If the ESP has not reached the MQTT broker within SETUP_AFTER_MS of power-on
// (wrong Wi-Fi name, wrong password or wrong server address), it opens its own
// hotspot "ClassroomMonitor-<node id>" (password SETUP_AP_PASS). Join it on a
// phone; the setup page opens by itself (or browse to 192.168.4.1). Saved values
// live in flash (Preferences "net") and survive reflashing the same sketch.
//
// After MQTT has connected once, the hotspot never opens again until the next
// power-on, so a Wi-Fi outage in the middle of the study can't leave the
// monitor sitting in setup mode.
//
// Included from CR_Monitor.ino after the MQTT section: uses mqtt, nodeId,
// wifiState and the cfg* settings declared there. WebServer.h, DNSServer.h and
// Preferences.h are included at the top of the sketch (before TFT_eSPI).

const unsigned long SETUP_AFTER_MS = 120000;   // keep trying this long before opening the hotspot
const unsigned long SETUP_OPEN_MS  = 180000;   // hotspot stays up this long (longer while a phone is joined)

WebServer     setupWeb(80);
DNSServer     setupDns;
Preferences   netPrefs;
unsigned long setupTrySince = 0;
unsigned long setupSince    = 0;
String        setupNets;                      // <option>s for the Wi-Fi name field

// Saved values win; secrets.h and the defaults at the top of the sketch are
// only used until the setup page has been saved once.
void loadNetSettings() {
  netPrefs.begin("net", true);
  cfgSsid   = netPrefs.getString("ssid",   WIFI_SSID);
  cfgPass   = netPrefs.getString("pass",   WIFI_PASSWORD);
  cfgBroker = netPrefs.getString("broker", MQTT_HOST_DEFAULT);
  cfgRoom   = netPrefs.getString("room",   ROOM_ID_DEFAULT);
  netPrefs.end();
  Serial.printf("Net settings: Wi-Fi \"%s\", server %s, room %s\n",
                cfgSsid.c_str(), cfgBroker.c_str(), cfgRoom.c_str());
}

static String htmlEsc(const String& s) {
  String o;
  for (char c : s) {
    if      (c == '&') o += F("&amp;");
    else if (c == '<') o += F("&lt;");
    else if (c == '>') o += F("&gt;");
    else if (c == '"') o += F("&quot;");
    else               o += c;
  }
  return o;
}

static const char SETUP_HEAD[] PROGMEM =
  "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
  "<title>Classroom monitor setup</title><style>body{font-family:sans-serif;max-width:420px;"
  "margin:24px auto;padding:0 16px}label{display:block;margin-top:14px}input{width:100%;"
  "font-size:16px;padding:8px;box-sizing:border-box}button{margin-top:20px;font-size:16px;"
  "padding:10px 20px}small{color:#666}</style>";

void setupPage() {
  String h = FPSTR(SETUP_HEAD);
  h += F("<h2>Classroom monitor setup</h2><form method=post action=/save>");
  h += "<label>Wi-Fi name<input name=ssid list=nets required maxlength=32 value=\"" + htmlEsc(cfgSsid) + "\"></label>";
  h += "<datalist id=nets>" + setupNets + "</datalist>";
  h += F("<label>Wi-Fi password<input name=pass type=password maxlength=63></label>"
         "<small>Leave empty to keep the saved password (same Wi-Fi name) or for an open network.</small>");
  h += "<label>Server PC address<input name=broker required maxlength=63 value=\"" + htmlEsc(cfgBroker) + "\"></label>";
  h += F("<small>The IP address Setup.cmd printed on the server PC, e.g. 192.168.1.20</small>");
  h += "<label>Room<input name=room required maxlength=24 pattern='[a-z0-9-]+' value=\"" + htmlEsc(cfgRoom) + "\"></label>";
  h += "<button>Save and restart</button></form><p><small>Node " + nodeId + "</small></p>";
  setupWeb.send(200, "text/html", h);
}

void setupSave() {
  String ssid = setupWeb.arg("ssid"), pass = setupWeb.arg("pass");
  String broker = setupWeb.arg("broker"), room = setupWeb.arg("room");
  ssid.trim(); broker.trim(); room.trim();
  if (pass.isEmpty() && ssid == cfgSsid) pass = cfgPass;   // keep the saved password

  bool roomOk = room.length() > 0 && room.length() <= 24;   // becomes part of the MQTT topic
  for (char c : room) if (!(isLowerCase(c) || isDigit(c) || c == '-')) roomOk = false;

  String err;
  if (ssid.isEmpty() || ssid.length() > 32)
    err = F("The Wi-Fi name must be 1-32 characters.");
  else if (pass.length() && (pass.length() < 8 || pass.length() > 63))
    err = F("The Wi-Fi password must be 8-63 characters, or empty for an open network.");
  else if (broker.isEmpty() || broker.length() > 63 || broker.indexOf(' ') >= 0)
    err = F("Enter the server PC address, e.g. 192.168.1.20.");
  else if (!roomOk)
    err = F("Room: lowercase letters, digits and - only, up to 24 characters.");
  if (err.length()) {
    setupWeb.send(400, "text/html", String(FPSTR(SETUP_HEAD)) + "<p>" + err + "</p><p><a href=/>Back</a></p>");
    return;
  }

  netPrefs.begin("net", false);
  netPrefs.putString("ssid", ssid);
  netPrefs.putString("pass", pass);
  netPrefs.putString("broker", broker);
  netPrefs.putString("room", room);
  netPrefs.end();

  setupWeb.send(200, "text/html", String(FPSTR(SETUP_HEAD)) + "<h2>Saved</h2><p>The monitor restarts and joins <b>" +
                htmlEsc(ssid) + "</b>. You can close this page. If it can't reach the server within 2 minutes, "
                "this hotspot comes back so you can fix the settings.</p>");
  Serial.println(F("Setup: saved, restarting"));
  delay(1500);
  ESP.restart();
}

void setupOpenHotspot() {
  Serial.println(F("Setup: no server connection yet - opening the setup hotspot"));
  WiFi.disconnect(true);
  WiFi.mode(WIFI_STA);
  int n = WiFi.scanNetworks();                  // scan before the AP starts: one radio, one channel
  setupNets = "";
  for (int i = 0; i < n; i++) {
    String s = WiFi.SSID(i);
    if (s.length() && setupNets.indexOf("\"" + htmlEsc(s) + "\"") < 0)
      setupNets += "<option value=\"" + htmlEsc(s) + "\">";
  }
  WiFi.scanDelete();

  WiFi.mode(WIFI_AP);
  String ap = "ClassroomMonitor-" + nodeId;
  WiFi.softAP(ap.c_str(), SETUP_AP_PASS);
  setupDns.start(53, "*", WiFi.softAPIP());     // every name -> this page, so phones pop it up

  static bool routed = false;
  if (!routed) {
    routed = true;
    setupWeb.on("/", HTTP_GET, setupPage);
    setupWeb.on("/save", HTTP_POST, setupSave);
    setupWeb.onNotFound([] {
      setupWeb.sendHeader("Location", "http://" + WiFi.softAPIP().toString() + "/");
      setupWeb.send(302, "text/plain", "");
    });
  }
  setupWeb.begin();
  setupOpen  = true;
  setupSince = millis();
  Serial.printf("Setup: join Wi-Fi \"%s\" (password %s), then open http://%s\n",
                ap.c_str(), SETUP_AP_PASS, WiFi.softAPIP().toString().c_str());
}

void setupCloseHotspot() {
  setupWeb.stop();
  setupDns.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
  setupOpen      = false;
  setupTrySince  = millis();
  wifiState      = WIFI_ST_SCAN;               // go back to trying the saved Wi-Fi
  wifiStateSince = millis();
  Serial.println(F("Setup: hotspot closed, trying the saved Wi-Fi again"));
}

// Call every loop. Returns true while the hotspot is open (Wi-Fi and MQTT paused).
bool setupService() {
  if (setupOpen) {
    setupDns.processNextRequest();
    setupWeb.handleClient();
    if (millis() - setupSince > SETUP_OPEN_MS && WiFi.softAPgetStationNum() == 0) setupCloseHotspot();
    return setupOpen;
  }
  if (!mqttEverConnected && millis() - setupTrySince > SETUP_AFTER_MS) setupOpenHotspot();
  return setupOpen;
}
