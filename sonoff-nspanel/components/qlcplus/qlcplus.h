#pragma once

#include <deque>
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <vector>

#include "esp_websocket_client.h"
#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/core/automation.h"
#include "esphome/core/component.h"

namespace esphome::qlcplus {

class QlcPlus : public Component {
 public:
  void set_url(const char *url) { this->url_ = url; }
  void add_ignored_function(const char *prefix) { this->ignored_prefixes_.emplace_back(prefix); }
  void set_lights_on_sensor(binary_sensor::BinarySensor *s) { this->lights_on_sensor_ = s; }
  void set_connected_sensor(binary_sensor::BinarySensor *s) { this->connected_sensor_ = s; }

  void setup() override;
  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::AFTER_WIFI; }

  /// Connected, and the initial widget/function state has been read.
  bool is_ready() const { return this->ready_; }
  /// Any function running, other than ignored ones.
  bool lights_on() const { return !this->running_.empty(); }
  /// Last known state of a toggle button.
  bool button_on(const std::string &caption) { return this->widget_value(caption) != 0; }
  /// Last known value of a widget: 0/255 for buttons, 0-255 for sliders, the
  /// fader level for Animation widgets. 0 if unknown.
  int widget_value(const std::string &caption);
  /// Colour 1 of an Animation widget ("#rrggbb"), once QLC+ has reported a change.
  std::string widget_colour(const std::string &caption);
  /// Called whenever the connection, running functions or button states change.
  template<typename F> void add_on_state_callback(F &&cb) { this->state_callbacks_.add(std::forward<F>(cb)); }
  /// Send "<widget id>|<args>" to the widget with this caption.
  void send_widget(const std::string &caption, const std::string &args);

  /// Press a virtual console button (sends 255). For push-style buttons such
  /// as "All off". Pressing a toggle button flips it.
  void press(const std::string &caption);
  /// Turn a toggle button on or off. Sends only if its state differs: QLC+ 5
  /// treats any message to a toggle button as a press.
  void set_button(const std::string &caption, bool on);

 protected:
  static void event_handler_(void *arg, esp_event_base_t base, int32_t event_id, void *event_data);
  void handle_message_(const std::string &msg);
  void send_(const std::string &msg);
  void set_connected_(bool connected);
  void set_ready_();
  void start_sync_();
  void publish_();
  int widget_id_(const std::string &caption);
  bool is_ignored_(const std::string &name) const;

  const char *url_{nullptr};
  std::vector<std::string> ignored_prefixes_;
  binary_sensor::BinarySensor *lights_on_sensor_{nullptr};
  binary_sensor::BinarySensor *connected_sensor_{nullptr};
  esp_websocket_client_handle_t client_{nullptr};

  // Written by the websocket task, drained by loop(). Connect/disconnect are
  // queued as marker strings so they stay in order with the messages.
  std::mutex inbox_mutex_;
  std::deque<std::string> inbox_;
  std::string partial_;  // websocket task only

  bool connected_{false};
  bool ready_{false};
  uint32_t sync_started_{0};
  std::map<std::string, int> widgets_;  // caption (newlines as spaces) -> widget ID
  std::map<int, int> widget_value_;     // from getWidgetStatus replies and pushes
  std::map<int, std::string> widget_colour_;
  std::set<int> ignored_functions_;
  std::set<int> running_;
  // getFunctionStatus replies don't say which function they're for: QLC+
  // answers in order, so match them to this queue.
  std::deque<int> status_queries_;
  CallbackManager<void()> state_callbacks_;
};

template<typename... Ts> class PressAction : public Action<Ts...>, public Parented<QlcPlus> {
 public:
  TEMPLATABLE_VALUE(std::string, caption)
  void play(const Ts &...x) override { this->parent_->press(this->caption_.value(x...)); }
};

template<typename... Ts> class SetButtonAction : public Action<Ts...>, public Parented<QlcPlus> {
 public:
  TEMPLATABLE_VALUE(std::string, caption)
  TEMPLATABLE_VALUE(bool, state)
  void play(const Ts &...x) override {
    this->parent_->set_button(this->caption_.value(x...), this->state_.value(x...));
  }
};

}  // namespace esphome::qlcplus
