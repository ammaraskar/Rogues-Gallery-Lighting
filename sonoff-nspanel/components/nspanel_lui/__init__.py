"""Serial link to the NSPanel Lovelace UI display firmware (TFT).

The TFT (https://github.com/joBr99/nspanel-lovelace-ui, HMI/README.md has the
protocol) takes "~"-separated commands and sends back ","-separated events,
both framed as 55 BB <len16 LE> <payload> <CRC-16/MODBUS LE>.
"""

from esphome import automation
import esphome.codegen as cg
from esphome.components import esp32, uart
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_URL

DEPENDENCIES = ["uart", "network"]
AUTO_LOAD = ["watchdog"]

CONF_UPLOAD_BAUD_RATE = "upload_baud_rate"

nspanel_lui_ns = cg.esphome_ns.namespace("nspanel_lui")
NSPanelLui = nspanel_lui_ns.class_("NSPanelLui", cg.Component, uart.UARTDevice)
UploadTftAction = nspanel_lui_ns.class_("UploadTftAction", automation.Action, cg.Parented.template(NSPanelLui))

CONFIG_SCHEMA = (
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(NSPanelLui),
            # TFT to flash with nspanel_lui.upload_tft. Plain http: the server
            # must support Range requests.
            cv.Required(CONF_URL): cv.url,
            cv.Optional(CONF_UPLOAD_BAUD_RATE, default=921600): cv.int_range(min=9600, max=921600),
        }
    )
    .extend(cv.COMPONENT_SCHEMA)
    .extend(uart.UART_DEVICE_SCHEMA)
)
FINAL_VALIDATE_SCHEMA = uart.final_validate_device_schema("nspanel_lui", baud_rate=115200, require_tx=True, require_rx=True)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    await uart.register_uart_device(var, config)
    cg.add(var.set_tft_url(config[CONF_URL]))
    cg.add(var.set_upload_baud_rate(config[CONF_UPLOAD_BAUD_RATE]))
    esp32.request_http_client()


@automation.register_action(
    "nspanel_lui.upload_tft",
    UploadTftAction,
    cv.maybe_simple_value({cv.GenerateID(): cv.use_id(NSPanelLui)}, key=CONF_ID),
    synchronous=True,
)
async def upload_tft_to_code(config, action_id, template_arg, args):
    var = cg.new_Pvariable(action_id, template_arg)
    await cg.register_parented(var, config[CONF_ID])
    return var
