#!/bin/sh
set -eu
if [ "$STUDIO_UPSCALE_SIDECAR" != true ] || [ ! -f /data/radiance.yaml ]; then
    cat /etc/radiance/radiance.yaml > /data/radiance-full.yaml
    if [ -f /models/radiance/fine-tunes.yaml ]; then
        cat /models/radiance/fine-tunes.yaml >> /data/radiance-full.yaml
    fi
    cp /data/radiance-full.yaml /data/radiance.yaml
fi
exec radiance --config /data/radiance.yaml
