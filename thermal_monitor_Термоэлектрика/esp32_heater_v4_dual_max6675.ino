#include <SPI.h>
#include <math.h>

// =========================
// ESP32 heater controller v4
// Range: 30..150 C
// Sensors: 2 x MAX6675
// SSR output: GPIO21
// Protocol compatible with Raspberry Pi backend
// =========================

const int SSR_PIN = 21;

// MAX6675 #1 (main control sensor)
const int MAX1_SCK = 18;
const int MAX1_SO  = 19;
const int MAX1_CS  = 27;

// MAX6675 #2 (optional second sensor)
const int MAX2_SCK = 18;   // shared with MAX1
const int MAX2_SO  = 19;   // shared with MAX1
const int MAX2_CS  = 26;   // separate CS

const bool SECOND_SENSOR_ENABLED = true;

// SSR time-proportioning window
const unsigned long WINDOW_MS = 2000;

// Sensor poll period
const unsigned long SENSOR_PERIOD_MS = 250;

// Serial telemetry period
const unsigned long TELEMETRY_MS = 1000;

// Safety / limits
const int TARGET_MIN_C = 30;
const int TARGET_MAX_C = 150;
const float HARD_LIMIT_C = 160.0f;

enum Mode {
  MODE_OFF,
  MODE_MANUAL,
  MODE_AUTO,
  MODE_FAULT
};

Mode mode = MODE_OFF;

int targetC = 80;
int manualPower = 0;
int currentPower = 0;

float temp1C = NAN;
bool open1 = true;

float temp2C = NAN;
bool open2 = true;

unsigned long windowStart = 0;
unsigned long lastSensorRead = 0;
unsigned long lastTelemetry = 0;

SPIClass *vspi = nullptr;

const char* modeToString(Mode m) {
  switch (m) {
    case MODE_OFF: return "OFF";
    case MODE_MANUAL: return "MANUAL";
    case MODE_AUTO: return "AUTO";
    case MODE_FAULT: return "FAULT";
    default: return "UNKNOWN";
  }
}

bool readMAX6675(int csPin, float &tempC, bool &openCircuit, uint16_t &raw) {
  digitalWrite(csPin, LOW);
  delayMicroseconds(10);

  vspi->beginTransaction(SPISettings(4000000, MSBFIRST, SPI_MODE0));
  raw = vspi->transfer16(0x0000);
  vspi->endTransaction();

  digitalWrite(csPin, HIGH);

  if (raw & 0x0004) {
    openCircuit = true;
    tempC = NAN;
    return false;
  }

  openCircuit = false;
  tempC = ((raw >> 3) & 0x0FFF) * 0.25f;
  return true;
}

void setFault(const char* reason) {
  mode = MODE_FAULT;
  currentPower = 0;
  digitalWrite(SSR_PIN, LOW);

  Serial.print("FAULT ");
  Serial.println(reason);
}

int clampTarget(int value) {
  if (value < TARGET_MIN_C) value = TARGET_MIN_C;
  if (value > TARGET_MAX_C) value = TARGET_MAX_C;
  return value;
}

int computeAutoPower(float tempC, int target) {
  float error = target - tempC;

  if (error >= 25.0f) return 100;
  if (error >= 15.0f) return 85;
  if (error >= 8.0f)  return 60;
  if (error >= 4.0f)  return 35;
  if (error >= 2.0f)  return 20;
  if (error >= 0.75f) return 10;

  if (error <= -0.5f) return 0;

  return 5;
}

void applySSRWindow(int powerPercent) {
  if (powerPercent <= 0) {
    digitalWrite(SSR_PIN, LOW);
    return;
  }

  if (powerPercent >= 100) {
    digitalWrite(SSR_PIN, HIGH);
    return;
  }

  unsigned long now = millis();

  if (now - windowStart >= WINDOW_MS) {
    windowStart = now;
  }

  unsigned long onTime = (WINDOW_MS * powerPercent) / 100;

  if ((now - windowStart) < onTime) {
    digitalWrite(SSR_PIN, HIGH);
  } else {
    digitalWrite(SSR_PIN, LOW);
  }
}

void updateControl() {
  // Main sensor is safety critical
  if (open1) {
    setFault("THERMOCOUPLE1_OPEN");
    return;
  }

  if (!isnan(temp1C) && temp1C >= HARD_LIMIT_C) {
    setFault("OVER_TEMPERATURE");
    return;
  }

  switch (mode) {
    case MODE_OFF:
      currentPower = 0;
      break;

    case MODE_MANUAL:
      currentPower = manualPower;
      break;

    case MODE_AUTO:
      if (!isnan(temp1C)) {
        currentPower = computeAutoPower(temp1C, targetC);
      } else {
        currentPower = 0;
      }
      break;

    case MODE_FAULT:
      currentPower = 0;
      break;
  }

  applySSRWindow(currentPower);
}

void printStatus() {
  Serial.print("MODE=");
  Serial.print(modeToString(mode));
  Serial.print(" TARGET=");
  Serial.print(targetC);
  Serial.print(" POWER=");
  Serial.print(currentPower);

  Serial.print(" TEMP_C=");
  if (isnan(temp1C)) Serial.print("nan");
  else Serial.print(temp1C, 2);

  Serial.print(" OPEN=");
  Serial.print(open1 ? "1" : "0");

  Serial.print(" TEMP2_C=");
  if (isnan(temp2C)) Serial.print("nan");
  else Serial.print(temp2C, 2);

  Serial.print(" OPEN2=");
  Serial.println(open2 ? "1" : "0");
}

void printHelp() {
  Serial.println("COMMANDS:");
  Serial.println("  AUTO 30..150");
  Serial.println("  SET 30..150");
  Serial.println("  UP");
  Serial.println("  DOWN");
  Serial.println("  OFF");
  Serial.println("  MANUAL 0..100");
  Serial.println("  STATUS");
  Serial.println("  READ");
  Serial.println("  RESET");
  Serial.println("  HELP");
}

void readSensors() {
  uint16_t raw1 = 0;
  readMAX6675(MAX1_CS, temp1C, open1, raw1);

  if (SECOND_SENSOR_ENABLED) {
    uint16_t raw2 = 0;
    readMAX6675(MAX2_CS, temp2C, open2, raw2);
  } else {
    temp2C = NAN;
    open2 = true;
  }
}

void handleCommand(String cmd) {
  cmd.trim();
  cmd.toUpperCase();

  if (cmd == "HELP") {
    printHelp();
    return;
  }

  if (cmd == "STATUS") {
    printStatus();
    return;
  }

  if (cmd == "READ") {
    readSensors();
    printStatus();
    return;
  }

  if (cmd == "OFF") {
    mode = MODE_OFF;
    currentPower = 0;
    digitalWrite(SSR_PIN, LOW);
    printStatus();
    return;
  }

  if (cmd == "RESET") {
    mode = MODE_OFF;
    currentPower = 0;
    digitalWrite(SSR_PIN, LOW);
    readSensors();
    if (!open1 && !( !isnan(temp1C) && temp1C >= HARD_LIMIT_C)) {
      Serial.println("RESET OK");
    } else {
      Serial.println("RESET BLOCKED");
    }
    printStatus();
    return;
  }

  if (cmd == "UP") {
    targetC = clampTarget(targetC + 1);
    if (mode != MODE_AUTO) mode = MODE_AUTO;
    printStatus();
    return;
  }

  if (cmd == "DOWN") {
    targetC = clampTarget(targetC - 1);
    if (mode != MODE_AUTO) mode = MODE_AUTO;
    printStatus();
    return;
  }

  if (cmd.startsWith("AUTO ")) {
    int value = cmd.substring(5).toInt();
    targetC = clampTarget(value);
    mode = MODE_AUTO;
    printStatus();
    return;
  }

  if (cmd.startsWith("SET ")) {
    int value = cmd.substring(4).toInt();
    targetC = clampTarget(value);
    if (mode != MODE_AUTO) mode = MODE_AUTO;
    printStatus();
    return;
  }

  if (cmd.startsWith("MANUAL ")) {
    int value = cmd.substring(7).toInt();
    if (value < 0) value = 0;
    if (value > 100) value = 100;
    manualPower = value;
    mode = MODE_MANUAL;
    printStatus();
    return;
  }

  Serial.println("ERR UNKNOWN_COMMAND");
}

void setup() {
  pinMode(SSR_PIN, OUTPUT);
  digitalWrite(SSR_PIN, LOW);

  pinMode(MAX1_CS, OUTPUT);
  digitalWrite(MAX1_CS, HIGH);

  pinMode(MAX2_CS, OUTPUT);
  digitalWrite(MAX2_CS, HIGH);

  pinMode(MAX1_SCK, OUTPUT);
  pinMode(MAX1_SO, INPUT);

  Serial.begin(115200);
  delay(300);

  vspi = new SPIClass(VSPI);
  vspi->begin(MAX1_SCK, MAX1_SO, -1, MAX1_CS);

  windowStart = millis();
  lastSensorRead = millis();
  lastTelemetry = millis();

  readSensors();

  Serial.println("HEATER_CTRL_V4_DUAL_MAX6675");
  Serial.println("SSR_GPIO=21");
  Serial.println("MAX1: SCK=18 SO=19 CS=27");
  Serial.println("MAX2: SCK=18 SO=19 CS=26");
  printHelp();
  printStatus();
}

void loop() {
  unsigned long now = millis();

  if (now - lastSensorRead >= SENSOR_PERIOD_MS) {
    readSensors();
    lastSensorRead = now;
  }

  updateControl();

  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    handleCommand(cmd);
  }

  if (now - lastTelemetry >= TELEMETRY_MS) {
    printStatus();
    lastTelemetry = now;
  }
}
