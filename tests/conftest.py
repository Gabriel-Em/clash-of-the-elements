import os

import pytest

# must be set before pygame opens a display, so that the tests need no screen or sound card
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"


@pytest.fixture(autouse=True, scope="session")
def display():
    """Started once, because the client keeps fonts and images that don't survive restarting pygame."""
    import pygame

    from clash.client.style import DESIGN_SIZE

    pygame.init()
    # as large as the largest screen, or the mouse could not be moved over all of it
    pygame.display.set_mode(DESIGN_SIZE)
    yield
    pygame.quit()
