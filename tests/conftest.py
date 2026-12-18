import gc
import os

import memory_guard
import pytest

# must be set before pygame opens a display, so that the tests need no screen or sound card
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"


def pytest_configure():
    # before anything is collected or drawn
    if refusal := memory_guard.start():
        pytest.exit(refusal, returncode=3)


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


def pytest_collection_finish():
    # what is loaded by now stays to the end, so looking through it after every test would only take time
    gc.freeze()


@pytest.fixture(autouse=True)
def free_windows():
    """A window and its screens refer to each other, so their images wait for the garbage collector. It doesn't see
    how large those are: without this, the suite takes several GB."""
    yield
    gc.collect()
