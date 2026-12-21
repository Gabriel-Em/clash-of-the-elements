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


@pytest.fixture(autouse=True, scope="session")
def decoded_images(display):
    """Every window loads the same images again, and decoding them is the largest part of making a window. What is
    kept is bounded, and each caller gets a copy of its own."""
    from clash.client import assets

    decoded = assets.ImageCache(max_bytes=128 * 1024 * 1024)
    load = assets.load_image
    assets.load_image = lambda name: decoded.get(name, lambda: load(name)).copy()
    yield
    assets.load_image = load


def pytest_collection_modifyitems(config, items):
    """With SHARD=i/n, only every n-th test from the i-th is run, so that n runs at once together run each test once."""
    shard = os.environ.get("SHARD")
    if shard is None:
        return
    try:
        index, count = (int(part) for part in shard.split("/"))
        if not 0 <= index < count:
            raise ValueError
    except ValueError:
        raise pytest.UsageError(f"SHARD is {shard!r}; it has to be like 0/4, with the number below the count") from None
    kept = items[index::count]
    chosen = set(map(id, kept))
    config.hook.pytest_deselected(items=[item for item in items if id(item) not in chosen])
    items[:] = kept


def pytest_collection_finish():
    # what is loaded by now stays to the end, so looking through it after every test would only take time
    gc.freeze()


@pytest.fixture(autouse=True)
def free_windows():
    """A window and its screens refer to each other, so their images wait for the garbage collector. It doesn't see
    how large those are: without this, the suite takes several GB."""
    yield
    gc.collect()
