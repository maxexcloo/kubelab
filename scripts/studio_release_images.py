"""List the new images when a change contains only a Studio release branch's tags."""

import re
import subprocess
import sys

# Each release branch's primary chart, then every chart its release may also retag.
RELEASES = {
    "studio-next-release": {
        "apps/base/studio-next/helm-release.yaml": b"ghcr.io/maxexcloo/studio-next",
        "apps/base/radiance/helm-release.yaml": b"ghcr.io/maxexcloo/studio-next-downloader",
    },
    "studio-release": {
        "apps/base/studio/helm-release.yaml": b"ghcr.io/maxexcloo/studio",
        "apps/base/comfyui/helm-release.yaml": b"ghcr.io/maxexcloo/studio-worker",
    },
}


def git(*args):
    return subprocess.check_output(["git", *args])


def release_images(branch, base, head):
    images = RELEASES[branch]
    primary = next(iter(images))
    diff = ("--no-renames", base, head)
    changed = git("diff", "--name-only", "-z", *diff).decode(errors="surrogateescape")
    paths = set(changed.split("\0")) - {""}
    if primary not in paths or paths - images.keys() or git("diff", "--summary", *diff):
        return []

    tags = {}
    for path in sorted(paths):
        repository = images[path]
        pattern = re.compile(
            rb"(?m)^([ ]+)repository: "
            + re.escape(repository)
            + rb"\n\1tag: ([0-9]{4}\.[1-9][0-9]*\.[1-9][0-9]*\.[1-9][0-9]*)$"
        )
        previous = git("show", f"{base}:{path}")
        current = git("show", f"{head}:{path}")
        matches = list(pattern.finditer(previous))
        updates = list(pattern.finditer(current))
        if len(matches) != 1 or len(updates) != 1:
            return []

        start, end = matches[0].span(2)
        tag = updates[0][2]
        if current != previous[:start] + tag + previous[end:]:
            return []
        tags[repository] = tag

    if len(set(tags.values())) != 1:
        return []
    return [f"{repo.decode()}:{tag.decode()}" for repo, tag in tags.items()]


if __name__ == "__main__":
    for image in release_images(*sys.argv[1:]):
        print(image)
