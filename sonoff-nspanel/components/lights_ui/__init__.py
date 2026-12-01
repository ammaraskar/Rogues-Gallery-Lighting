"""Touchscreen UI: house presets and a colour picker on the Lovelace UI TFT,
driving the QLC+ console through the qlcplus component."""

import esphome.codegen as cg
from esphome.components import time
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_TIME_ID

from esphome.components.nspanel_lui import NSPanelLui
from esphome.components.qlcplus import QlcPlus

DEPENDENCIES = ["nspanel_lui", "qlcplus"]

CONF_DISPLAY_ID = "display_id"
CONF_QLCPLUS_ID = "qlcplus_id"

lights_ui_ns = cg.esphome_ns.namespace("lights_ui")
LightsUi = lights_ui_ns.class_("LightsUi", cg.Component)

CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(LightsUi),
        cv.GenerateID(CONF_DISPLAY_ID): cv.use_id(NSPanelLui),
        cv.GenerateID(CONF_QLCPLUS_ID): cv.use_id(QlcPlus),
        # Clock on the screensaver.
        cv.Optional(CONF_TIME_ID): cv.use_id(time.RealTimeClock),
    }
).extend(cv.COMPONENT_SCHEMA)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_display(await cg.get_variable(config[CONF_DISPLAY_ID])))
    cg.add(var.set_qlcplus(await cg.get_variable(config[CONF_QLCPLUS_ID])))
    if CONF_TIME_ID in config:
        cg.add(var.set_time(await cg.get_variable(config[CONF_TIME_ID])))
