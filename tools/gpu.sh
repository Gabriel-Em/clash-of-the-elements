#!/bin/sh
# Runs a module of the project with the graphics card: tools/gpu.sh tools.duel --position NAME
#
# Under WSL, Mesa draws with the processor unless it is told to use the card. Elsewhere nothing needs telling, and this
# is the same as `uv run python -m`.
if [ -e /dev/dxg ]; then
    export GALLIUM_DRIVER=d3d12
fi
exec uv run python -m "$@"
