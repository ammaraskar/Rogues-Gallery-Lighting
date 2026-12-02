#pragma once

#include <string>
#include <vector>

#include "esphome/components/uart/uart.h"
#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/helpers.h"

namespace esphome::nspanel_lui {

class NSPanelLui : public Component, public uart::UARTDevice {
 public:
  void set_tft_url(const char *url) { this->tft_url_ = url; }
  void set_upload_baud_rate(uint32_t baud) { this->upload_baud_rate_ = baud; }

  void loop() override;
  void dump_config() override;
  float get_setup_priority() const override { return setup_priority::DATA; }

  /// Send a command to the TFT, e.g. "pageType~cardGrid".
  void send(const std::string &payload);
  /// Called with each event from the TFT, e.g. "event,buttonPress2,warm,button".
  template<typename F> void add_on_message_callback(F &&cb) { this->message_callbacks_.add(std::forward<F>(cb)); }

  /// Raw mode: take the TFT out of its 55 BB protocol so it runs plain
  /// Nextion instructions (drawing etc.) and reports every touch. Ends when
  /// the display restarts ("rest").
  void enter_raw_mode();
  bool raw_mode() const { return this->raw_mode_; }
  /// Send a plain Nextion instruction (raw mode).
  void send_command(const std::string &cmd) { this->send_nextion_(cmd.c_str()); }
  /// Called when the display (re)boots, e.g. after power-up, "rest" or an upload.
  template<typename F> void add_on_boot_callback(F &&cb) { this->boot_callbacks_.add(std::forward<F>(cb)); }
  /// Called with each touch in raw mode: x, y, pressed (false = released).
  template<typename F> void add_on_touch_callback(F &&cb) { this->touch_callbacks_.add(std::forward<F>(cb)); }

  /// Flash the TFT from the configured URL. Blocks for the whole upload
  /// (~2 min at 921600 baud).
  bool upload_tft();

 protected:
  void send_nextion_(const char *cmd);
  void handle_frame_(const std::string &payload);
  void booted_();
  bool wait_ack_(std::string &resp, uint32_t timeout_ms);

  const char *tft_url_{nullptr};
  uint32_t upload_baud_rate_{921600};
  bool uploading_{false};
  bool raw_mode_{false};
  CallbackManager<void(uint16_t, uint16_t, bool)> touch_callbacks_;
  CallbackManager<void()> boot_callbacks_;
  std::vector<uint8_t> rx_;
  uint32_t last_rx_{0};
  CallbackManager<void(const std::string &)> message_callbacks_;
};

template<typename... Ts> class UploadTftAction : public Action<Ts...>, public Parented<NSPanelLui> {
 public:
  void play(const Ts &...x) override { this->parent_->upload_tft(); }
};

}  // namespace esphome::nspanel_lui
