#include "nspanel_lui.h"

#include <esp_http_client.h>
#include <cinttypes>

#include "esphome/components/network/util.h"
#include "esphome/components/watchdog/watchdog.h"
#include "esphome/core/application.h"
#include "esphome/core/log.h"

namespace esphome::nspanel_lui {

static const char *const TAG = "nspanel_lui";
static constexpr uint32_t NORMAL_BAUD = 115200;
static constexpr size_t MAX_PAYLOAD = 2048;

// CRC-16/MODBUS over header + length + payload.
static uint16_t crc16(const uint8_t *data, size_t len) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < len; i++) {
    crc ^= data[i];
    for (int j = 0; j < 8; j++)
      crc = (crc & 1) ? (crc >> 1) ^ 0xA001 : crc >> 1;
  }
  return crc;
}

static std::string hex(const uint8_t *data, size_t len) {
  char buf[format_hex_pretty_size(16)];
  format_hex_pretty_to(buf, data, std::min<size_t>(len, 16));
  return buf;
}

void NSPanelLui::dump_config() {
  ESP_LOGCONFIG(TAG, "NSPanel Lovelace UI:\n  TFT URL: %s\n  Upload baud: %" PRIu32, this->tft_url_,
                this->upload_baud_rate_);
}

void NSPanelLui::enter_raw_mode() {
  ESP_LOGI(TAG, "Entering raw mode");
  this->send_nextion_("DRAKJHSUYDGBNCJHGJKSHBDN");
  this->send_nextion_("recmod=0");
  this->send_nextion_("recmod=0");
  this->send_nextion_("sendxy=1");
  this->raw_mode_ = true;
}

void NSPanelLui::send(const std::string &payload) {
  if (this->uploading_ || this->raw_mode_)
    return;
  ESP_LOGD(TAG, "-> %s", payload.c_str());
  std::vector<uint8_t> frame = {0x55, 0xBB, uint8_t(payload.size() & 0xFF), uint8_t(payload.size() >> 8)};
  frame.insert(frame.end(), payload.begin(), payload.end());
  uint16_t crc = crc16(frame.data(), frame.size());
  frame.push_back(crc & 0xFF);
  frame.push_back(crc >> 8);
  this->write_array(frame);
}

void NSPanelLui::send_nextion_(const char *cmd) {
  this->write_str(cmd);
  const uint8_t end[3] = {0xFF, 0xFF, 0xFF};
  this->write_array(end, 3);
}

void NSPanelLui::loop() {
  if (this->uploading_)
    return;
  uint8_t b;
  while (this->available() && this->read_byte(&b)) {
    this->rx_.push_back(b);
    this->last_rx_ = millis();
  }
  // Drop leftovers of a frame that never completed.
  if (!this->rx_.empty() && millis() - this->last_rx_ > 500) {
    ESP_LOGW(TAG, "Dropping %u stray bytes", (unsigned) this->rx_.size());
    this->rx_.clear();
  }

  auto &rx = this->rx_;
  while (!rx.empty()) {
    if (rx[0] == 0x55) {
      // 55 BB <len lo> <len hi> <payload> <crc lo> <crc hi>
      if (rx.size() < 4)
        return;
      size_t len = rx[2] | (rx[3] << 8);
      if (rx[1] != 0xBB || len > MAX_PAYLOAD) {
        rx.erase(rx.begin());
        continue;
      }
      if (rx.size() < 4 + len + 2)
        return;
      uint16_t crc = rx[4 + len] | (rx[5 + len] << 8);
      if (crc == crc16(rx.data(), 4 + len)) {
        this->handle_frame_(std::string(rx.begin() + 4, rx.begin() + 4 + len));
      } else {
        ESP_LOGW(TAG, "Bad checksum, dropping frame");
      }
      rx.erase(rx.begin(), rx.begin() + 4 + len + 2);
    } else {
      // Plain Nextion message, terminated by FF FF FF. 0x88 = ready after boot.
      size_t i = 0;
      while (i + 2 < rx.size() && !(rx[i] == 0xFF && rx[i + 1] == 0xFF && rx[i + 2] == 0xFF))
        i++;
      if (i + 2 >= rx.size()) {
        if (rx.size() > 64 || rx[0] == 0x07) {  // 0x07 = beep request, no terminator
          rx.erase(rx.begin());
          continue;
        }
        return;
      }
      if (i > 0 && rx[i - 1] == 0x88) {
        ESP_LOGI(TAG, "Display booted");
        this->booted_();
      } else if (i == 6 && rx[0] == 0x67) {
        // Touch: 67 <x hi> <x lo> <y hi> <y lo> <1 press / 0 release>
        uint16_t x = rx[1] << 8 | rx[2], y = rx[3] << 8 | rx[4];
        ESP_LOGD(TAG, "Touch %u,%u %s", x, y, rx[5] ? "press" : "release");
        this->touch_callbacks_.call(x, y, rx[5] != 0);
      } else {
        ESP_LOGD(TAG, "Nextion message: %s", hex(rx.data(), i).c_str());
      }
      rx.erase(rx.begin(), rx.begin() + i + 3);
    }
  }
}

void NSPanelLui::booted_() {
  // The TFT boots in passive mode. Without a boot callback, switch it to
  // reading 55 BB frames (the Lovelace UI protocol).
  this->raw_mode_ = false;
  if (this->boot_callbacks_.size() == 0)
    this->send_nextion_("recmod=1");
  this->boot_callbacks_.call();
}

void NSPanelLui::handle_frame_(const std::string &payload) {
  ESP_LOGD(TAG, "<- %s", payload.c_str());
  // The TFT repeats this (every ~10 s) while it sits on its "waiting for
  // content" page. With a boot callback, that means the 0x88 ready byte was
  // missed or the switch to raw mode was lost (e.g. sent while the display
  // was still booting after an ESP reset): start over.
  if (payload.rfind("event,startup", 0) == 0 && this->boot_callbacks_.size() > 0) {
    ESP_LOGW(TAG, "Display is on its startup page, restarting UI");
    this->booted_();
    return;
  }
  this->message_callbacks_.call(payload);
}

// Waits for an upload ack: 0x05 (next chunk) or 0x08 + 4-byte offset (skip ahead).
bool NSPanelLui::wait_ack_(std::string &resp, uint32_t timeout_ms) {
  resp.clear();
  uint32_t start = millis();
  while (millis() - start < timeout_ms) {
    uint8_t b;
    if (this->available() && this->read_byte(&b)) {
      resp.push_back(char(b));
      if (resp[0] == 0x05 || (resp[0] == 0x08 && resp.size() == 5))
        return true;
      if (resp[0] != 0x08 && resp.size() >= 3 && resp.compare(resp.size() - 3, 3, "\xFF\xFF\xFF") == 0)
        return false;  // a Nextion error/reply instead of an ack
    } else {
      App.feed_wdt();
      delay(2);
    }
  }
  return false;
}

// Nextion upload protocol v1.2:
// https://unofficialnextion.com/t/nextion-upload-protocol-v1-2-the-fast-one/1044
// Ported from ESPHome's nextion component (nextion_upload_esp32.cpp).
bool NSPanelLui::upload_tft() {
  if (this->uploading_ || !network::is_connected()) {
    ESP_LOGW(TAG, "Can't upload now");
    return false;
  }
  watchdog::WatchdogManager wdm(60000);

  esp_http_client_config_t cfg = {};
  cfg.url = this->tft_url_;
  cfg.method = HTTP_METHOD_HEAD;
  cfg.timeout_ms = 15000;
  esp_http_client_handle_t http = esp_http_client_init(&cfg);
  if (esp_http_client_perform(http) != ESP_OK || esp_http_client_get_status_code(http) != 200) {
    ESP_LOGE(TAG, "HEAD %s failed", this->tft_url_);
    esp_http_client_cleanup(http);
    return false;
  }
  const uint32_t size = esp_http_client_get_content_length(http);
  esp_http_client_close(http);
  ESP_LOGI(TAG, "Uploading %s (%" PRIu32 " bytes) at %" PRIu32 " baud", this->tft_url_, size, this->upload_baud_rate_);

  this->uploading_ = true;
  // Leave "active reparse mode" (where the TFT only takes 55 BB frames) and wake it up.
  this->send_nextion_("DRAKJHSUYDGBNCJHGJKSHBDN");
  this->send_nextion_("recmod=0");
  this->send_nextion_("recmod=0");
  this->send_nextion_("sleep=0");
  this->send_nextion_("dim=100");
  delay(250);
  uint8_t b;
  while (this->available())
    this->read_byte(&b);

  char cmd[64];
  snprintf(cmd, sizeof(cmd), "whmi-wris %" PRIu32 ",%" PRIu32 ",1", size, this->upload_baud_rate_);
  this->send_nextion_(cmd);
  this->flush();
  if (this->upload_baud_rate_ != NORMAL_BAUD) {
    this->parent_->set_baud_rate(this->upload_baud_rate_);
    this->parent_->load_settings(false);
  }

  bool ok = false;
  std::string resp;
  uint8_t *buf = new uint8_t[4096];
  uint32_t pos = 0;
  uint32_t last_log = 0;
  if (!this->wait_ack_(resp, 5000) || resp[0] != 0x05) {
    ESP_LOGE(TAG, "Display didn't accept the upload (%s)",
             hex((const uint8_t *) resp.data(), resp.size()).c_str());
    goto done;
  }

  esp_http_client_set_method(http, HTTP_METHOD_GET);
  while (pos < size) {
    // One ranged GET from pos to the end; restarted when the display asks to skip.
    char range[40];
    snprintf(range, sizeof(range), "bytes=%" PRIu32 "-%" PRIu32, pos, size - 1);
    esp_http_client_set_header(http, "Range", range);
    if (esp_http_client_open(http, 0) != ESP_OK || esp_http_client_fetch_headers(http) < 0 ||
        esp_http_client_get_status_code(http) != 206) {
      ESP_LOGE(TAG, "GET %s failed (status %d)", range, esp_http_client_get_status_code(http));
      goto done;
    }
    bool restart = false;
    while (pos < size && !restart) {
      const uint32_t want = std::min<uint32_t>(4096, size - pos);
      uint32_t got = 0;
      int retries = 0;
      while (got < want && retries < 20) {
        int n = esp_http_client_read(http, (char *) buf + got, want - got);
        if (n > 0) {
          got += n;
          retries = 0;
        } else {
          retries++;
          delay(5);
        }
        App.feed_wdt();
      }
      if (got != want) {
        ESP_LOGE(TAG, "HTTP read failed at %" PRIu32, pos);
        goto done;
      }
      this->write_array(buf, want);
      if (!this->wait_ack_(resp, 5000)) {
        ESP_LOGE(TAG, "No ack at %" PRIu32 " (%s)", pos,
                 hex((const uint8_t *) resp.data(), resp.size()).c_str());
        goto done;
      }
      pos += want;
      if (resp[0] == 0x08) {
        uint32_t skip_to = uint8_t(resp[1]) | uint8_t(resp[2]) << 8 | uint8_t(resp[3]) << 16 | uint32_t(uint8_t(resp[4])) << 24;
        if (skip_to > 0) {
          ESP_LOGI(TAG, "Display skips to %" PRIu32, skip_to);
          pos = skip_to;
          restart = true;
        }
      }
      if (pos - last_log >= size / 20 || pos >= size) {
        ESP_LOGI(TAG, "Upload %" PRIu32 "%%", (uint32_t) (100ULL * pos / size));
        last_log = pos;
      }
    }
    esp_http_client_close(http);
  }
  ok = true;
  ESP_LOGI(TAG, "Upload done, display is restarting");

done:
  delete[] buf;
  esp_http_client_close(http);
  esp_http_client_cleanup(http);
  if (this->upload_baud_rate_ != NORMAL_BAUD) {
    this->parent_->set_baud_rate(NORMAL_BAUD);
    this->parent_->load_settings(false);
  }
  this->rx_.clear();
  this->uploading_ = false;
  return ok;
}

}  // namespace esphome::nspanel_lui
