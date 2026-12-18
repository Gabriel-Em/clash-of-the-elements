import argparse
import logging
import sys

import pygame

from clash.client.app import TITLE, App
from clash.client.connection import Connection
from clash.client.display import Display, initialize
from clash.client.look import LOGICAL_SIZE
from clash.client.hidden_notices import HIDDEN_NOTICES_FILE, HiddenNotices
from clash.client.preferences import PREFERENCES_FILE, Preferences
from clash.client.remembered_login import REMEMBERED_LOGIN_FILE, LoginStore
from clash.client.settings import SETTINGS_FILE, InvalidSettings, Settings, load_settings


def main():
    parser = argparse.ArgumentParser(prog="python -m clash.client", description="Plays Clash of the Elements.")
    parser.add_argument(
        "--server", help=f"address of the server, used instead of {SETTINGS_FILE}, for example ws://127.0.0.1:8765"
    )
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    try:
        settings = Settings(arguments.server) if arguments.server else load_settings()
    except InvalidSettings as error:
        # the packaged client has no console
        pygame.display.message_box(TITLE, str(error), message_type="error")
        sys.exit(str(error))

    initialize()
    try:
        # holding a key down repeats it, for editing text
        pygame.key.set_repeat(400, 35)
        display = Display(TITLE, LOGICAL_SIZE)
        logins = LoginStore(REMEMBERED_LOGIN_FILE, settings.server)
        notices = HiddenNotices(HIDDEN_NOTICES_FILE)
        preferences = Preferences(PREFERENCES_FILE)
        app = App(display, lambda: Connection(settings.server, settings.tls), logins, notices, preferences)
        try:
            app.run()
            app.connection.close()
            app.connection.wait_until_closed()
        finally:
            display.close()
    finally:
        pygame.quit()


if __name__ == "__main__":
    main()
