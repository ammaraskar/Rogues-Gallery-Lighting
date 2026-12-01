"""Talks to the QLC+ web console's websocket API (ws://<pi>:9999/qlcplusWS).

Tracks which QLC+ functions are running (QLC+ pushes "FUNCTION|<id>|Running"
to every client) and presses virtual console buttons by caption, so it keeps
working when the workspace is edited and widget IDs change.
"""

from esphome import automation
import esphome.codegen as cg
from esphome.components import binary_sensor, esp32, socket
import esphome.config_validation as cv
from esphome.const import (
    CONF_ID,
    CONF_STATE,
    CONF_URL,
    DEVICE_CLASS_CONNECTIVITY,
    DEVICE_CLASS_LIGHT,
    ENTITY_CATEGORY_DIAGNOSTIC,
)

DEPENDENCIES = ["network"]
AUTO_LOAD = ["binary_sensor"]

CONF_CAPTION = "caption"
CONF_CONNECTED = "connected"
CONF_IGNORE_FUNCTIONS = "ignore_functions"
CONF_LIGHTS_ON = "lights_on"

qlcplus_ns = cg.esphome_ns.namespace("qlcplus")
QlcPlus = qlcplus_ns.class_("QlcPlus", cg.Component)
PressAction = qlcplus_ns.class_("PressAction", automation.Action, cg.Parented.template(QlcPlus))
SetButtonAction = qlcplus_ns.class_("SetButtonAction", automation.Action, cg.Parented.template(QlcPlus))

CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(QlcPlus),
            cv.Required(CONF_URL): cv.string,
            # Functions (name prefixes) that don't count as "lights on".
            cv.Optional(CONF_IGNORE_FUNCTIONS, default=[]): cv.ensure_list(cv.string),
            cv.Optional(CONF_LIGHTS_ON): binary_sensor.binary_sensor_schema(device_class=DEVICE_CLASS_LIGHT),
            cv.Optional(CONF_CONNECTED): binary_sensor.binary_sensor_schema(
                device_class=DEVICE_CLASS_CONNECTIVITY,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
        }
    ).extend(cv.COMPONENT_SCHEMA),
    cv.only_on_esp32,
    socket.consume_sockets(1, "qlcplus"),
)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_url(config[CONF_URL]))
    for prefix in config[CONF_IGNORE_FUNCTIONS]:
        cg.add(var.add_ignored_function(prefix))
    if conf := config.get(CONF_LIGHTS_ON):
        cg.add(var.set_lights_on_sensor(await binary_sensor.new_binary_sensor(conf)))
    if conf := config.get(CONF_CONNECTED):
        cg.add(var.set_connected_sensor(await binary_sensor.new_binary_sensor(conf)))

    esp32.add_idf_component(name="espressif/esp_websocket_client", ref="1.6.1")
    # esp_websocket_client links esp_tls even for ws:// connections.
    esp32.request_tls()


@automation.register_action(
    "qlcplus.press",
    PressAction,
    cv.maybe_simple_value(
        {
            cv.GenerateID(): cv.use_id(QlcPlus),
            cv.Required(CONF_CAPTION): cv.templatable(cv.string),
        },
        key=CONF_CAPTION,
    ),
    synchronous=True,
)
async def press_to_code(config, action_id, template_arg, args):
    var = cg.new_Pvariable(action_id, template_arg)
    await cg.register_parented(var, config[CONF_ID])
    cg.add(var.set_caption(await cg.templatable(config[CONF_CAPTION], args, cg.std_string)))
    return var


@automation.register_action(
    "qlcplus.set_button",
    SetButtonAction,
    cv.Schema(
        {
            cv.GenerateID(): cv.use_id(QlcPlus),
            cv.Required(CONF_CAPTION): cv.templatable(cv.string),
            cv.Required(CONF_STATE): cv.templatable(cv.boolean),
        }
    ),
    synchronous=True,
)
async def set_button_to_code(config, action_id, template_arg, args):
    var = cg.new_Pvariable(action_id, template_arg)
    await cg.register_parented(var, config[CONF_ID])
    cg.add(var.set_caption(await cg.templatable(config[CONF_CAPTION], args, cg.std_string)))
    cg.add(var.set_state(await cg.templatable(config[CONF_STATE], args, cg.bool_)))
    return var
