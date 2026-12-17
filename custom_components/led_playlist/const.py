"""Constants for LED Playlist."""

DOMAIN = "led_playlist"
STATIC_URL = "/led_playlist_static"
PANEL_URL_PATH = "led-playlist"

CONF_WIDTH = "width"
CONF_HEIGHT = "height"
CONF_FRAME_TOPIC = "frame_topic"
CONF_STATUS_TOPIC = "status_topic"
CONF_QOS = "qos"
CONF_FRAME_DELAY = "frame_delay_ms"
CONF_RESEND = "resend_on_mismatch"
CONF_EXTRA_FONT_DIR = "extra_font_dir"

DEFAULT_WIDTH = 128
DEFAULT_HEIGHT = 64
DEFAULT_FRAME_TOPIC = "matrice-led/image"
DEFAULT_STATUS_TOPIC = "matrice-led/text_sensor/playlist_version/state"
DEFAULT_QOS = 1
DEFAULT_FRAME_DELAY = 30  # ms between frame messages, lets the ESP copy each frame into PSRAM

FONTS_SUBDIR = "led_playlist/fonts"
IMAGES_SUBDIR = "led_playlist/images"
