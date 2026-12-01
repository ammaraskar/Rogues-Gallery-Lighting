#pragma once

#include <string>

#include "esphome/components/time/real_time_clock.h"
#include "esphome/core/component.h"
#include "../nspanel_lui/nspanel_lui.h"
#include "../qlcplus/qlcplus.h"

namespace esphome::lights_ui {

/// The touchscreen UI. Drawn by the ESP with plain Nextion instructions
/// (fill/xstr/cirs) on an empty page of the Lovelace UI TFT, using that TFT's
/// fonts; touches arrive as raw coordinates.
class LightsUi : public Component {
 public:
  struct Rect {
    int x, y, w, h;
    bool contains(int px, int py) const { return px >= x && px < x + w && py >= y && py < y + h; }
  };

  void set_display(nspanel_lui::NSPanelLui *d) { this->display_ = d; }
  void set_qlcplus(qlcplus::QlcPlus *q) { this->qlc_ = q; }
  void set_time(time::RealTimeClock *t) { this->time_ = t; }

  void setup() override;
  void loop() override;
  float get_setup_priority() const override { return setup_priority::LATE; }

 protected:
  enum class Screen { NONE, OFF, ON };
  // What's lighting the stage, as far as the panel's controls go.
  static constexpr int MODE_NONE = -1;     // off, or a look picked on the console
  static constexpr int MODE_MUSIC = 2;     // music reactive (its tile follows the presets')
  static constexpr int MODE_CUSTOM = 100;  // custom colour; 0, 1 = preset index
  struct State {
    int mode;
    bool dimmable;  // preset: its RGBW "(dimmable)" twin is on
    int level;      // brightness shown, 0-255
    int hue;        // custom colour hue (degrees), -1 when not in custom mode
  };

  void start_();
  void on_touch_(uint16_t x, uint16_t y, bool pressed);
  void on_qlc_state_();
  void wake_();
  Screen wanted_screen_();
  State state_();

  void set_level_(int x);
  void pick_hue_(int x);

  void draw_all_();
  void draw_header_();
  void draw_clock_();
  void draw_off_body_();
  void draw_tile_(int i, bool active, bool pressed = false);
  void stop_extras_();
  void draw_hue_(int hue);
  void draw_slider_(const State &s);
  void draw_bottom_(bool pressed = false);

  void cmd_(const char *fmt, ...);
  void fill_(int x, int y, int w, int h, uint16_t colour);
  void rounded_(const Rect &r, int radius, uint16_t colour);
  void text_(const Rect &r, int font, uint16_t colour, int xcenter, const char *text);

  nspanel_lui::NSPanelLui *display_{nullptr};
  qlcplus::QlcPlus *qlc_{nullptr};
  time::RealTimeClock *time_{nullptr};

  bool started_{false};
  Screen screen_{Screen::NONE};
  // What's on screen, to redraw only what changed.
  State drawn_{MODE_NONE - 1, false, -1, -2};
  bool drawn_ready_{false};
  int drawn_minute_{-1};
  bool held_{false};     // power strip held down
  bool sliding_{false};  // finger down on the brightness slider
  bool picking_{false};  // finger down on the colour strip
  bool tile_feedback_{false};  // a tapped tile was drawn lit before QLC+ confirmed
  uint32_t last_activity_{0};
  bool dimmed_{false};
  bool dirty_{false};

  // Custom colour: last picked hue and its brightness (Animation fader level).
  int hue_{0};
  int custom_level_{255};
  // Previous QLC+ state, to keep the custom colour's two widgets in step.
  bool prev_custom_on_{false};
  int prev_fader_{0};
};

}  // namespace esphome::lights_ui
