#include "qlcplus.h"

#include <algorithm>

#include "esphome/components/network/util.h"
#include "esphome/core/log.h"

namespace esphome::qlcplus {

static const char *const TAG = "qlcplus";
static const char *const CONNECTED_MARK = "\x01connected";
static const char *const DISCONNECTED_MARK = "\x01disconnected";

static std::vector<std::string> split(const std::string &s) {
  std::vector<std::string> out;
  size_t start = 0;
  while (true) {
    size_t end = s.find('|', start);
    out.push_back(s.substr(start, end - start));
    if (end == std::string::npos)
      return out;
    start = end + 1;
  }
}

void QlcPlus::setup() {
  if (this->lights_on_sensor_ != nullptr)
    this->lights_on_sensor_->publish_initial_state(false);
  if (this->connected_sensor_ != nullptr)
    this->connected_sensor_->publish_initial_state(false);
}

void QlcPlus::loop() {
  if (this->client_ == nullptr) {
    if (!network::is_connected())
      return;
    esp_websocket_client_config_t cfg = {};
    cfg.uri = this->url_;
    cfg.buffer_size = 2048;  // getFunctionsList is ~2 KB; longer messages arrive in pieces
    cfg.reconnect_timeout_ms = 5000;
    cfg.network_timeout_ms = 5000;
    // Notice a vanished Pi (power cut, Wi-Fi drop) within ~15 s.
    cfg.keep_alive_enable = true;
    cfg.keep_alive_idle = 5;
    cfg.keep_alive_interval = 5;
    cfg.keep_alive_count = 2;
    this->client_ = esp_websocket_client_init(&cfg);
    esp_websocket_register_events(this->client_, WEBSOCKET_EVENT_ANY, &QlcPlus::event_handler_, this);
    esp_websocket_client_start(this->client_);
    ESP_LOGI(TAG, "Connecting to %s", this->url_);
    return;
  }

  std::deque<std::string> msgs;
  {
    std::lock_guard<std::mutex> lock(this->inbox_mutex_);
    msgs.swap(this->inbox_);
  }
  for (auto &msg : msgs) {
    if (msg == CONNECTED_MARK) {
      this->set_connected_(true);
    } else if (msg == DISCONNECTED_MARK) {
      this->set_connected_(false);
    } else {
      this->handle_message_(msg);
    }
  }

  // A lost reply would leave us connected but never ready: read it all again.
  if (this->connected_ && !this->ready_ && millis() - this->sync_started_ > 10000) {
    ESP_LOGW(TAG, "Console state incomplete after 10 s, reading it again");
    this->start_sync_();
  }
}

void QlcPlus::dump_config() {
  ESP_LOGCONFIG(TAG, "QLC+:\n  URL: %s", this->url_);
  for (auto &p : this->ignored_prefixes_)
    ESP_LOGCONFIG(TAG, "  Ignoring functions: %s*", p.c_str());
  LOG_BINARY_SENSOR("  ", "Lights on", this->lights_on_sensor_);
  LOG_BINARY_SENSOR("  ", "Connected", this->connected_sensor_);
}

// Runs in the websocket client's task.
void QlcPlus::event_handler_(void *arg, esp_event_base_t base, int32_t event_id, void *event_data) {
  auto *self = static_cast<QlcPlus *>(arg);
  auto *data = static_cast<esp_websocket_event_data_t *>(event_data);
  switch (event_id) {
    case WEBSOCKET_EVENT_CONNECTED: {
      std::lock_guard<std::mutex> lock(self->inbox_mutex_);
      self->inbox_.emplace_back(CONNECTED_MARK);
      break;
    }
    case WEBSOCKET_EVENT_DISCONNECTED:
    case WEBSOCKET_EVENT_CLOSED: {
      std::lock_guard<std::mutex> lock(self->inbox_mutex_);
      self->inbox_.emplace_back(DISCONNECTED_MARK);
      break;
    }
    case WEBSOCKET_EVENT_DATA: {
      // QLC+ splits long messages into a text frame (0x1) plus continuation
      // frames (0x0), the last one with FIN set. A frame bigger than
      // buffer_size also arrives in several events (increasing payload_offset).
      if (data->op_code != 0x1 && data->op_code != 0x0)
        break;
      if (data->op_code == 0x1 && data->payload_offset == 0)
        self->partial_.clear();
      self->partial_.append(data->data_ptr, data->data_len);
      if (data->fin && data->payload_offset + data->data_len >= data->payload_len) {
        std::lock_guard<std::mutex> lock(self->inbox_mutex_);
        self->inbox_.push_back(std::move(self->partial_));
        self->partial_.clear();
      }
      break;
    }
    default:
      break;
  }
}

// Every (re)connect reads the console state from scratch, even if the
// disconnect before it went unnoticed.
void QlcPlus::set_connected_(bool connected) {
  if (!connected && !this->connected_)
    return;
  this->connected_ = connected;
  this->ready_ = false;
  this->status_queries_.clear();
  if (this->connected_sensor_ != nullptr)
    this->connected_sensor_->publish_state(connected);
  if (connected) {
    ESP_LOGI(TAG, "Connected, reading console state");
    this->start_sync_();
  } else {
    ESP_LOGW(TAG, "Disconnected");
    this->state_callbacks_.call();
  }
}

void QlcPlus::start_sync_() {
  this->sync_started_ = millis();
  this->ready_ = false;
  this->status_queries_.clear();
  this->send_("QLC+API|getWidgetsList");
  this->send_("QLC+API|getFunctionsList");
}

void QlcPlus::set_ready_() {
  this->ready_ = true;
  ESP_LOGI(TAG, "Ready: %u widgets, %u functions running", (unsigned) this->widgets_.size(),
           (unsigned) this->running_.size());
  this->publish_();
}

void QlcPlus::publish_() {
  if (this->ready_ && this->lights_on_sensor_ != nullptr)
    this->lights_on_sensor_->publish_state(this->lights_on());
  this->state_callbacks_.call();
}

bool QlcPlus::is_ignored_(const std::string &name) const {
  for (auto &p : this->ignored_prefixes_) {
    if (name.compare(0, p.size(), p) == 0)
      return true;
  }
  return false;
}

void QlcPlus::handle_message_(const std::string &msg) {
  auto f = split(msg);
  ESP_LOGV(TAG, "<- %s", msg.c_str());

  if (f.size() >= 3 && f[0] == "FUNCTION") {
    // Push: FUNCTION|<id>|Running / Stopped
    int id = atoi(f[1].c_str());
    if (this->ignored_functions_.count(id))
      return;
    if (f[2] == "Running") {
      this->running_.insert(id);
    } else {
      this->running_.erase(id);
    }
    this->publish_();
  } else if (f.size() >= 3 && f[1] == "BUTTON") {
    // Push: <widget id>|BUTTON|<0 or 255>
    this->widget_value_[atoi(f[0].c_str())] = atoi(f[2].c_str());
    if (this->ready_)
      this->state_callbacks_.call();
  } else if (f.size() >= 3 && f[1] == "SLIDER") {
    // Push: <widget id>|SLIDER|<0-255>|<display value>
    this->widget_value_[atoi(f[0].c_str())] = atoi(f[2].c_str());
    if (this->ready_)
      this->state_callbacks_.call();
  } else if (f.size() >= 3 && f[1] == "MATRIX_STATE") {
    // Push: <widget id>|MATRIX_STATE|<fader>|<algorithm>|<#color1>|...
    this->widget_value_[atoi(f[0].c_str())] = atoi(f[2].c_str());
    if (f.size() >= 5)
      this->widget_colour_[atoi(f[0].c_str())] = f[4];
    if (this->ready_)
      this->state_callbacks_.call();
  } else if (f.size() >= 2 && f[0] == "QLC+API") {
    const std::string &cmd = f[1];
    if (cmd == "getWidgetsList" || cmd == "getFunctionsList")
      ESP_LOGD(TAG, "%s reply (%u bytes)", cmd.c_str(), (unsigned) msg.size());
    if (cmd == "getWidgetsList") {
      // QLC+API|getWidgetsList|<id>|<caption>|<id>|<caption>...
      this->widgets_.clear();
      for (size_t i = 2; i + 1 < f.size(); i += 2) {
        std::string caption = f[i + 1];
        std::replace(caption.begin(), caption.end(), '\n', ' ');
        this->widgets_[caption] = atoi(f[i].c_str());
        this->send_("QLC+API|getWidgetStatus|" + f[i]);
      }
    } else if (cmd == "getWidgetStatus" && f.size() >= 4) {
      // QLC+API|getWidgetStatus|<id>|<value>
      this->widget_value_[atoi(f[2].c_str())] = atoi(f[3].c_str());
    } else if (cmd == "getFunctionsList") {
      // QLC+API|getFunctionsList|<id>|<name>|<id>|<name>...
      this->ignored_functions_.clear();
      this->running_.clear();
      this->status_queries_.clear();
      for (size_t i = 2; i + 1 < f.size(); i += 2) {
        int id = atoi(f[i].c_str());
        if (this->is_ignored_(f[i + 1])) {
          this->ignored_functions_.insert(id);
        } else {
          this->status_queries_.push_back(id);
          this->send_("QLC+API|getFunctionStatus|" + f[i]);
        }
      }
      if (this->status_queries_.empty())
        this->set_ready_();
    } else if (cmd == "getFunctionStatus" && f.size() >= 3) {
      // QLC+API|getFunctionStatus|<Running/Stopped/Undefined>
      if (this->status_queries_.empty())
        return;
      int id = this->status_queries_.front();
      this->status_queries_.pop_front();
      if (f[2] == "Running")
        this->running_.insert(id);
      if (this->status_queries_.empty())
        this->set_ready_();
    }
  }
}

void QlcPlus::send_(const std::string &msg) {
  if (this->client_ == nullptr || !esp_websocket_client_is_connected(this->client_)) {
    ESP_LOGW(TAG, "Not connected, dropping: %s", msg.c_str());
    return;
  }
  ESP_LOGV(TAG, "-> %s", msg.c_str());
  uint32_t start = millis();
  if (esp_websocket_client_send_text(this->client_, msg.data(), msg.size(), pdMS_TO_TICKS(1000)) < 0)
    ESP_LOGW(TAG, "Send failed: %s", msg.c_str());
  if (millis() - start > 50)
    ESP_LOGW(TAG, "Send took %u ms: %s", (unsigned) (millis() - start), msg.c_str());
}

int QlcPlus::widget_id_(const std::string &caption) {
  auto it = this->widgets_.find(caption);
  if (it == this->widgets_.end()) {
    ESP_LOGW(TAG, "No console button captioned '%s'", caption.c_str());
    return -1;
  }
  return it->second;
}

std::string QlcPlus::widget_colour(const std::string &caption) {
  auto it = this->widgets_.find(caption);
  return it == this->widgets_.end() ? "" : this->widget_colour_[it->second];
}

int QlcPlus::widget_value(const std::string &caption) {
  auto it = this->widgets_.find(caption);
  return it == this->widgets_.end() ? 0 : this->widget_value_[it->second];
}

void QlcPlus::send_widget(const std::string &caption, const std::string &args) {
  if (!this->ready_)
    return;
  int id = this->widget_id_(caption);
  if (id >= 0)
    this->send_(std::to_string(id) + "|" + args);
}

void QlcPlus::press(const std::string &caption) {
  if (!this->ready_) {
    ESP_LOGW(TAG, "Not ready, ignoring press of '%s'", caption.c_str());
    return;
  }
  int id = this->widget_id_(caption);
  if (id < 0)
    return;
  ESP_LOGI(TAG, "Pressing '%s'", caption.c_str());
  this->send_(std::to_string(id) + "|255");
}

void QlcPlus::set_button(const std::string &caption, bool on) {
  if (!this->ready_) {
    ESP_LOGW(TAG, "Not ready, ignoring '%s' -> %s", caption.c_str(), ONOFF(on));
    return;
  }
  int id = this->widget_id_(caption);
  if (id < 0 || (this->widget_value_[id] != 0) == on)
    return;
  ESP_LOGI(TAG, "Turning '%s' %s", caption.c_str(), ONOFF(on));
  this->widget_value_[id] = on ? 255 : 0;
  this->send_(std::to_string(id) + (on ? "|255" : "|0"));
}

}  // namespace esphome::qlcplus
