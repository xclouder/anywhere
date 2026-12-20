#include <Arduino.h>
#include <WiFi.h>
#include <WebSocketsClient.h>
#include <driver/i2s.h>
#include <cJSON.h>
#include <time.h>
#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

constexpr int BUTTON = 27, LED = 2;
constexpr i2s_port_t MIC = I2S_NUM_0;
constexpr int SAMPLES = 320;  // 20 ms
int32_t input[SAMPLES];
int16_t pcm[SAMPLES];
WebSocketsClient client;
enum Phase { Idle, Connecting, Recording, Waiting, Done };
Phase phase = Idle;
bool micOn = false;
uint32_t started, remaining;

bool startMic() {
    i2s_config_t config = {};
    config.mode = i2s_mode_t(I2S_MODE_MASTER | I2S_MODE_RX);
    config.sample_rate = 16000;
    config.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
    config.channel_format = I2S_CHANNEL_FMT_ONLY_LEFT;
    config.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    config.dma_buf_count = 8;
    config.dma_buf_len = SAMPLES;
    i2s_pin_config_t pins = {};
    pins.mck_io_num = I2S_PIN_NO_CHANGE;
    pins.bck_io_num = 26;
    pins.ws_io_num = 25;
    pins.data_in_num = 33;
    pins.data_out_num = I2S_PIN_NO_CHANGE;
    micOn = i2s_driver_install(MIC, &config, 0, nullptr) == ESP_OK;
    return micOn && i2s_set_pin(MIC, &pins) == ESP_OK;
}

void stopMic() {
    if (micOn) i2s_driver_uninstall(MIC);
    micOn = false;
    digitalWrite(LED, LOW);
}

void onEvent(WStype_t type, uint8_t *data, size_t size) {
    if (type == WStype_DISCONNECTED || type == WStype_ERROR) {
        if (phase != Done) Serial.println("Connection lost or rejected");
        phase = Done;
    }
    if (type != WStype_TEXT) return;
    cJSON *msg = cJSON_ParseWithLength(reinterpret_cast<char *>(data), size);
    auto kind = cJSON_GetObjectItem(msg, "type");
    auto limit = cJSON_GetObjectItem(msg, "max_ms");
    if (phase == Connecting && cJSON_IsString(kind) && strcmp(kind->valuestring, "ready") == 0
            && cJSON_IsNumber(limit) && limit->valueint > 0 && limit->valueint <= 300000) {
        remaining = limit->valueint * 16;
        if (digitalRead(BUTTON) == LOW && startMic()) {
            digitalWrite(LED, HIGH);
            phase = Recording;
            Serial.println("Recording");
        } else {
            Serial.println("Button released or I2S unavailable");
            phase = Done;
        }
    } else {
        if (cJSON_IsString(kind) && strcmp(kind->valuestring, "transcript") == 0) {
            Serial.println("Transcribed");
        } else {
            auto reason = cJSON_GetObjectItem(msg, "error");
            Serial.println(cJSON_IsString(reason) ? reason->valuestring : "Invalid response");
        }
        phase = Done;
    }
    cJSON_Delete(msg);
}

void setup() {
    Serial.begin(115200);
    pinMode(BUTTON, INPUT_PULLUP);
    pinMode(LED, OUTPUT);
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_NAME, WIFI_PASSWORD);
    if (ROOT_CA[0]) configTime(0, 0, "pool.ntp.org", "time.google.com");
    client.onEvent(onEvent);
}

void loop() {
    static bool armed = true, pressed = false, last = false;
    static uint32_t changed = 0;
    bool raw = digitalRead(BUTTON) == LOW;
    if (raw != last) {
        last = raw;
        changed = millis();
    }
    if (millis() - changed >= 30) pressed = raw;
    if (!pressed) armed = true;

    if (phase == Idle && armed && pressed) {
        armed = false;
        if (WiFi.status() != WL_CONNECTED || (ROOT_CA[0] && time(nullptr) < 1700000000)) {
            Serial.println("Waiting for WiFi or clock sync");
            return;
        }
        if (ROOT_CA[0]) client.beginSslWithCA(SERVER, PORT, "/v1/audio", ROOT_CA, "");
        else client.begin(SERVER, PORT, "/v1/audio", "");
        client.setExtraHeaders((String("Authorization: Bearer ") + TOKEN).c_str());
        started = millis();
        phase = Connecting;
    }
    if (phase == Idle) {
        delay(5);
        return;
    }
    client.loop();
    if (WiFi.status() != WL_CONNECTED ||
        (phase == Connecting && (!pressed || millis() - started > 10000)) ||
        (phase == Waiting && millis() - started > 300000)) phase = Done;

    if (phase == Recording) {
        if (!pressed || !remaining) {
            stopMic();
            phase = client.sendTXT("end") ? Waiting : Done;
            started = millis();
        } else {
            size_t bytes = 0;
            if (i2s_read(MIC, input, sizeof(input), &bytes, pdMS_TO_TICKS(100)) != ESP_OK || !bytes) {
                Serial.println("I2S read failed");
                phase = Done;
            } else {
                size_t n = min(size_t(remaining), bytes / sizeof(input[0]));
                for (size_t i = 0; i < n; ++i) {
                    // INMP441 delivers left-aligned samples. Apply gain and saturate to PCM16.
                    pcm[i] = constrain(input[i] >> 14, -32768, 32767);
                }
                if (!client.sendBIN(reinterpret_cast<uint8_t *>(pcm), n * sizeof(int16_t))) phase = Done;
                remaining -= n;
            }
        }
    }
    if (phase == Done) {
        stopMic();
        client.disconnect();
        phase = Idle;
    }
    delay(1);
}
