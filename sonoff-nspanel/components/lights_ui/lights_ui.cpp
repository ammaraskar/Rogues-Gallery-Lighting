#include "lights_ui.h"

#include <algorithm>
#include <cmath>
#include <cstdarg>

#include "esphome/core/log.h"

namespace esphome::lights_ui {

static const char *const TAG = "lights_ui";

// QLC+ console captions (newlines as spaces).
static const char *const WARM = "Warm";
static const char *const ALL_OFF = "All off";
// House submaster slider: dims the RGBW "(dimmable)" house scenes. (The High CRI
// ones can't be dimmed: the PARs ignore their dimmer in that mode.)
static const char *const DIM = "Dim";
// Custom colour: a scene opening the master dimmers, in the House & looks solo
// frame, plus an Animation widget (RGB matrix, plain colour) outside it that sets
// the colour and brightness. See custom_matrix in qlcplus/make_workspace.py.
static const char *const CUSTOM = "Custom colour";
static const char *const PICKER = "Custom colour picker";
// Hands the looks to qlcplus/auto-looks.
static const char *const MUSIC = "Music Reactive (may strobe)";
// Grand master slider: music mode's brightness (its looks come from several
// frames, so no submaster covers them). Back to 100% whenever music is off.
static const char *const GM = "GM";
// Things music mode (or the console) layers on top of the looks, outside the
// House & looks solo frame, so picking a preset or colour doesn't stop them.
static const char *const EXTRAS[] = {
    "Beat colours", "Colour jump",
    "Sweep slow",   "Sweep med",   "Sweep fast",   "Sweep beat",
    "Scissor slow", "Scissor med", "Scissor fast", "Scissor beat",
};

// Lovelace UI TFT fonts (see its HMI/US/portrait/n2t-out-visual dumps):
// 0 text ~20 px; 1 text + icons ~28 px; 2 heading ~30 px; 3 text + icons ~50 px;
// 4 icons ~80 px. Icons are Material Design Icons glyphs (icon_mapping.py).
static const int FONT_SMALL = 0, FONT_TEXT = 1, FONT_TITLE = 2, FONT_LARGE = 3, FONT_ICON = 4;
static const char *const ICON_BULB = "";        // lightbulb
static const char *const ICON_MUSIC = "";       // music-note
static const char *const ICON_POWER = "";       // power (the TFT's power-off glyph is just a circle)
static const char *const ICON_ARROW_DOWN = "";  // arrow-down-bold
static const char *const ICON_LAN_OFF = "";     // lan-disconnect

static constexpr uint16_t rgb(uint8_t r, uint8_t g, uint8_t b) {
  return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3);
}
static const uint16_t BG = rgb(14, 14, 18);
static const uint16_t TILE = rgb(40, 40, 50);
static const uint16_t TILE_PRESSED = rgb(70, 70, 85);
static const uint16_t WHITE = rgb(255, 255, 255);
static const uint16_t GREY = rgb(140, 140, 150);
static const uint16_t DARK_TEXT = rgb(25, 22, 18);
static const uint16_t RED = rgb(235, 90, 80);

// Each preset is a High CRI button (the default, better colour) and an RGBW
// "(dimmable)" twin, used only while the brightness slider is below 100%.
struct Preset {
  const char *cri;  // QLC+ buttons
  const char *dimmable;
  const char *label;
  uint16_t colour;
};
static const Preset PRESETS[] = {
    {"Warm", "Warm (dimmable)", "Warm", rgb(255, 170, 60)},
    {"Neutral", "Neutral (dimmable)", "Neutral", rgb(255, 228, 185)},
};
static const int NUM_PRESETS = sizeof(PRESETS) / sizeof(PRESETS[0]);
static const uint16_t MUSIC_COLOUR = rgb(150, 110, 230);
static const int NUM_TILES = NUM_PRESETS + 1;  // presets, then music
static bool is_preset(int mode) { return mode >= 0 && mode < NUM_PRESETS; }

// Layout, 320 x 480 portrait. The power strip sits right above the hardware buttons.
using Rect = LightsUi::Rect;
static const int RADIUS = 14;
static const Rect TILE_RECTS[] = {{8, 64, 96, 88}, {112, 64, 96, 88}, {216, 64, 96, 88}};
static const Rect HUE_AREA = {0, 164, 320, 88};      // label + colour strip
static const Rect HUE_TRACK = {24, 204, 272, 36};
static const Rect HUE_TOUCH = {0, 196, 320, 54};
static const Rect SLIDER_AREA = {0, 256, 320, 92};   // label + brightness slider
static const Rect TRACK = {24, 296, 272, 36};
static const Rect SLIDER_TOUCH = {0, 288, 320, 58};
static const Rect BOTTOM = {8, 388, 304, 84};
static const int MIN_LEVEL = 13;  // 5%: never fully dark while "on"
static const int DIM_AFTER_MS = 120000;
static const int DIM_LEVEL = 15;

static void hue_to_rgb(int hue, uint8_t &r, uint8_t &g, uint8_t &b) {
  float h = (hue % 360) / 60.0f;
  uint8_t x = uint8_t(255 * (1 - std::fabs(std::fmod(h, 2.0f) - 1)));
  switch (int(h)) {
    case 0: r = 255, g = x, b = 0; break;
    case 1: r = x, g = 255, b = 0; break;
    case 2: r = 0, g = 255, b = x; break;
    case 3: r = 0, g = x, b = 255; break;
    case 4: r = x, g = 0, b = 255; break;
    default: r = 255, g = 0, b = x; break;
  }
}

static uint16_t hue_colour(int hue) {
  uint8_t r, g, b;
  hue_to_rgb(hue, r, g, b);
  return rgb(r, g, b);
}

// "#rrggbb" -> hue in degrees, or -1.
static int colour_to_hue(const std::string &s) {
  if (s.size() != 7 || s[0] != '#')
    return -1;
  long v = strtol(s.c_str() + 1, nullptr, 16);
  float r = (v >> 16 & 255) / 255.0f, g = (v >> 8 & 255) / 255.0f, b = (v & 255) / 255.0f;
  float mx = std::max({r, g, b}), mn = std::min({r, g, b}), d = mx - mn;
  if (d <= 0)
    return 0;
  float h = mx == r ? std::fmod((g - b) / d, 6.0f) : mx == g ? (b - r) / d + 2 : (r - g) / d + 4;
  return (int(std::lround(h * 60)) + 360) % 360;
}

// The strip runs between the centres of its rounded ends.
static int hue_x(int hue) { return HUE_TRACK.x + HUE_TRACK.h / 2 + (HUE_TRACK.w - HUE_TRACK.h) * hue / 360; }

void LightsUi::setup() {
  this->display_->add_on_boot_callback([this]() { this->start_(); });
  this->display_->add_on_touch_callback([this](uint16_t x, uint16_t y, bool pressed) { this->on_touch_(x, y, pressed); });
  this->qlc_->add_on_state_callback([this]() { this->on_qlc_state_(); });
  // If only the ESP restarted, the display is already up and won't announce a boot.
  this->set_timeout(2000, [this]() {
    if (!this->started_)
      this->start_();
  });
}

void LightsUi::start_() {
  ESP_LOGI(TAG, "Starting UI");
  this->started_ = true;
  this->display_->enter_raw_mode();
  // pageIcons: an empty page with no timers or touch handlers.
  this->display_->send_command("page pageIcons");
  this->screen_ = Screen::NONE;
  this->dimmed_ = true;  // force the wake below to set the brightness
  this->wake_();
  this->dirty_ = true;
}

void LightsUi::loop() {
  if (!this->started_ || !this->display_->raw_mode())
    return;
  if (this->dirty_) {
    this->dirty_ = false;
    Screen want = this->wanted_screen_();
    if (want != this->screen_ || this->qlc_->is_ready() != this->drawn_ready_) {
      this->screen_ = want;
      this->draw_all_();
    } else if (this->screen_ == Screen::ON) {
      State s = this->state_();
      if (s.mode != this->drawn_.mode || this->tile_feedback_) {
        // All tiles: a tap's instant feedback may have lit one that isn't active.
        for (int i = 0; i < NUM_TILES; i++)
          this->draw_tile_(i, i == s.mode);
        this->tile_feedback_ = false;
      }
      if (s.hue != this->drawn_.hue)
        this->draw_hue_(s.hue);
      if (s.mode != this->drawn_.mode || s.level != this->drawn_.level)
        this->draw_slider_(s);  // its colour follows the mode
      this->drawn_ = s;
    }
  }
  if (this->time_ != nullptr) {
    auto now = this->time_->now();
    if (now.is_valid() && now.minute != this->drawn_minute_)
      this->draw_clock_();
  }
  if (!this->dimmed_ && millis() - this->last_activity_ > DIM_AFTER_MS) {
    this->dimmed_ = true;
    this->cmd_("dim=%d", DIM_LEVEL);
  }
}

void LightsUi::wake_() {
  this->last_activity_ = millis();
  if (this->dimmed_) {
    this->dimmed_ = false;
    this->cmd_("dim=100");
  }
}

LightsUi::Screen LightsUi::wanted_screen_() {
  return this->qlc_->is_ready() && this->qlc_->lights_on() ? Screen::ON : Screen::OFF;
}

LightsUi::State LightsUi::state_() {
  State s{MODE_NONE, false, this->qlc_->widget_value(DIM), -1};
  if (this->qlc_->button_on(MUSIC)) {
    s.mode = MODE_MUSIC;  // auto-looks picks the looks
    s.level = this->qlc_->widget_value(GM);
    return s;
  }
  if (this->qlc_->button_on(CUSTOM)) {
    s.mode = MODE_CUSTOM;
    s.level = this->qlc_->widget_value(PICKER);
    s.hue = this->hue_;
    return s;
  }
  for (int i = 0; i < NUM_PRESETS; i++) {
    s.dimmable = this->qlc_->button_on(PRESETS[i].dimmable);
    if (s.dimmable || this->qlc_->button_on(PRESETS[i].cri)) {
      s.mode = i;
      if (!s.dimmable)
        s.level = 255;  // High CRI can't be dimmed
      return s;
    }
  }
  s.dimmable = false;
  return s;
}

void LightsUi::on_qlc_state_() {
  // Keep the custom colour's button and picker together when they're changed
  // elsewhere (web console, All off, another look in the solo frame).
  bool custom_on = this->qlc_->button_on(CUSTOM);
  int fader = this->qlc_->widget_value(PICKER);
  if (this->qlc_->is_ready()) {
    if (this->prev_custom_on_ && !custom_on && fader > 0) {
      this->qlc_->send_widget(PICKER, "MATRIX_SLIDER|0");
    } else if (this->prev_fader_ == 0 && fader > 0 && !custom_on) {
      this->qlc_->set_button(CUSTOM, true);
    }
    if (!this->qlc_->button_on(MUSIC) && this->qlc_->widget_value(GM) < 255)
      this->qlc_->send_widget(GM, "255");
    int hue = colour_to_hue(this->qlc_->widget_colour(PICKER));
    if (hue >= 0)
      this->hue_ = hue;  // set from the console too
  }
  this->prev_custom_on_ = custom_on;
  this->prev_fader_ = fader;

  if (this->started_ && this->wanted_screen_() != this->screen_)
    this->wake_();  // lights switched on/off (e.g. by the hardware buttons or the console)
  this->dirty_ = true;
}

// --- Touch ---

void LightsUi::on_touch_(uint16_t x, uint16_t y, bool pressed) {
  if (!this->started_)
    return;
  if (!pressed) {
    if (this->held_) {
      this->held_ = false;
      this->draw_bottom_();
    }
    // The display only reports press and release, not drags: a drag on a
    // slider takes effect where the finger lifts.
    if (this->sliding_) {
      this->sliding_ = false;
      this->set_level_(x);
    }
    if (this->picking_) {
      this->picking_ = false;
      this->pick_hue_(x);
    }
    return;
  }
  if (this->dimmed_) {
    this->wake_();  // the first touch only wakes the screen
    return;
  }
  this->wake_();
  if (!this->qlc_->is_ready())
    return;

  if (BOTTOM.contains(x, y)) {
    this->held_ = true;
    this->draw_bottom_(true);
    if (this->screen_ == Screen::ON) {
      this->qlc_->press(ALL_OFF);
    } else {
      this->qlc_->set_button(WARM, true);
    }
    return;
  }
  if (this->screen_ != Screen::ON)
    return;
  if (SLIDER_TOUCH.contains(x, y)) {
    this->sliding_ = true;
    this->set_level_(x);
  } else if (HUE_TOUCH.contains(x, y)) {
    this->picking_ = true;
    this->pick_hue_(x);
  } else {
    for (int i = 0; i < NUM_TILES; i++) {
      if (TILE_RECTS[i].contains(x, y)) {
        State s = this->state_();
        if (i == MODE_MUSIC) {
          // Toggle; turning it off leaves the current look running.
          bool on = s.mode != MODE_MUSIC;
          this->draw_tile_(i, on, true);
          this->qlc_->set_button(MUSIC, on);
          this->tile_feedback_ = true;
          return;
        }
        this->draw_tile_(i, true, true);  // instant feedback; the state push redraws the rest
        this->stop_extras_();
        // Keep the brightness: stay dimmable if a dimmed preset is on.
        bool dimmed = is_preset(s.mode) && s.dimmable && s.level < 255;
        this->qlc_->set_button(dimmed ? PRESETS[i].dimmable : PRESETS[i].cri, true);
        // Redraw on QLC+'s push, not now: until it arrives both presets look on.
        this->tile_feedback_ = true;
        return;
      }
    }
  }
}

// Presets: below 100% the active one switches to its dimmable twin, at 100%
// back to High CRI. Custom colour: the Animation widget's fader.
void LightsUi::set_level_(int x) {
  int level = (x - TRACK.x) * 255 / TRACK.w;
  level = std::max(MIN_LEVEL, std::min(255, level));
  if (level >= 245)
    level = 255;  // easy to hit full (High CRI) at the top end
  State s = this->state_();
  if (level == s.level)
    return;
  if (s.mode == MODE_MUSIC) {
    this->qlc_->send_widget(GM, std::to_string(level));
  } else if (s.mode == MODE_CUSTOM) {
    this->custom_level_ = level;
    this->qlc_->send_widget(PICKER, "MATRIX_SLIDER|" + std::to_string(level));
  } else {
    // Level first, so the dimmable scene fades in at the right brightness.
    this->qlc_->send_widget(DIM, std::to_string(level));
    if (is_preset(s.mode) && level < 255 && !s.dimmable) {
      this->qlc_->set_button(PRESETS[s.mode].dimmable, true);
    } else if (is_preset(s.mode) && level == 255 && s.dimmable) {
      this->qlc_->set_button(PRESETS[s.mode].cri, true);
    }
  }
  s.level = level;
  this->draw_slider_(s);
  this->drawn_.level = level;
}

void LightsUi::pick_hue_(int x) {
  int hue = (x - hue_x(0)) * 360 / (hue_x(360) - hue_x(0));
  hue = std::max(0, std::min(359, hue));
  this->hue_ = hue;
  uint8_t r, g, b;
  hue_to_rgb(hue, r, g, b);
  char hex[8];
  snprintf(hex, sizeof(hex), "#%02x%02x%02x", r, g, b);
  ESP_LOGI(TAG, "Custom colour %s", hex);
  int fader = this->qlc_->widget_value(PICKER);
  if (fader > 0)
    this->custom_level_ = fader;
  // Button first (the solo frame stops other looks), colour before the fader
  // so the matrix starts with it.
  this->stop_extras_();
  this->qlc_->set_button(CUSTOM, true);
  this->qlc_->send_widget(PICKER, std::string("MATRIX_COLOR_1|") + hex);
  if (fader != this->custom_level_)
    this->qlc_->send_widget(PICKER, "MATRIX_SLIDER|" + std::to_string(this->custom_level_));
  this->dirty_ = true;
}

// A preset or colour replaces everything: stop music mode (auto-looks would
// replace the pick) and whatever it left running on top.
void LightsUi::stop_extras_() {
  this->qlc_->set_button(MUSIC, false);
  for (const char *caption : EXTRAS)
    this->qlc_->set_button(caption, false);
}

// --- Drawing ---

void LightsUi::cmd_(const char *fmt, ...) {
  char buf[200];
  va_list args;
  va_start(args, fmt);
  vsnprintf(buf, sizeof(buf), fmt, args);
  va_end(args);
  this->display_->send_command(buf);
}

void LightsUi::fill_(int x, int y, int w, int h, uint16_t colour) { this->cmd_("fill %d,%d,%d,%d,%u", x, y, w, h, colour); }

// Rounded rectangle: two rects plus a filled circle in each corner.
void LightsUi::rounded_(const Rect &r, int radius, uint16_t colour) {
  this->fill_(r.x + radius, r.y, r.w - 2 * radius, r.h, colour);
  this->fill_(r.x, r.y + radius, r.w, r.h - 2 * radius, colour);
  for (int cx : {r.x + radius, r.x + r.w - radius - 1})
    for (int cy : {r.y + radius, r.y + r.h - radius - 1})
      this->cmd_("cirs %d,%d,%d,%u", cx, cy, radius, colour);
}

// xcenter: 0 left, 1 centre, 2 right. Transparent background.
void LightsUi::text_(const Rect &r, int font, uint16_t colour, int xcenter, const char *text) {
  this->cmd_("xstr %d,%d,%d,%d,%d,%u,0,%d,1,3,\"%s\"", r.x, r.y, r.w, r.h, font, colour, xcenter, text);
}

void LightsUi::draw_all_() {
  this->drawn_ready_ = this->qlc_->is_ready();
  this->fill_(0, 0, 320, 480, BG);
  this->draw_header_();
  if (this->screen_ == Screen::ON) {
    State s = this->state_();
    for (int i = 0; i < NUM_TILES; i++)
      this->draw_tile_(i, i == s.mode);
    this->draw_hue_(s.hue);
    this->draw_slider_(s);
    this->drawn_ = s;
  } else {
    this->draw_off_body_();
  }
  this->draw_bottom_();
}

void LightsUi::draw_header_() {
  this->text_({16, 12, 220, 40}, FONT_TITLE, WHITE, 0, "Stage Lights");
  this->draw_clock_();
}

void LightsUi::draw_clock_() {
  if (this->time_ == nullptr)
    return;
  auto now = this->time_->now();
  if (!now.is_valid())
    return;
  this->drawn_minute_ = now.minute;
  char buf[12];
  snprintf(buf, sizeof(buf), "%d:%02d %s", now.hour % 12 == 0 ? 12 : now.hour % 12, now.minute,
           now.hour < 12 ? "AM" : "PM");
  this->fill_(180, 12, 132, 40, BG);
  this->text_({180, 12, 130, 40}, FONT_TEXT, GREY, 2, buf);
}

void LightsUi::draw_off_body_() {
  bool ok = this->qlc_->is_ready();
  this->text_({0, 110, 320, 90}, FONT_ICON, ok ? GREY : RED, 1, ok ? ICON_POWER : ICON_LAN_OFF);
  this->text_({0, 210, 320, 56}, FONT_LARGE, WHITE, 1, ok ? "Lights Off" : "Not connected");
  this->text_({0, 270, 320, 26}, FONT_SMALL, GREY, 1, ok ? "Press a button below" : "Can't reach the");
  this->text_({0, 296, 320, 26}, FONT_SMALL, GREY, 1, ok ? "to turn them on" : "lighting console");
}

// Presets, then music. Lit in the tile's colour when active.
void LightsUi::draw_tile_(int i, bool active, bool pressed) {
  const Rect &r = TILE_RECTS[i];
  bool music = i == MODE_MUSIC;
  uint16_t colour = music ? MUSIC_COLOUR : PRESETS[i].colour;
  uint16_t active_text = music ? WHITE : DARK_TEXT;
  this->rounded_(r, RADIUS, active ? colour : (pressed ? TILE_PRESSED : TILE));
  this->text_({r.x, r.y + 4, r.w, 52}, FONT_LARGE, active ? active_text : colour, 1, music ? ICON_MUSIC : ICON_BULB);
  this->text_({r.x, r.y + 54, r.w, 30}, FONT_TEXT, active ? active_text : WHITE, 1, music ? "Music" : PRESETS[i].label);
}

// Rainbow strip; the thumb shows the custom colour while it's on.
void LightsUi::draw_hue_(int hue) {
  const Rect &a = HUE_AREA, &t = HUE_TRACK;
  this->fill_(a.x, a.y, a.w, a.h, BG);
  this->text_({t.x, a.y + 4, 200, 30}, FONT_TEXT, GREY, 0, "Colour");
  int r = t.h / 2;
  // Round ends in the end colour (red), then 8 px bands across.
  this->cmd_("cirs %d,%d,%d,%u", hue_x(0), t.y + r, r, hue_colour(0));
  this->cmd_("cirs %d,%d,%d,%u", hue_x(360), t.y + r, r, hue_colour(0));
  const int band = 8;
  for (int x = hue_x(0); x < hue_x(360); x += band) {
    int w = std::min(band, hue_x(360) - x);
    int h = (x + w / 2 - hue_x(0)) * 360 / (hue_x(360) - hue_x(0));
    this->fill_(x, t.y, w, t.h, hue_colour(h));
  }
  if (hue >= 0) {
    this->cmd_("cirs %d,%d,%d,%u", hue_x(hue), t.y + r, r + 4, WHITE);
    this->cmd_("cirs %d,%d,%d,%u", hue_x(hue), t.y + r, r - 4, hue_colour(hue));
  }
}

// Brightness: a rounded track filled up to a round thumb, in the active colour.
void LightsUi::draw_slider_(const State &s) {
  const Rect &a = SLIDER_AREA, &t = TRACK;
  this->fill_(a.x, a.y, a.w, a.h, BG);
  char pct[8];
  snprintf(pct, sizeof(pct), "%d%%", (s.level * 100 + 127) / 255);
  this->text_({t.x, a.y + 4, 180, 30}, FONT_TEXT, GREY, 0, "Brightness");
  this->text_({t.x + t.w - 100, a.y + 4, 100, 30}, FONT_TEXT, WHITE, 2, pct);
  int r = t.h / 2;
  int cx = t.x + r + (t.w - 2 * r) * s.level / 255;  // thumb centre, stays inside the track
  uint16_t colour = s.mode == MODE_CUSTOM  ? hue_colour(s.hue)
                    : s.mode == MODE_MUSIC ? MUSIC_COLOUR
                    : is_preset(s.mode)    ? PRESETS[s.mode].colour
                                           : GREY;
  this->rounded_(t, r, TILE);
  this->rounded_({t.x, t.y, cx - t.x + r, t.h}, r, colour);
  this->cmd_("cirs %d,%d,%d,%u", cx, t.y + r, r + 4, WHITE);
}

// One label in the middle, with an arrow down to each hardware button.
void LightsUi::draw_bottom_(bool pressed) {
  bool on = this->screen_ == Screen::ON;
  bool ok = this->qlc_->is_ready();
  const Rect &r = BOTTOM;
  if (pressed) {
    this->rounded_(r, RADIUS, TILE_PRESSED);
  } else {
    this->fill_(r.x, r.y, r.w, r.h, BG);
  }
  uint16_t colour = ok ? (on ? RED : WHITE) : GREY;
  // Button centres are at x = 80 and 240.
  this->text_({30, r.y, 100, r.h}, FONT_LARGE, colour, 1, ICON_ARROW_DOWN);
  this->text_({190, r.y, 100, r.h}, FONT_LARGE, colour, 1, ICON_ARROW_DOWN);
  this->text_({100, r.y, 120, r.h}, FONT_TITLE, colour, 1, on ? "Power off" : "Power on");
}

}  // namespace esphome::lights_ui
