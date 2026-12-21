"""Sparks and the like, from a supply of a fixed size, so that however much happens at once, a frame never has more of
them to draw than the supply holds."""

import math
import random
from collections import deque
from dataclasses import dataclass

from clash.client.painter import Painter

# how fast a particle slows down, as the share of its speed that it loses in a second
DRAG = 0.9


@dataclass
class _Particle:
    x: float
    y: float
    dx: float
    dy: float
    age: float
    seconds: float
    size: float
    color: str
    image: str


class Particles:
    def __init__(self, budget: int, rng: random.Random):
        # the oldest make room for new ones
        self._particles: deque[_Particle] = deque(maxlen=budget)
        self._random = rng

    def __len__(self) -> int:
        return len(self._particles)

    def positions(self) -> list[tuple[float, float]]:
        return [(particle.x, particle.y) for particle in self._particles]

    def burst(
        self,
        center: tuple[float, float],
        count: int,
        color: str,
        seconds: float = 0.8,
        speed: float = 160,
        size: float = 36,
        image: str = "glow",
    ) -> None:
        """Flies apart from the center in every direction, each particle at a speed and size of its own."""
        for _ in range(count):
            angle = self._random.uniform(0, 2 * math.pi)
            velocity = speed * self._random.uniform(0.4, 1.0)
            self._particles.append(
                _Particle(
                    center[0],
                    center[1],
                    math.cos(angle) * velocity,
                    math.sin(angle) * velocity,
                    0.0,
                    seconds * self._random.uniform(0.6, 1.0),
                    size * self._random.uniform(0.6, 1.0),
                    color,
                    image,
                )
            )

    def update(self, seconds: float) -> None:
        kept = (1 - DRAG) ** seconds
        for particle in self._particles:
            particle.age += seconds
            particle.x += particle.dx * seconds
            particle.y += particle.dy * seconds
            particle.dx *= kept
            particle.dy *= kept
        alive = [particle for particle in self._particles if particle.age < particle.seconds]
        self._particles.clear()
        self._particles.extend(alive)

    def clear(self) -> None:
        self._particles.clear()

    def draw(self, painter: Painter) -> None:
        for particle in self._particles:
            fading = 1 - particle.age / particle.seconds
            painter.light(
                particle.image,
                (particle.x, particle.y),
                (particle.size, particle.size),
                opacity=fading,
                color=particle.color,
            )
